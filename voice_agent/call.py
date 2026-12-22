"""One call: the pipeline, the opening, fixed lines, limits, records and a clean end."""

import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum, auto

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    DataFrame,
    EndFrame,
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMTextFrame,
    MetricsFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import LLMUsageMetricsData
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
from pipecat.processors.aggregators.llm_text_processor import LLMTextProcessor
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.turns.user_mute.base_user_mute_strategy import BaseUserMuteStrategy
from pipecat.turns.user_start import VADUserTurnStartStrategy
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from voice_agent.config import Business, Script, Settings
from voice_agent.llm import make_llm
from voice_agent.record import Costs, Recorder, Turn
from voice_agent.redact import redact
from voice_agent.speech.pool import OUT_RATE, SpeechPool
from voice_agent.speech.services import EMPTY, LOST, Clauses, PoolSTT, PoolTTS

logger = logging.getLogger(__name__)
now = time.monotonic

# The caller must hear something within 2 s of going quiet (SPEC 8). Ending the turn takes about 0.4 s of that.
REPLY_S = 1.4  # from the end of the turn to the first audio of the reply
STALL_S = 1.2  # silence in the middle of a reply before it is given up
PAUSE_S = 1.5  # Smart Turn thinks they have not finished: how much more silence before answering anyway (Pipecat's 3 s breaks the 2 s limit)
OPENING_S = 5.0  # an opening that has not started by now cannot be played


class Phase(Enum):
    CONNECTING = auto()
    OPENING = auto()
    LISTENING = auto()
    REPLYING = auto()  # from the end of the caller's turn until the reply has been heard
    LINE = auto()  # a fixed line is playing
    ENDING = auto()


@dataclass
class PlayLine(DataFrame):
    """Travels behind any speech already on its way, then becomes the line's audio."""

    line: str = ""  # not "name": Pipecat sets that on every frame


class Muted(BaseUserMuteStrategy):
    """The caller is not heard until the opening has played, or while the agent speaks: interruptions come in phase 2."""

    def __init__(self, call):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame) -> bool:
        return self._call.phase not in (Phase.LISTENING, Phase.REPLYING) or self._call.speaking


class FillGaps(FrameProcessor):
    """Phones and WhatsApp send nothing while the caller is quiet. Without silence, nobody notices that they stopped speaking."""

    GAP_S, PIECE_S = 0.1, 0.02

    def __init__(self):
        super().__init__()
        self._last, self._task = None, None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self._last = now()
            self._task = self._task or self.create_task(self._fill(frame.sample_rate), "fill-gaps")
        await self.push_frame(frame, direction)

    async def _fill(self, rate):
        while True:
            await asyncio.sleep(self.GAP_S / 2)
            while now() - self._last > self.GAP_S:
                await self.push_frame(InputAudioRawFrame(b"\0\0" * int(rate * self.PIECE_S), rate, 1))
                self._last += self.PIECE_S

    async def cleanup(self):
        if self._task:
            await self.cancel_task(self._task)
        await super().cleanup()


class Gate(FrameProcessor):
    """Before the LLM: every caller turn passes here once, whole."""

    def __init__(self, call):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        call = self._call
        if isinstance(frame, LLMContextFrame) and direction is FrameDirection.DOWNSTREAM:
            if not call.take_turn(frame.context):
                return
        elif isinstance(frame, ErrorFrame) and direction is FrameDirection.UPSTREAM:
            call.failed(frame.error)
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            call.speech_ended_at = now() - frame.stop_secs
            call.caller_speaking = False
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            call.caller_speaking = True
        await self.push_frame(frame, direction)


class Mouth(FrameProcessor):
    """After speech synthesis: sees everything about to be played, and plays the fixed lines."""

    def __init__(self, call):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        call = self._call
        if isinstance(frame, PlayLine):
            await self._play(frame.line)
            return
        if isinstance(frame, TTSAudioRawFrame):
            call.audio_out(len(frame.audio) / 2 / frame.sample_rate)
        elif isinstance(frame, TTSTextFrame):
            call.said.append(frame.text)
        elif isinstance(frame, MetricsFrame):
            for d in frame.data:
                if isinstance(d, LLMUsageMetricsData):
                    call.usage = d.value
        elif isinstance(frame, LLMFullResponseEndFrame):
            call.llm_done = True
        elif isinstance(frame, BotStartedSpeakingFrame) and direction is FrameDirection.UPSTREAM:
            call.playback_started()
        elif isinstance(frame, BotStoppedSpeakingFrame) and direction is FrameDirection.UPSTREAM:
            await call.playback_stopped()
        await self.push_frame(frame, direction)

    async def _play(self, name):
        pcm, context = self._call.audio[name], f"line-{name}"
        self._call.line_starting(name)
        await self.push_frame(TTSStartedFrame(context_id=context))
        self._call.audio_out(len(pcm) / 2 / OUT_RATE)
        await self.push_frame(TTSAudioRawFrame(pcm, OUT_RATE, 1, context_id=context))
        await self.push_frame(TTSStoppedFrame(context_id=context))


