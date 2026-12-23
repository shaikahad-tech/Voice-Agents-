"""One call: the pipeline, the opening, fixed lines, limits, records and a clean end."""

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass
from enum import Enum, auto

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    DataFrame,
    EndFrame,
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    InputDTMFFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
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

from voice_agent.config import NUMBER_LINES, Business, Script, Settings, fill
from voice_agent.desk import Act, Desk, Do, danger
from voice_agent.guards import Shorten, asks_recording, offers_secret
from voice_agent.limits import LlmGate
from voice_agent.llm import make_llm
from voice_agent.numbers import SAY, Capture, Format, Kind, Say, Step, find, groups, may_hold_number, wanted, without_numbers
from voice_agent.record import Costs, Recorder, Turn
from voice_agent.redact import REMOVED, redact
from voice_agent.speech.pool import OUT_RATE, SpeechLost, SpeechPool
from voice_agent.speech.services import HEARD, Clauses, PoolSTT, PoolTTS

logger = logging.getLogger(__name__)
now = time.monotonic

# The caller must hear something within 2 s of going quiet (SPEC 8). Ending the turn takes about 0.4 s of that.
REPLY_S = 1.4  # from the end of the turn to the first audio of the reply
STALL_S = 1.2  # silence in the middle of a reply before it is given up
FILLER_S = 1.6  # after the caller stops, if nothing has been said yet: a caller hears it about 0.25 s later, inside the 2 s limit
PAUSE_S = 1.3  # Smart Turn thinks they have not finished: how much more silence before answering anyway (Pipecat's 3 s breaks the 2 s limit)
DIGIT_PAUSE_S = 1.2  # quiet that ends a number: longer than the pauses between digits said one by one, short enough to answer within 2 s
MISSING_PAUSE_S = 1.55  # the same, when digits are plainly still missing
DIGITS_S = 20.0  # the longest wait for a number to be finished, if the line never goes quiet
OVERTIME_S = 15.0  # past the time limit, a call that never pauses is cut off
GROUP_PAUSE_S = 0.25  # between groups of digits, so a caller can follow them
# Lines the LLM never sees.
PRIVATE = {"order_status", "order_status_no_day", "ticket_done", "callback_phone", "callback_choice", "callback_confirm", "callback_done",
           "keypad_open_phone", "keypad_wrong_phone"}
REFERENCE = "<reference>"
KEYPAD_SHOWN_S = 1.2  # the page must confirm the keypad is on screen; the line that announces it waits for that
KEYPAD_S = 60.0  # finding a bill and typing ten digits
KEY_GAP_S = 5.0  # this long after the last phone key, the number counts as finished without a hash
KEYPAD_TRIES = 3  # entries of the wrong length before giving up
SPEECH_GONE_S = 6.0  # no worker of a kind for this long: stop trying to talk
OPENING_S = 5.0  # an opening that has not started by now cannot be played


def _lasting(message) -> bool:
    """False for Pipecat's markers, and for passages, which belong to one turn only."""
    text = str(message["content"])
    return HEARD not in text and not text.startswith(REFERENCE)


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
    groups: tuple[str, ...] = ()  # digits to read out inside the line


@dataclass
class Keypad:
    """One opening of the on-screen keypad. Input counts only with its ID."""

    id: str
    asked_at: float
    shown: bool = False
    wrong: int = 0


class Muted(BaseUserMuteStrategy):
    """The caller is not heard until the opening has played, or while the agent speaks: interruptions come in phase 2."""

    def __init__(self, call):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame) -> bool:
        return self._call.phase not in (Phase.LISTENING, Phase.REPLYING) or self._call.speaking


