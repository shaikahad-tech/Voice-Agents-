"""One call on the agent path (VOICE_FLOW=agent): Pipecat Flows with Claude, beside the desk path in voice_agent/call.py.

    transport in → fill gaps → STT → user aggregator → TurnIn → [pre-LLM guards] → Claude → LlmMark → sentence splitter
    → [post-LLM guards] → TTS → Tail → transport out → assistant aggregator

TurnIn hands every finished caller turn to the tool gate (gate.caller_said) before the LLM sees it, and sends the LLM the
caller's words redacted. Tail hangs up once end_call has been called and its goodbye has been heard, and keeps the records.

HOOK POINTS for modules written beside this one. Each is imported only if present, so this file works without them:
- voice_agent/flows/guards.py
    pre_llm(call) -> list[FrameProcessor]   placed after TurnIn, before the LLM. A downstream LLMContextFrame whose last message is
                                             {"role": "user", "content": <redacted caller words>} is one caller turn. Not pushing it
                                             on means the LLM does not run for that turn (call.play(line) speaks a fixed line).
    post_llm(call) -> list[FrameProcessor]  placed after the sentence splitter, before TTS. Text arrives as AggregatedTextFrame,
                                             one sentence each (never split inside a number). Change frame.text or drop the frame.
`call` is the AgentCall: business, script, settings, gate, capture, audio (fixed lines' sound), id, channel, play(line_name).
Constructor arguments pre_guards, post_guards and user_params override them (tests use them).

Turn-taking comes from voice_agent/flows/turns.py (turn_settings with a shared Capture). LlmMark calls capture.follow() on each
reply's text, and while capture is on TurnIn gives the LLM the digits heard so far across turns in a short developer note.
TODO (not in this pass): resume a reply after a false interruption when no real words follow within 2 s, cut the history to the
words the caller actually heard, and the keypad fallback after two failed spoken tries (REBUILD_PROMPT.md 6.2, 6.3).
"""

import asyncio
import logging
import time

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.flows import FlowManager
from pipecat.frames.frames import (
    BotStoppedSpeakingFrame,
    EndFrame,
    ErrorFrame,
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
    MetricsFrame,
    OutputAudioRawFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSTextFrame,
)
from pipecat.metrics.metrics import LLMUsageMetricsData
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
from pipecat.processors.aggregators.llm_text_processor import LLMTextProcessor
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.turns.user_mute import MuteUntilFirstBotCompleteUserMuteStrategy
from pipecat.utils.time import time_now_iso8601
from pipecat.workers.runner import WorkerRunner

from voice_agent.call import PAUSE_S, FillGaps
from voice_agent.config import Business, Script, Settings
from voice_agent.flows.agent import node
from voice_agent.flows.gate import Gate
from voice_agent.flows.turns import Capture, turn_settings
from voice_agent.record import Recorder, Turn
from voice_agent.redact import redact
from voice_agent.speech.pool import OUT_RATE, SpeechPool
from voice_agent.speech.services import HEARD, Clauses, PoolSTT, PoolTTS

try:  # written by the guards agent; until it lands there are no guards beyond redaction and the tool gate
    from voice_agent.flows import guards as guard_hooks
except ImportError:
    guard_hooks = None

logger = logging.getLogger(__name__)
now = time.monotonic

MAX_TOKENS = 512  # a spoken reply is one or two sentences; a tool call with its arguments fits easily
UNCLEAR = "[the caller's words were lost on the line]"
GOODBYE_GRACE_S = 3.0  # the goodbye produced no sound by then: hang up anyway
GOODBYE_MAX_S = 15.0  # however the goodbye goes, the call ends this long after it was asked for
SETTLE_S = 0.5  # the bot fell quiet; if no more sound comes in this time, the goodbye is over
DRAFT_NOTE = "Digits heard so far for the "  # starts the developer note that carries a number across turns


def make_claude(settings: Settings):
    """Claude through Pipecat. The client finds its own credential: ANTHROPIC_API_KEY, or an `ant auth login` profile."""
    import anthropic
    from pipecat.services.anthropic.llm import AnthropicLLMService

    # Thinking and effort are left to Pipecat's per-model default (low effort for Haiku 5.5). One quick retry leaves time to tell the caller.
    return AnthropicLLMService(api_key="", client=anthropic.AsyncAnthropic(max_retries=1), settings=AnthropicLLMService.Settings(
        model=settings.agent_model, enable_prompt_caching=True, max_tokens=MAX_TOKENS))


def _text(content) -> str:
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content or "")