class FirstText(FrameProcessor):
    """Between the LLM and clause splitting: notes when the reply's first words arrive."""

    def __init__(self, call):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMTextFrame) and frame.text:
            self._call.mark("llm_first")
        await self.push_frame(frame, direction)


class Call:
    def __init__(self, call_id: str, channel: str, business: Business, script: Script, audio: dict[str, bytes],
                 settings: Settings, pool: SpeechPool, recorder: Recorder, costs: Costs):
        self.id, self.channel, self.business, self.script, self.audio = call_id, channel, business, script, audio
        self.settings, self._recorder, self._costs = settings, recorder, costs
        self.phase, self.speaking, self.caller_speaking = Phase.CONNECTING, False, False
        self.speech_ended_at = now()
        self._stream = pool.listen(call_id)
        self._pool = pool
        self._turns, self._empties, self._line, self._line_begun = 0, 0, "", False
        self._tasks: list[asyncio.Task] = []
        self._begin()

    # --- what the current reply is made of
    def _begin(self):
        self.marks: dict[str, float] = {}
        self.said: list[str] = []
        self.errors: list[str] = []
        self.usage, self.llm_done, self.play_until, self.heard, self._llm_started = None, False, 0.0, "", False

    def mark(self, name):
        self.marks.setdefault(name, now())

    def audio_out(self, seconds):
        self.mark("audio")
        self.play_until = max(self.play_until, now()) + seconds

    def _on_text(self):
        self.text_at = now()

    def _on_wait(self, seconds):
        self.marks["tts_wait"] = self.marks.get("tts_wait", 0.0) + seconds

    def take_turn(self, context: LLMContext) -> bool:
        """The caller's turn is over. True sends it to the LLM."""
        message = context.get_messages()[-1]
        raw = str(message["content"])
        self._begin()
        self.mark("turn")
        self._turns += 1
        lost, words = LOST in raw, " ".join(raw.replace(LOST, " ").replace(EMPTY, " ").split())
        if lost or not words or self.phase is not Phase.LISTENING:
            context.set_messages(context.get_messages()[:-1])  # never part of the conversation, so the LLM cannot see it
            if self.phase is not Phase.LISTENING:
                return False
            if lost:
                self.errors.append("caller audio lost")
                self.say("say_again")
            else:
                self._empties += 1
                if self._empties % 2:  # not twice in a row: it may only be noise
                    self.say("say_again")
            return False
        self._empties = 0
        self.heard = message["content"] = redact(words)
        self.phase, self._llm_started = Phase.REPLYING, True
        return True

    # --- failures
    def failed(self, error):
        self.errors.append(redact(str(error))[:200])
        logger.warning("call %s: %s", self.id, self.errors[-1])
        if self.phase is Phase.REPLYING:
            self.say("llm_failed")

    async def _watch(self):
        """Ends a reply that has gone quiet, and enforces the call's time limit."""
        start, warned = now(), False
        while self.phase is not Phase.ENDING:
            await asyncio.sleep(0.05)
            t = now()
            never_connected = self.phase is Phase.CONNECTING and t - start > OPENING_S + 10
            if never_connected or (self.phase is Phase.OPENING and not self.speaking and t - self.marks["asked"] > OPENING_S):
                logger.error("call %s: the opening could not be played, ending the call", self.id)
                await self.hang_up()
            elif self.phase is Phase.REPLYING:
                quiet = t > self.play_until + STALL_S if self.play_until else t > self.marks["turn"] + REPLY_S
                if quiet and not (self.llm_done and self.speaking):
                    self.errors.append("reply timed out")
                    await self._gate.push_frame(InterruptionFrame())
                    self.speaking = False
                    self.say("llm_failed")
            elif self.phase is Phase.LISTENING and not self.caller_speaking:
                if t - start > self.settings.max_call_s:
                    self._begin()
                    self.say("time_up")
                elif not warned and t - start > self.settings.max_call_s - self.settings.warn_before_s:
                    warned = True
                    self._begin()
                    self.say("time_warning")

    # --- speaking
    def say(self, name):
        """Queue a fixed line. It plays after anything already being spoken."""
        self.phase, self._line, self._line_begun = Phase.LINE, name, False
        self.marks["asked"] = now()
        self._spawn(self._gate.push_frame(PlayLine(line=name)))

    def line_starting(self, name):
        text = self.script.opening if name == "opening" else self.script.lines[name]
        self.said.append(text)
        self._line_begun = True  # a stop before this belongs to the reply it interrupted
        self._context.add_message({"role": "assistant", "content": text})

    def playback_started(self):
        self.speaking = True
        self.mark("playing")

    async def playback_stopped(self):
        self.speaking = False
        if self.phase is Phase.OPENING:
            self._record("opening")
            self.phase = Phase.LISTENING
        elif self.phase is Phase.LINE and self._line_begun:
            self._record("reply" if self._llm_started else "fixed_line")
            if self._line == "time_up":
                await self.hang_up()
            else:
                self.phase = Phase.LISTENING
        elif self.phase is Phase.REPLYING and self.llm_done:
            self._record("reply")
            self.phase = Phase.LISTENING

    # --- records
    def _record(self, kind):
        m, u = self.marks, self.usage
        ms = {}
        if kind != "opening" and "turn" in m:
            points = [("end_of_turn", self.speech_ended_at, m["turn"]), ("speech_to_text", self.speech_ended_at, getattr(self, "text_at", None)),
                      ("llm", m["turn"], m.get("llm_first")), ("speech", m.get("llm_first", m["turn"]), m.get("audio")),
                      ("playout", m.get("audio"), m.get("playing")), ("total", self.speech_ended_at, m.get("playing"))]
            ms = {n: round((b - a) * 1000, 1) for n, a, b in points if a is not None and b is not None}
            ms["speech_wait"] = round(m.get("tts_wait", 0.0) * 1000, 1)
        t = Turn(self.id, self.business.id, self.channel, self._turns, kind, caller=self.heard, agent=redact(" ".join(self.said)), ms=ms,
                 prompt=f"system.{self.settings.prompt_version}", simulated=self.settings.llm == "fake", errors=list(self.errors))
        if self._llm_started:
            t.model = self.settings.llm_model
            if u:
                t.input_tokens, t.cached_tokens = u.prompt_tokens, u.cache_read_input_tokens or 0
                t.output_tokens, t.reasoning_tokens = u.completion_tokens, u.reasoning_tokens or 0
                t.rupees = self._costs.rupees(t.input_tokens, t.cached_tokens, t.output_tokens)
            else:
                t.rupees = None  # the request was made but its token count never arrived
        self._recorder.add(t)

    # --- life
    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self._tasks.append(task)
        task.add_done_callback(self._tasks.remove)

    async def hang_up(self):
        """Lets what is already queued play, then closes."""
        if self.phase is not Phase.ENDING:
            if self.phase in (Phase.CONNECTING, Phase.OPENING):
                self._ended_early = self.phase
            self.phase = Phase.ENDING
            await self._worker.queue_frame(EndFrame())

    async def cancel(self):
        if self.phase is not Phase.ENDING:  # a hang-up and the disconnect it causes both land here
            self._ended_early = self.phase
            self.phase = Phase.ENDING
        await self._worker.cancel()

    async def run(self, transport):
        s = self.settings
        self._context = LLMContext()
        smart_turn = LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=PAUSE_S))
        turns = UserTurnStrategies(start=[VADUserTurnStartStrategy(enable_interruptions=False)],
                                   stop=[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=smart_turn)])
        pair = LLMContextAggregatorPair(self._context, user_params=LLMUserAggregatorParams(
            user_turn_strategies=turns, user_mute_strategies=[Muted(self)]))
        self._gate = Gate(self)
        self._worker = PipelineWorker(
            Pipeline([
                transport.input(), FillGaps(), PoolSTT(self._stream, self._on_text), pair.user(), self._gate,
                make_llm(s, self.script.system), FirstText(self), LLMTextProcessor(text_aggregator=Clauses(), text_transforms=[("*", _redact)]),
                PoolTTS(self._pool, self._on_wait), Mouth(self), transport.output(), pair.assistant()]),
            params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=OUT_RATE, enable_metrics=True, enable_usage_metrics=True),
            enable_rtvi=False,  # it would let the browser put text into the conversation
            idle_timeout_secs=None)  # the time limit here ends quiet calls; Pipecat's would end every call on the runner
        self._ended_early = None

        @transport.event_handler("on_client_connected")
        async def connected(_t, _c):
            if self.phase is Phase.CONNECTING:
                self.phase, self.marks["asked"] = Phase.OPENING, now()
                await self._worker.queue_frame(PlayLine(line="opening"))

        @transport.event_handler("on_client_disconnected")
        async def disconnected(_t, _c):
            await self.cancel()

        watch = asyncio.create_task(self._watch(), name=f"call-watch-{self.id}")
        runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        began = now()
        try:
            await runner.add_workers(self._worker)
            await runner.run()
        finally:
            last, self.phase = self._ended_early or self.phase, Phase.ENDING
            watch.cancel()
            await asyncio.gather(watch, *self._tasks, return_exceptions=True)
            await self._stream.close()
            if last in (Phase.CONNECTING, Phase.OPENING):
                self.errors.append("the opening was not heard to the end")
                self._record("opening")
            elif last in (Phase.REPLYING, Phase.LINE):
                self.errors.append("the caller left during the reply")
                self._record("reply" if self._llm_started else "fixed_line")
            self._begin()
            self.marks.clear()
            if self._stream.dropped:
                self.errors.append(f"{self._stream.dropped} bytes of caller audio dropped")
            self._recorder.add(Turn(self.id, self.business.id, self.channel, self._turns, "call_end", ms={"length": round((now() - began) * 1000)},
                                    simulated=s.llm == "fake", errors=list(self.errors)))


async def _redact(text, _type):
    return redact(text)