class Deaf(FrameProcessor):
    """A busy call plays lines and takes keys. What the caller says goes nowhere."""

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if not isinstance(frame, InputAudioRawFrame):
            await self.push_frame(frame, direction)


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
            if not await call.take_turn(frame.context):
                return
        elif isinstance(frame, ErrorFrame) and direction is FrameDirection.UPSTREAM:
            call.failed(frame.error)
        elif isinstance(frame, InputDTMFFrame):
            call.key(frame.button.value)
            return  # goes no further, so that no key is ever logged or read as text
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
            await self._play(frame.line, frame.groups)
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
            call._llm_worked()
        elif isinstance(frame, BotStartedSpeakingFrame) and direction is FrameDirection.UPSTREAM:
            call.playback_started()
        elif isinstance(frame, BotStoppedSpeakingFrame) and direction is FrameDirection.UPSTREAM:
            await call.playback_stopped()
        await self.push_frame(frame, direction)

    async def _play(self, name, groups):
        pcm, context = self._call.line_audio(name, groups), f"line-{name}"
        self._call.line_starting(name, groups)
        await self.push_frame(TTSStartedFrame(context_id=context))
        self._call.audio_out(len(pcm) / 2 / OUT_RATE)
        await self.push_frame(TTSAudioRawFrame(pcm, OUT_RATE, 1, context_id=context))
        await self.push_frame(TTSStoppedFrame(context_id=context))


    async def fill(self, name):
        """Says something short at once, ahead of a reply that is still being made. It waits behind nothing."""
        pcm, context = self._call.audio[name], f"filler-{name}"
        self._call.filling = True
        self._call.play_until = now() + len(pcm) / 2 / OUT_RATE
        await self.push_frame(TTSStartedFrame(context_id=context, append_to_context=False))
        await self.push_frame(TTSAudioRawFrame(pcm, OUT_RATE, 1, context_id=context))
        await self.push_frame(TTSStoppedFrame(context_id=context))


class ReplyText(FrameProcessor):
    """Between the LLM and clause splitting: notes when the first words arrive, keeps the reply short, and answers for a silent LLM."""

    def __init__(self, call):
        super().__init__()
        self._call, self._reply = call, Shorten()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMFullResponseStartFrame):
            self._reply = Shorten()
        elif isinstance(frame, LLMTextFrame):
            if frame.text:
                self._call.mark("llm_first")
            frame.text = self._reply.add(frame.text)
            if not frame.text:
                return
        elif isinstance(frame, LLMFullResponseEndFrame):
            if rest := self._reply.end():
                await self.push_frame(LLMTextFrame(rest), direction)
            if self._reply.empty:
                self._call.nothing_said()
        await self.push_frame(frame, direction)