class WordsSTT(PoolSTT):
    """The pool's STT, sending the caller's new words in each transcript instead of only a marker.

    The turn strategies in voice_agent/flows/turns.py read transcripts: to count words before a barge-in, drop backchannels and count
    digits in capture mode. Each pause sends only the words added since the last one, so Pipecat's joined copy does not repeat them.
    TurnIn still gives the LLM the STT's own whole turn. A pause with no new words sends the marker, as Pipecat ends a turn only on text.
    """

    def __init__(self, stream, on_text):
        super().__init__(stream, on_text)
        self._sent = ""

    def next_turn(self):
        super().next_turn()
        self._sent = ""

    async def _read(self):
        await self.read()
        if not self._user_speaking:
            self.request_finalize()
            self.confirm_finalize()
        text = self.turn.text or ""
        # Words the engine changed after they were sent are not sent again; the whole turn still reaches the LLM.
        new = text[len(self._sent):].strip() if text.startswith(self._sent) else ""
        self._sent = text if text.startswith(self._sent) else self._sent
        await self.push_frame(TranscriptionFrame(new or HEARD, self._user_id, time_now_iso8601()))


class TurnIn(FrameProcessor):
    """Before the LLM: each finished caller turn passes the gate once, and the LLM gets the caller's words, redacted."""

    def __init__(self, call):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction is FrameDirection.DOWNSTREAM:
            if not self._call.caller_turn(frame.context):
                return
        elif isinstance(frame, ErrorFrame) and direction is FrameDirection.UPSTREAM:
            self._call.llm_error(frame.error)
        await self.push_frame(frame, direction)


class LlmMark(FrameProcessor):
    """Right after the LLM: when its first words came, the tokens it used, and whether the reply asks for a number."""

    def __init__(self, call):
        super().__init__()
        self._call, self._reply = call, []

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMFullResponseStartFrame):
            self._reply = []
        elif isinstance(frame, LLMTextFrame) and frame.text:
            self._call.mark("llm_first")
            self._call.answered = True
            self._reply.append(frame.text)
        elif isinstance(frame, LLMFullResponseEndFrame) and self._reply:  # a tool call alone says nothing, and changes nothing
            self._call.capture.follow("".join(self._reply))
            self._reply = []
        elif isinstance(frame, MetricsFrame):
            for d in frame.data:
                if isinstance(d, LLMUsageMetricsData):
                    self._call.add_usage(d.value)
        await self.push_frame(frame, direction)


class Tail(FrameProcessor):
    """After TTS: notes what was said, and hangs up once the goodbye that end_call asked for has been heard."""

    def __init__(self, call):
        super().__init__()
        self._call = call
        self._goodbye = self._armed = False  # this response is the goodbye; it has been fully produced
        self._goodbye_sound = False  # some of the goodbye has reached the speaker
        self._sound_at = 0.0

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        call = self._call
        if direction is FrameDirection.DOWNSTREAM:
            if isinstance(frame, LLMFullResponseStartFrame):
                self._goodbye = call.gate.hang_up
                self._goodbye_sound = False
            elif isinstance(frame, TTSAudioRawFrame):
                call.mark("audio")
                self._sound_at = now()
                if self._goodbye:
                    self._goodbye_sound = True
            elif isinstance(frame, TTSTextFrame) and frame.text:
                call.said.append(frame.text)
            elif isinstance(frame, LLMFullResponseEndFrame) and self._goodbye and not self._armed:
                self._armed = True
                self.create_task(self._end_later(GOODBYE_GRACE_S, only_if_silent=True), "goodbye-grace")
                self.create_task(self._end_later(GOODBYE_MAX_S), "goodbye-limit")
            elif isinstance(frame, InterruptionFrame):
                call.errors.append("interrupted by the caller")
        elif isinstance(frame, BotStoppedSpeakingFrame):
            call.bot_stopped()
            if self._armed and self._goodbye_sound:
                self.create_task(self._settled(), "goodbye-settle")
        await self.push_frame(frame, direction)

    async def _settled(self):
        heard = self._sound_at
        await asyncio.sleep(SETTLE_S)
        if self._sound_at == heard:  # no more of the goodbye is on its way
            await self._call.hang_up()

    async def _end_later(self, seconds, only_if_silent=False):
        await asyncio.sleep(seconds)
        if not (only_if_silent and self._goodbye_sound):
            await self._call.hang_up()


class AgentCall:
    """The agent path's counterpart of voice_agent.call.Call: run(transport) and cancel(), with the same records."""

    connection = None

    def __init__(self, call_id: str, channel: str, business: Business, script: Script, audio: dict[str, bytes], settings: Settings,
                 pool: SpeechPool | None, recorder: Recorder, gate: Gate, *, llm=None, stt=None, tts=None,
                 pre_guards: list[FrameProcessor] | None = None, post_guards: list[FrameProcessor] | None = None,
                 user_params: dict | None = None):
        """llm, stt and tts replace Claude and the speech pool (tests). Only Claude's answers are recorded as not simulated."""
        self.id, self.channel, self.business, self.script, self.audio = call_id, channel, business, script, audio
        self.settings, self.gate, self._recorder, self._pool = settings, gate, recorder, pool
        self.real_llm = llm is None
        self._llm, self._stt, self._tts = llm, stt, tts
        self._stream = None
        self._pre, self._post, self._user_params = pre_guards, post_guards, user_params
        self.capture = Capture()  # shared with the stop strategy: whether a number is being given, and its digits so far
        self.call_notice = script.lines.get("recording_answer", "This call is transcribed.")
        self.context = LLMContext()
        self.worker: PipelineWorker | None = None
        self.flow: FlowManager | None = None
        self.ended = False
        self._opening = False  # the opening is playing
        self._user_count = 0  # caller messages already passed to the gate
        self._turns, self._open, self._done_seen = 0, False, 0
        self._tasks: list[asyncio.Task] = []
        self._begin()

    # --- per turn
    def _begin(self):
        self.marks: dict[str, float] = {}
        self.said: list[str] = []
        self.errors: list[str] = []
        self.heard, self.answered, self.usage = "", False, None

    def mark(self, name):
        self.marks.setdefault(name, now())

    def add_usage(self, u):
        if self.usage is None:
            self.usage = {"input": 0, "cached": 0, "output": 0}
        self.usage["input"] += (u.prompt_tokens or 0) + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0)
        self.usage["cached"] += u.cache_read_input_tokens or 0
        self.usage["output"] += u.completion_tokens or 0

    def caller_turn(self, context: LLMContext) -> bool:
        """A context on its way to the LLM. True lets it run. Pipecat's copy of the turn is replaced by one redacted message."""
        messages = context.get_messages()
        users = [m for m in messages if m.get("role") == "user"]
        fresh = users[self._user_count:]  # Pipecat's copy of this turn: words, or only the STT's markers
        if not messages or messages[-1].get("role") != "user" or not fresh:
            return True  # not a new caller turn: a repeated run, or a run Flows asked for
        if isinstance(self._stt, PoolSTT):  # its own copy is whole and in order, where Pipecat's is pieces joined
            text = self._stt.turn.text
            self._stt.next_turn()
        else:
            text = " ".join(_text(m.get("content")) for m in fresh)
        context.set_messages([m for m in messages if not any(m is f for f in fresh)])
        self._user_count = len(users) - len(fresh)
        if text is not None and not text.replace(HEARD, "").strip():
            return False  # sound without words: nothing to answer
        self._record_turn()
        self._turns += 1
        self._open = True
        self.mark("turn")
        self.heard = UNCLEAR if text is None else redact(" ".join(text.split()))
        if text is None:
            self.errors.append("caller audio lost")
        self.gate.caller_said(self.heard)
        context.set_messages([m for m in context.get_messages() if not _text(m.get("content")).startswith(DRAFT_NOTE)])
        context.add_message({"role": "user", "content": self.heard})
        if self.capture.active and self.capture.draft:  # a number said across two turns reaches the LLM whole, never in a record
            context.add_message({"role": "developer", "content": f"{DRAFT_NOTE}{self.capture.kind}: {self.capture.draft}. "
                                 "Use these digits for the read-back if the caller has been giving this number across turns."})
        self._user_count += 1
        return True

    def llm_error(self, error):
        self.errors.append(f"pipeline error: {str(error)[:200]}")  # the LLM's, or speech lost on its way out
        if "llm_failed" in self.audio:
            self.play("llm_failed")

    def bot_stopped(self):
        if self._opening:
            self._opening = False
            self._recorder.add(Turn(self.id, self.business.id, self.channel, 0, "opening", agent=self.script.opening, prompt="flows/prompt.md",
                                    simulated=not self.real_llm))

    def play(self, name: str):
        """Speak a fixed line from its recorded sound, behind whatever is already queued."""
        text = self.script.opening if name == "opening" else self.script.lines[name]
        self._spawn(self.worker.queue_frames([LLMMessagesAppendFrame([{"role": "assistant", "content": text}], run_llm=False),
                                              OutputAudioRawFrame(self.audio[name], OUT_RATE, 1)]))

    def _record_turn(self):
        if not self._open:
            return
        self._open = False
        m = self.marks
        points = [("llm", m.get("turn"), m.get("llm_first")), ("speech", m.get("llm_first"), m.get("audio")),
                  ("total", m.get("turn"), m.get("audio"))]
        ms = {n: round((b - a) * 1000, 1) for n, a, b in points if a is not None and b is not None}
        t = Turn(self.id, self.business.id, self.channel, self._turns, "reply", caller=self.heard, agent=redact(" ".join(self.said), agent=True),
                 ms=ms, prompt="flows/prompt.md", simulated=not (self.real_llm and self.answered), errors=list(self.errors))
        if self.answered:
            t.model = self.settings.agent_model if self.real_llm else "stand-in"
        if self.usage:
            t.input_tokens, t.cached_tokens, t.output_tokens = self.usage["input"], self.usage["cached"], self.usage["output"]
        t.rupees = None  # Anthropic prices are not in cost/prices.toml yet
        t.tools, self._done_seen = self.gate.done[self._done_seen:], len(self.gate.done)
        self._recorder.add(t)
        self._begin()

    # --- building
    def _user_kwargs(self) -> dict:
        if self._user_params is not None:
            return dict(self._user_params)
        smart_turn = LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=PAUSE_S))  # the desk path's pause, not Pipecat's 3 s
        kw = {"vad_analyzer": SileroVADAnalyzer(), **turn_settings(self.capture, turn_analyzer=smart_turn)}
        # As on the desk path, the opening with its AI and recording notice is heard whole before the caller can take the turn.
        kw["user_mute_strategies"] = [MuteUntilFirstBotCompleteUserMuteStrategy(), *kw.get("user_mute_strategies", [])]
        return kw

    def _hooks(self, given, name) -> list[FrameProcessor]:
        if given is not None:
            return list(given)
        return list(getattr(guard_hooks, name)(self)) if guard_hooks and hasattr(guard_hooks, name) else []

    async def build(self, transport) -> PipelineWorker:
        if self._llm is None:
            self._llm = make_claude(self.settings)
        if self._stt is None:
            self._stream = self._pool.listen(self.id)
            self._stt = WordsSTT(self._stream, lambda: None)
        if self._tts is None:
            self._tts = PoolTTS(self._pool, lambda _s: None, self.business.said if getattr(self._pool, "checks_itself", False) else str)
        user_kwargs = await asyncio.to_thread(self._user_kwargs)  # loading models takes tens of milliseconds, which other calls would hear
        pair = LLMContextAggregatorPair(self.context, user_params=LLMUserAggregatorParams(**user_kwargs))
        self.pipeline = Pipeline([
                transport.input(), FillGaps(), self._stt, pair.user(), TurnIn(self), *self._hooks(self._pre, "pre_llm"),
                self._llm, LlmMark(self), LLMTextProcessor(text_aggregator=Clauses()), *self._hooks(self._post, "post_llm"),
                self._tts, Tail(self), transport.output(), pair.assistant()])
        self.worker = PipelineWorker(
            self.pipeline,
            params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=OUT_RATE, enable_metrics=True, enable_usage_metrics=True),
            enable_rtvi=False,  # it would let the browser put text into the conversation
            idle_timeout_secs=None)
        self.flow = FlowManager(llm=self._llm, context_aggregator=pair, worker=self.worker, transport=transport)
        return self.worker

    # --- the server's keypad routes: this path has no on-screen keypad yet, so it is always closed
    def keypad_shown(self, opening: str) -> bool:
        return False

    def keypad_digits(self, opening: str, digits: str) -> str:
        return "closed"

    # --- life
    async def connected(self):
        """The caller is on the line: the node is set up, then the fixed opening plays. The caller speaks first after it."""
        if self.ended or self._opening:
            return
        await self.flow.initialize(node(self.business, self.gate, self.call_notice))
        self._opening = True
        self.play("opening")

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self._tasks.append(task)
        task.add_done_callback(self._tasks.remove)

    async def hang_up(self):
        """Lets what is already queued play, then closes."""
        if not self.ended:
            self.ended = True
            await self.worker.queue_frame(EndFrame())

    async def cancel(self):
        self.ended = True
        if self.worker:
            await self.worker.cancel()

    async def _time_limit(self):
        await asyncio.sleep(self.settings.max_call_s)
        if not self.ended:
            self.errors.append("time limit")
            if "time_up" in self.audio:
                self.play("time_up")
            await self.hang_up()

    async def run(self, transport):
        if self.worker is None:
            await self.build(transport)

        @transport.event_handler("on_client_connected")
        async def on_connected(_t, _c):
            await self.connected()

        @transport.event_handler("on_client_disconnected")
        async def on_disconnected(_t, _c):
            await self.cancel()

        began = now()
        limit = asyncio.create_task(self._time_limit(), name=f"call-limit-{self.id}")
        try:
            if not self.ended:  # hung up before it began
                runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
                await runner.add_workers(self.worker)
                await runner.run()
        finally:
            self.ended = True
            limit.cancel()
            await asyncio.gather(limit, *self._tasks, return_exceptions=True)
            if self._opening:
                self.errors.append("the opening was not heard to the end")
            self._record_turn()
            if self._stream:
                await self._stream.close()
            self._recorder.add(Turn(self.id, self.business.id, self.channel, self._turns, "call_end", ms={"length": round((now() - began) * 1000)},
                                    simulated=not self.real_llm, errors=list(self.errors)))