class Call:
    def __init__(self, call_id: str, channel: str, business: Business, script: Script, audio: dict[str, bytes],
                 settings: Settings, pool: SpeechPool, recorder: Recorder, costs: Costs, show=None, desk: Desk | None = None,
                 gate: LlmGate | None = None, busy=False, keys=False):
        """show(message) sends a small message to the caller's screen, and says whether it could. Without it there is no keypad.

        busy: plays recorded lines and takes keys, nothing else. keys: the caller has phone keys, which arrive as InputDTMFFrame, and no screen."""
        self._phone_keys, self._typed, self._typed_at = keys, "", 0.0
        self._busy, self._keys_only, self._llm, self._asked_llm, self._speech_seen = busy, False, gate or LlmGate(), False, now()
        self.id, self.channel, self.business, self.script, self.audio = call_id, channel, business, script, audio
        self.settings, self._recorder, self._costs = settings, recorder, costs
        self.phase, self.speaking, self.caller_speaking = Phase.CONNECTING, False, False
        self.speech_ended_at = now()
        self._stream = None if busy else pool.listen(call_id)
        self._pool = pool
        self._turns, self._empties, self._line, self._line_begun = 0, 0, "", False
        self._tasks: list[asyncio.Task] = []
        self._worker, self._ended_early = None, None
        self._show, self._capture, self.keypad = (lambda _: True) if keys else show, None, None
        self._finishing = False  # waiting for the rest of a number
        self.filling = False  # a filler is on its way or playing
        self._listening_since = 0.0  # when the agent last fell silent
        self._desk, self._at_desk, self._made, self._hang_up_after = desk, False, {}, False  # _made: lines with fields, as (words, sound)
        if desk:
            desk._waiting = self._looking_up
        self._then = None  # what to do once the current line has been heard
        self._stt = None if busy else PoolSTT(self._stream, self._on_text)
        self._begin()

    # --- what the current reply is made of
    def _begin(self):
        self.marks: dict[str, float] = {}
        self.said: list[str] = []
        self.errors: list[str] = []
        self.usage, self.llm_done, self.play_until, self.heard, self._llm_started = None, False, 0.0, "", False
        self._filled, self._stopped = False, False  # _stopped: the rest of this LLM reply must not be spoken

    def mark(self, name):
        self.marks.setdefault(name, now())

    def audio_out(self, seconds):
        self.mark("audio")
        self.play_until = max(self.play_until, now()) + seconds

    def _on_text(self):
        self.text_at = now()

    def _on_wait(self, seconds):
        self.marks["tts_wait"] = self.marks.get("tts_wait", 0.0) + seconds

    async def _finish_number(self):
        """Wait for the rest of a number that is being said slowly, then read the stream a last time (decision 34)."""
        limit, turn, pause, words_at = now() + DIGITS_S, self._stt.turn, DIGIT_PAUSE_S, 0.0
        while True:
            # The gate is held up by this wait and sees no new speech, so ask the ear, which does.
            while self.phase is Phase.LISTENING and now() < limit and (
                    self._stt.hears_speech or now() - max(self.speech_ended_at, self._stt.ended_at, words_at) < pause):
                await asyncio.sleep(0.02)
            before = turn.text
            await self._stt.read(final=True)
            grew = turn.text is not None and turn.text != before
            if now() >= limit or self.phase is not Phase.LISTENING:
                return
            if not self._capture:  # the number is still being given for the first time: wait again as long as digits keep coming
                if not grew or not find(turn.text) or self._whole_number(turn.text):
                    return
                words_at = now()
                continue
            if self._whole_number(turn.text):
                return
            if not grew:
                if pause == MISSING_PAUSE_S or not self._too_short(turn.text):
                    return
                pause = MISSING_PAUSE_S
                continue
            if self._capture.step is not Step.RETRY and not find(turn.text):
                return  # a late "right" after "yes that's" is no reason to keep them waiting
            pause = DIGIT_PAUSE_S
            # A short digit does not trigger voice detection. New words prove that they are still speaking, so the wait starts again,
            # and "One moment", which would mute them in the middle of the number, waits too.
            words_at = now()

    def _too_short(self, text) -> bool:
        """They are giving the number again, and what came so far has fewer digits than it must have."""
        need = 10 if self._capture.kind is Kind.PHONE else self.business.order_digits[0]
        return self._capture.step is Step.RETRY and 0 < max((len(h.digits) for h in find(text or "")), default=0) < need

    def _whole_number(self, text) -> bool:
        """The text already holds a number of exactly the expected length, so there is nothing more to wait for."""
        low, high = self.business.order_digits
        if not self._capture:  # it is not known yet which kind it will be
            return bool(text) and low == high and any(len(h.digits) == low for h in find(text) if low != 10)
        kind = self._capture.kind
        return bool(text) and (kind is Kind.PHONE or low == high) and any(Format(low, high).clean(kind, h.digits) for h in find(text))

    async def take_turn(self, context: LLMContext) -> bool:
        """The caller's turn is over. True sends it to the LLM."""
        turn = self._stt.turn
        if self.phase is Phase.LISTENING and not turn.text and turn.text is not None and self.speech_ended_at < self._listening_since + 0.2:
            # Sound from before the agent finished speaking. It cannot be an answer, and must not count as one.
            context.set_messages([m for m in context.get_messages() if _lasting(m)])
            self._stt.next_turn()
            return False
        if self.phase is Phase.LISTENING:
            self._begin()  # before the wait below, so that a "One moment" said during it is kept with this turn
        if self.phase is Phase.LISTENING and turn.text is not None and (
                self._capture or self.script.captures_numbers and may_hold_number(turn.text)):
            self._finishing = True
            await self._finish_number()  # adds to this same turn, even if a filler has started and the next turn with it
            self._finishing = False
            self.speech_ended_at = max(self.speech_ended_at, self._stt.ended_at)  # for the records and the filler
        text, gap = turn.text, turn.gap
        # Pipecat's own copy of a turn holds only markers. There can be two, if the caller went on during the wait.
        context.set_messages([m for m in context.get_messages() if _lasting(m)])
        self._stt.next_turn()
        if self.phase is not Phase.LISTENING or not turn.heard_from:
            return False  # not our turn to listen, or left over from pauses inside a turn that has already been answered
        self.mark("turn")
        self._turns += 1
        # Bare digits are an answer only if we had just asked for a number.
        asked = self._capture is not None or self._desk is not None and self._desk.wants is not None
        self.heard = redact(" ".join((text or "").split()), asked=asked)
        if self._desk and danger(self.heard):  # before anything else, also in the middle of a number
            self._capture = None
            self._close_keypad()
            return await self._ask_desk()
        if self._capture:
            self._empties = 0
            complete = self._capture.step is Step.RETRY and self._whole_number(text)
            self._capture_says(self._capture.turn(self.heard, damaged=text is None or gap and not complete))
            return False
        if text is None:
            self.errors.append("caller audio lost")
            self.say("say_again")
            return False
        found = wanted(self.heard, damaged=gap) if self.script.captures_numbers else []
        if not self.heard and not found:
            self._empties += 1
            if self._empties % 2:  # not twice in a row: it may only be noise
                self.say("say_again")
            return False
        self._empties = 0
        if "secret_offered" in self.script.lines and offers_secret(self.heard):
            return self._reply_with("secret_offered")
        if "secret_offered" in self.script.lines and REMOVED in self.heard and not found:
            return self._reply_with("which_number" if "which_number" in self.script.lines else "secret_offered")
        if "recording_answer" in self.script.lines and not found and asks_recording(self.heard):
            return self._reply_with("recording_answer")
        if found:
            if self._desk and self._desk.wants and len(found) == 1:  # we just asked for this kind
                found = [(self._desk.wants, found[0][1])]
            self._start_capture(found)
            return False
        if self._desk:
            return await self._ask_desk(damaged=gap)
        self._answer(self.heard)
        return True

    # --- the desk: what code decides instead of the LLM
    async def _looking_up(self):
        if self.phase in (Phase.LISTENING, Phase.REPLYING) and not self._filled:
            self._filled = True
            await self._mouth.fill("lookup_wait")

    async def _ask_desk(self, got=None, damaged=False) -> bool:
        """got: the numbers just confirmed. True sends the turn to the LLM."""
        heard, before, self._at_desk = self.heard, self.phase, True
        try:
            act: Act = await (self._desk.turn(heard, damaged) if got is None else self._desk.numbers(heard, got))
        finally:
            self._at_desk = False
        self.marks["turn"] = now()  # the reply's own time limit starts here
        if self.phase is not before:
            return False  # the call ended, or ran out of time, during a lookup
        if act.do is Do.LLM and not self._llm.allow(self.id):
            self.errors.append("the LLM is unavailable")
            act = self._desk.llm_down(heard)
        elif act.do is Do.LLM:
            self._asked_llm = True
            if act.passages:
                self._context.add_message({"role": "user", "content": f"{REFERENCE}\n" + "\n".join(act.passages) + "\n</reference>"})
            self._answer(heard)
            return True
        if got is None and act.name not in PRIVATE:
            self._context.add_message({"role": "user", "content": heard})
        self._hang_up_after = act.hang_up
        if act.do is Do.TEXT:
            self._made[act.name] = act.text, self.audio[act.name]
            self.say(act.name)
        elif act.fields:
            self.phase = Phase.REPLYING
            self._spawn(self._say_filled(act.name, act.fields))
        else:
            self.say(act.name)
        return False

    async def _say_filled(self, name, fields):
        text = fill(self.script.lines[name], **fields)
        try:
            pcm = b"".join([p async for p in self._pool.speak(text)])
        except SpeechLost as e:
            self.errors.append(f"speech lost: {e}")
            if self.phase is Phase.REPLYING:
                self.say("llm_failed")
            return
        if self.phase is Phase.REPLYING:
            self._made[name] = text, pcm
            self.say(name)

    async def _speakable(self, text, _type):
        """The last look at each piece of an LLM reply. A made-up figure or a false claim ends the reply, and code says something true."""
        text = redact(text, agent=True)
        if self._stopped:
            return ""
        if self._desk and self.phase is Phase.REPLYING and (instead := self._desk.check(text)):
            self._stopped = True
            self.errors.append(f"reply stopped: {instead}")
            self.say(instead)
            return ""
        return text

    def _reply_with(self, line) -> bool:
        """Answer with a fixed line. The LLM sees both sides later, but is not asked."""
        self._context.add_message({"role": "user", "content": self.heard})
        self.say(line)
        return False

    def _llm_worked(self):
        if self._asked_llm:
            self._asked_llm = False
            self._llm.worked(self.usage.total_tokens if self.usage else 0)

    def _llm_failed(self, why):
        if self._asked_llm:
            self._asked_llm = False
            self._llm.failed(why)

    def nothing_said(self):
        if self.phase is Phase.REPLYING and not self.errors:
            self.errors.append("the LLM returned nothing")
            self.say("empty_reply" if "empty_reply" in self.audio else "llm_failed")

    def _answer(self, text):
        self._context.add_message({"role": "user", "content": text})
        self.phase, self._llm_started = Phase.REPLYING, True

    # --- order and phone numbers
    def _start_capture(self, found):
        self._asked_with, self._found, self._got = self.heard, list(found), []
        self._next_number()

    def _next_number(self):
        kind, heard = self._found[len(self._got)]
        self._capture, self._capture_began = Capture(kind, Format(*self.business.order_digits), keypad=self._show is not None), now()
        self._capture_says(self._capture.start(heard))

    def _capture_says(self, say: Say | None):
        c = self._capture
        if c.step is Step.DONE:
            self._number_done()
        elif c.step is Step.GAVE_UP:
            self._number_done(gave_up=True)
        elif say is Say.KEYPAD and not self.keypad:
            self.keypad = Keypad(secrets.token_hex(8), now())
            if not self._show({"type": "keypad", "open": True, "id": self.keypad.id, "kind": c.kind.value}):
                self._keypad_failed("the page cannot be reached")
            elif self._phone_keys:
                self.keypad_shown(self.keypad.id)
            # Otherwise the line waits until the page says that the keypad is on screen.
        elif say:
            name = "keypad_open_phone" if say is Say.KEYPAD and self._phone_keys else say.value
            self.say(name, tuple(groups(c.kind, c.number)) if say is Say.CHECK else ())

    def _number_done(self, gave_up=False):
        c, self._capture = self._capture, None
        self._close_keypad()
        self._recorder.add(Turn(self.id, self.business.id, self.channel, self._turns, "capture", simulated=self.settings.llm == "fake", capture={
            "type": c.kind.value, "result": "gave_up" if gave_up else "confirmed", "by": c.by, "misses": c.misses, "exchanges": c.exchanges,
            "seconds": round(now() - self._capture_began, 1)}))
        self._got.append(None if gave_up else c.number)
        if gave_up:
            if self._desk:
                self._desk.gave_up()
            self._context.add_message({"role": "user", "content": self._with_numbers()})
            self.say(Say.GAVE_UP.value)
        elif c.by == "keypad":
            self.say(Say.THANKS.value, then=self._after_number)
        else:
            self._after_number()

    def _after_number(self):
        if len(self._got) < len(self._found):
            self._next_number()
            return
        self.heard = self._with_numbers()
        self.marks.setdefault("turn", now())
        if self._desk:
            self.phase = Phase.REPLYING  # not listening during a lookup
            self._spawn(self._after_numbers())
            return
        self._answer(self.heard)
        self._spawn(self._gate.push_frame(LLMContextFrame(context=self._context)))

    async def _after_numbers(self):
        if await self._ask_desk([(kind, n) for (kind, _), n in zip(self._found, self._got, strict=True)]):
            await self._gate.push_frame(LLMContextFrame(context=self._context))

    def _with_numbers(self):
        """The caller's sentence with each number as confirmed, or marked as not confirmed."""
        text, numbers = self._asked_with, self._got + [None] * (len(self._found) - len(self._got))
        marks = [chr(0xE100 + i) for i in range(len(self._found))]  # held in place while stray digits are taken out
        for (_, heard), mark in reversed(list(zip(self._found, marks, strict=True))):
            if heard:
                text = text[: heard.start] + mark + text[heard.end :]
        for (kind, heard), mark in zip(self._found, marks, strict=True):
            if not heard:
                text = f"{without_numbers(text)} ({kind.value} number {mark})"
        for mark, number in zip(marks, numbers, strict=True):
            text = text.replace(mark, number or "[number not confirmed]")
        return text.strip()

    def _close_keypad(self):
        if self.keypad:
            self._show({"type": "keypad", "open": False, "id": self.keypad.id})
            self.keypad = None

    def keypad_shown(self, opening: str) -> bool:
        if not self.keypad or self.keypad.id != opening:
            return False
        if not self.keypad.shown:
            self.keypad.shown = True
            self._begin()
            names = ("callback_keys_screen", "callback_keys_phone") if self._keys_only else (Say.KEYPAD.value, "keypad_open_phone")
            self._typed = ""
            self.say(names[self._phone_keys])
        return True

    def keypad_digits(self, opening: str, digits: str) -> str:
        """'accepted', 'wrong' (try again) or 'closed'."""
        if not (self._capture or self._keys_only) or not self.keypad or self.keypad.id != opening or not self.keypad.shown:
            return "closed"
        if self._keys_only and (phone := Format().clean(Kind.PHONE, digits)):
            self._close_keypad()
            self._begin()
            self.phase, self._at_desk, self.marks["turn"] = Phase.REPLYING, True, now()
            self._spawn(self._save_keys(phone))
            return "accepted"
        if self._capture and self._capture.keys(digits):
            self._begin()
            self._number_done()
            return "accepted"
        self.keypad.wrong += 1
        if self.keypad.wrong < KEYPAD_TRIES:
            return "wrong"
        self._keypad_failed("too many wrong entries")
        return "closed"

    def _keypad_failed(self, why):
        if self._keys_only:
            self._end_keys("callback_keys_none" if self.keypad.shown else "callback_no_keys")
            return
        self._begin()
        self.errors.append(f"keypad: {why}")
        self._capture.close()
        self._number_done(gave_up=True)

    # --- failures
    def failed(self, error):
        self.errors.append(redact(str(error))[:200])
        logger.warning("call %s: %s", self.id, self.errors[-1])
        if self.phase is Phase.REPLYING:
            if not self.errors[-1].startswith("speech lost"):
                self._llm_failed(str(error))
            self.say("llm_failed")

    # --- a callback request made with keys alone: when all lines are busy, or speech has failed
    def _ask_for_keys(self):
        self._keys_only, self._capture = True, None
        self._close_keypad()
        self.keypad = Keypad(secrets.token_hex(8), now())
        self.phase = Phase.LISTENING
        if not self._show or not self._show({"type": "keypad", "open": True, "id": self.keypad.id, "kind": "phone"}):
            self._end_keys("callback_no_keys")
        elif self._phone_keys:
            self.keypad_shown(self.keypad.id)

    def key(self, button: str):
        """A phone key. Counts only while the keypad is open: people type card numbers and OTPs by habit."""
        if not self.keypad or not self.keypad.shown:
            return
        self._typed_at = now()
        if button == "#":
            self._keys_done()
        elif button == "*":
            self._typed = ""
        elif button.isdigit() and len(self._typed) < 14:
            self._typed += button

    def _keys_done(self):
        typed, self._typed = self._typed, ""
        if typed and self.keypad_digits(self.keypad.id, typed) == "wrong":
            self.keypad.asked_at = now()
            self._begin()
            self.say("callback_keys_wrong" if self._keys_only else "keypad_wrong_phone")

    def _end_keys(self, line):
        self._close_keypad()
        self._begin()
        self._at_desk, self._hang_up_after = False, True
        self.say(line)

    async def _save_keys(self, phone):
        saved = self._desk is not None and await self._desk.save_keyed_callback(phone)
        if self.phase is Phase.REPLYING:
            self._end_keys("callback_keys_saved" if saved else "callback_keys_failed")

    async def _speech_gone(self):
        self.errors.append("no speech worker")
        await self._gate.push_frame(InterruptionFrame())
        self.speaking = False
        self._capture = None
        self.say("speech_failed", then=self._ask_for_keys)

    async def _watch(self):
        """Ends a reply that has gone quiet, and enforces the call's time limit."""
        start, warned = now(), False
        while self.phase is not Phase.ENDING:
            await asyncio.sleep(0.05)
            t = now()
            if not self._busy and all(up for up, _ in self._pool.ready().values()):
                self._speech_seen = t
            elif (not self._busy and self.script.takes_keys and not self._keys_only and t - self._speech_seen > SPEECH_GONE_S
                  and self.phase in (Phase.LISTENING, Phase.REPLYING)):
                self._keys_only = True
                await self._speech_gone()
                continue
            waiting = self.phase is Phase.REPLYING and not self._at_desk or self.phase is Phase.LISTENING and (
                self._finishing and not self._capture or self.keypad and not self.keypad.shown)
            if waiting and not self._filled and not self.play_until and not self.caller_speaking and t - self.speech_ended_at > FILLER_S:
                self._filled = True
                if "one_moment" in self.audio:
                    await self._mouth.fill("one_moment")
            if t - start > self.settings.max_call_s + OVERTIME_S and self.phase not in (Phase.LINE, Phase.CONNECTING, Phase.OPENING):
                await self._gate.push_frame(InterruptionFrame())
                self.speaking = False
                self._begin()
                self.say("time_up")
                continue
            never_connected = self.phase is Phase.CONNECTING and t - start > OPENING_S + 10
            if never_connected or (self.phase is Phase.OPENING and not self.speaking and t - self.marks["asked"] > OPENING_S):
                logger.error("call %s: the opening could not be played, ending the call", self.id)
                await self.hang_up()
            elif self.phase is Phase.REPLYING and not self._at_desk:
                quiet = t > self.play_until + STALL_S if self.play_until else t > self.marks["turn"] + REPLY_S
                if quiet and not (self.llm_done and self.speaking):
                    self.errors.append("reply timed out")
                    self._llm_failed("timed out")
                    await self._gate.push_frame(InterruptionFrame())
                    self.speaking = False
                    self.say("llm_failed")
            elif self.keypad and not self.keypad.shown and t - self.keypad.asked_at > KEYPAD_SHOWN_S:
                self._keypad_failed("the page did not show it")
            elif self._typed and t - self._typed_at > KEY_GAP_S:
                self._keys_done()
            elif self.keypad and self.phase is Phase.LISTENING and t - self.keypad.asked_at > KEYPAD_S:
                self._keypad_failed("nothing was entered")
            elif self.phase is Phase.LISTENING and not self.caller_speaking:
                if t - start > self.settings.max_call_s:
                    self._begin()
                    self.say("time_up")
                elif not warned and t - start > self.settings.max_call_s - self.settings.warn_before_s:
                    warned = True
                    self._begin()
                    self.say("time_warning")

    # --- speaking
    def say(self, name, digit_groups=(), then=None):
        """Queue a fixed line. It plays after anything already being spoken."""
        self.phase, self._line, self._line_begun, self._then = Phase.LINE, name, False, then
        self.marks["asked"] = now()
        self._spawn(self._gate.push_frame(PlayLine(line=name, groups=digit_groups)))

    def line_audio(self, name, digit_groups) -> bytes:
        if name == "opening" and self._busy:
            return self.audio["busy"]
        if name != "number_check":
            return self._made[name][1] if name in self._made else self.audio[name]
        pause = b"\0\0" * int(OUT_RATE * GROUP_PAUSE_S)
        read = pause.join(b"".join(self.audio[f"digit_{d}"] for d in g) for g in digit_groups)
        return self.audio["number_check_before"] + pause + read + pause + self.audio["number_check_after"]

    def line_starting(self, name, digit_groups):
        if name == "opening":
            text = self.script.lines["busy"] if self._busy else self.script.opening
        else:
            text = self._made[name][0] if name in self._made else self.script.lines[name]
        if digit_groups:
            text = text.replace("{digits}", ", ".join(" ".join(SAY[int(d)] for d in g) for g in digit_groups))
        self.said.append(text)
        self._line_begun = True  # a stop before this belongs to the reply it interrupted
        if name not in NUMBER_LINES | PRIVATE or name == Say.GAVE_UP.value:  # the LLM never sees a number being checked
            self._context.add_message({"role": "assistant", "content": text})

    def playback_started(self):
        self.speaking = True
        if self.filling:  # timed apart, so that it cannot make a slow answer look fast
            self.mark("filler")
            return
        self.mark("playing")

    async def playback_stopped(self):
        self.speaking, self._listening_since = False, now()
        if self.filling:
            self.filling = False
            return
        if self.phase is Phase.OPENING:
            self._record("opening")
            self.phase = Phase.LISTENING
            if self._busy:
                self._ask_for_keys()
        elif self.phase is Phase.LINE and self._line_begun:
            self._record("reply" if self._llm_started else "fixed_line")
            then, self._then = self._then, None
            if self._line == "time_up" or self._hang_up_after:
                await self.hang_up()
            else:
                self.phase = Phase.LISTENING
                if then:
                    self._begin()
                    then()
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
                      ("playout", m.get("audio"), m.get("playing")), ("filler", self.speech_ended_at, m.get("filler")),
                      ("total", self.speech_ended_at, m.get("playing"))]
            ms = {n: round((b - a) * 1000, 1) for n, a, b in points if a is not None and b is not None}
            ms["speech_wait"] = round(m.get("tts_wait", 0.0) * 1000, 1)
        t = Turn(self.id, self.business.id, self.channel, self._turns, kind, caller=self.heard, agent=redact(" ".join(self.said), agent=True), ms=ms,
                 prompt=f"system.{self.settings.prompt_version}", simulated=self.settings.llm == "fake", errors=list(self.errors))
        if self._llm_started:
            t.model = self.settings.llm_model
            if u:
                t.input_tokens, t.cached_tokens = u.prompt_tokens, u.cache_read_input_tokens or 0
                t.output_tokens, t.reasoning_tokens = u.completion_tokens, u.reasoning_tokens or 0
                t.rupees = self._costs.rupees(t.input_tokens, t.cached_tokens, t.output_tokens)
            else:
                t.rupees = None  # the request was made but its token count never arrived
        if self._desk:
            t.tools, self._desk.calls = self._desk.calls, []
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
        if self._worker:
            await self._worker.cancel()

    async def run(self, transport):
        self._context = LLMContext()
        self._gate, self._mouth = Gate(self), Mouth(self)
        if self._busy:
            self._worker = PipelineWorker(Pipeline([transport.input(), Deaf(), self._gate, self._mouth, transport.output()]),
                                          idle_timeout_secs=None, enable_rtvi=False,
                                          params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=OUT_RATE))
        else:
            await self._talking_pipeline(transport)
        await self._serve(transport)

    async def _talking_pipeline(self, transport):
        s = self.settings
        # Loading these takes tens of milliseconds, which other calls would hear.
        smart_turn, vad = await asyncio.to_thread(lambda: (LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=PAUSE_S)), SileroVADAnalyzer()))
        turns = UserTurnStrategies(start=[VADUserTurnStartStrategy(enable_interruptions=False)],
                                   stop=[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=smart_turn)])
        pair = LLMContextAggregatorPair(self._context, user_params=LLMUserAggregatorParams(
            vad_analyzer=vad, user_turn_strategies=turns, user_mute_strategies=[Muted(self)]))
        self._worker = PipelineWorker(
            Pipeline([
                transport.input(), FillGaps(), self._stt, pair.user(), self._gate,
                make_llm(s, self.script.system), ReplyText(self),
                LLMTextProcessor(text_aggregator=Clauses(), text_transforms=[("*", self._speakable)]),
                PoolTTS(self._pool, self._on_wait), self._mouth, transport.output(), pair.assistant()]),
            params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=OUT_RATE, enable_metrics=True, enable_usage_metrics=True),
            enable_rtvi=False,  # it would let the browser put text into the conversation
            idle_timeout_secs=None)  # the time limit here ends quiet calls; Pipecat's would end every call on the runner

    async def _serve(self, transport):
        s = self.settings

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
            if self.phase is not Phase.ENDING:  # hung up before it began
                await runner.add_workers(self._worker)
                await runner.run()
        finally:
            last, self.phase = self._ended_early or self.phase, Phase.ENDING
            watch.cancel()
            await asyncio.gather(watch, *self._tasks, return_exceptions=True)
            if self._stream:
                await self._stream.close()
            if self._asked_llm:
                self._llm.abandoned()
            if last in (Phase.CONNECTING, Phase.OPENING):
                self.errors.append("the opening was not heard to the end")
                self._record("opening")
            elif last in (Phase.REPLYING, Phase.LINE):
                self.errors.append("the caller left during the reply")
                self._record("reply" if self._llm_started else "fixed_line")
            self._begin()
            self.marks.clear()
            if self._stream and self._stream.dropped:
                self.errors.append(f"{self._stream.dropped} bytes of caller audio dropped")
            self._recorder.add(Turn(self.id, self.business.id, self.channel, self._turns, "call_end", ms={"length": round((now() - began) * 1000)},
                                    simulated=s.llm == "fake", errors=list(self.errors)))
