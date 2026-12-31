"""One call: the pipeline, the opening, fixed lines, limits, records and a clean end."""

import asyncio
import logging
import os
import secrets
import time
from collections import Counter
from dataclasses import dataclass
from enum import Enum, auto

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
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
from voice_agent.desk import NAMES_ORDER, OLD_TICKET, WRITES, Act, Desk, Do, refuses
from voice_agent.emergency import without_helplines
from voice_agent.guards import Shorten, asks_recording, offers_secret
from voice_agent.limits import LlmGate
from voice_agent.llm import make_llm
from voice_agent.numbers import (
    PHONE,
    SAY,
    STOP,
    TAKES_BACK,
    Capture,
    Format,
    Kind,
    Say,
    Step,
    answer,
    counted,
    find,
    groups,
    guessed,
    hours_apart,
    may_hold_number,
    wanted,
    without_numbers,
)
from voice_agent.overlap import AGAIN, HOLD, Over, corrects, meaning, sounds_finished
from voice_agent.player import Player
from voice_agent.record import Costs, Recorder, Turn
from voice_agent.redact import REMOVED, SECRET, redact
from voice_agent.speech.pool import OUT_RATE, SpeechLost, SpeechPool
from voice_agent.speech.services import HEARD, Clauses, PoolSTT, PoolTTS
from voice_agent.speech.sound import PAUSE, close_gaps, digits_heard, hear, level, sentences

logger = logging.getLogger(__name__)
now = time.monotonic

# The caller must hear something within 2 s of going quiet (SPEC 8). Ending the turn takes about 0.4 s of that.
REPLY_S = 1.4  # from the end of the turn to the first audio of the reply
STALL_S = 1.2  # silence in the middle of a reply before it is given up
FILLER_S = 1.6  # after the caller stops, if nothing has been said yet: a caller hears it about 0.25 s later, inside the 2 s limit
PAUSE_S = 1.3  # Smart Turn thinks they have not finished: how much more silence before answering anyway (Pipecat's 3 s breaks the 2 s limit)
YES_S = 0.35  # the same, for a plain yes to a number that was read back
FINISHED_S = 0.6  # the same, when the words make a whole sentence. If the caller goes on all the same, the reply is taken back (decision 63)
DIGIT_PAUSE_S = 1.2  # quiet that ends a number: longer than the pauses between digits said one by one, short enough to answer within 2 s
MISSING_PAUSE_S = 1.55  # the same, when digits are plainly still missing
DIGITS_S = 20.0  # the longest wait for a number to be finished, if the line never goes quiet
OVERTIME_S = 15.0  # past the time limit, a call that never pauses is cut off
GROUP_PAUSE_S = 0.25  # between groups of digits, so a caller can follow them
READ_OUT_S = 1.5  # to voice and check a number in groups. After that it is read from the recorded digits
# Lines the LLM never sees.
PRIVATE = {"order_status", "order_status_no_day", "ticket_done", "callback_phone", "callback_choice", "callback_confirm", "callback_done", "repeat",
           "keypad_open_phone", "keypad_wrong_phone", "number_check_order", "number_check_phone"}
REFERENCE = "<reference>"
SILENCE_S, HOLD_S = 8.0, 30.0  # quiet before checking in, and after the caller asked to wait
SECOND_S = 4.0  # a second sound this soon after the first means it, even if no word was made out
ASKED_S = 0.4  # with this little left of a question, a short word is its answer
SILENCES = ("silence_first", "silence_second", "silence_goodbye")
WHOLE_LINES = {"time_up", "goodbye", "silence_goodbye", "speech_failed", "danger", "danger_again", "danger_person",
               "danger_person_again", "danger_person_stay", "danger_self_bye", "danger_self",
               "danger_self_again", "danger_self_now", "danger_self_heard", "danger_stuck",
               "danger_stuck_again", "danger_inside", "danger_gas", "danger_gas_again",
               "danger_not_picking", "danger_self_someone"}  # never interrupted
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


class TurnEnd(LocalSmartTurnAnalyzerV3):
    """Smart Turn, with a wait that can change during a pause."""

    def wait(self, seconds):
        self._stop_ms = seconds * 1000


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
    """The caller is not heard until the opening has played, or while the agent says something that must be heard whole."""

    def __init__(self, call):
        super().__init__()
        self._call = call

    async def process_frame(self, frame: Frame) -> bool:
        call = self._call
        if call.interruptible:
            return False
        return call.phase not in (Phase.LISTENING, Phase.REPLYING) or call.speaking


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
            call.heard_sound()
        await self.push_frame(frame, direction)


class Mouth(FrameProcessor):
    """After speech synthesis: everything the caller hears passes the player here, in order and in real time."""

    def __init__(self, call):
        super().__init__()
        self._call, self.player = call, Player(self._send, OUT_RATE)

    async def _send(self, pcm):
        await self.push_frame(TTSAudioRawFrame(pcm, OUT_RATE, 1, context_id="call"))

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        call, player = self._call, self.player
        if isinstance(frame, PlayLine):
            self._play(frame.line, frame.groups)
        elif isinstance(frame, TTSAudioRawFrame):
            if call.phase is Phase.REPLYING:  # otherwise the rest of a reply that has been cut
                if not call.replying:
                    call.replying = True
                    player.mark(call.playback_started)
                call.audio_out(len(frame.audio) / 2 / frame.sample_rate)
                player.add(frame.audio)
        elif isinstance(frame, TTSTextFrame):
            if call.replying:
                call.said.append(frame.text)
                player.words(frame.text)
        elif isinstance(frame, LLMFullResponseEndFrame):
            call.llm_done = True
            call.llm_worked()
            player.mark(call.reply_heard)
        elif not isinstance(frame, (TTSStartedFrame, TTSStoppedFrame)):  # the player's work now
            if isinstance(frame, MetricsFrame):
                for d in frame.data:
                    if isinstance(d, LLMUsageMetricsData):
                        call.usage = d.value
            elif isinstance(frame, InterruptionFrame):
                player.cut()
            await self.push_frame(frame, direction)

    def _play(self, name, groups):
        call = self._call
        text, (words, pcm), rest = call.line_sound(name, groups)
        call.line_starting(name, text)
        self.player.mark(call.playback_started)
        self._add(words, pcm)
        if rest:
            call._spawn(self._add_rest(rest, self.player.utterance))
        else:
            self.player.mark(call.line_heard)

    def _add(self, words, pcm):
        self._call.audio_out(len(pcm) / 2 / OUT_RATE)
        self.player.add(pcm)
        self.player.words(words)

    async def _add_rest(self, rest, utterance):
        """The rest of a line is made while its beginning is heard."""
        try:
            async for words, pcm in rest:
                if self.player.utterance != utterance:
                    return
                self._add(words, pcm)
            self.player.mark(self._call.line_heard)
        except SpeechLost as e:
            if self.player.utterance == utterance:
                self._call.line_broke(e)
        finally:
            await rest.aclose()

    def fill(self, name):
        """Says something short at once, ahead of a reply that is still being made."""
        call = self._call
        pcm = call.audio[call.other_words(name)]
        call.play_until = now() + len(pcm) / 2 / OUT_RATE
        self.player.mark(lambda: call.mark("filler"))
        self.player.add(pcm)
        self.player.words("")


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
        self.phase, self.caller_speaking = Phase.CONNECTING, False
        self.replying = False  # sound of an LLM reply has reached the player
        self._over, self._over_ended, self._second, self._early_yes, self._half_asked = False, 0.0, False, False, False
        self._carry, self._raw, self._reopened, self._stopping = "", "", 0, None
        self._silences, self._patience, self._checked_in, self._last_said = 0, SILENCE_S, False, ""
        self.speech_ended_at = self._turn_ended = now()
        self._stream = None if busy else pool.listen(call_id)
        self._pool = pool
        self._turns, self._empties, self._line = 0, 0, ""
        self._tasks: list[asyncio.Task] = []
        self._worker, self._ended_early = None, None
        self._just_said_yes: tuple[Kind, int, str] | None = None  # the kind of number, the turn and the number of the last yes
        self._confirmed: set[str] = set()  # numbers the caller has confirmed in this call
        self._show, self._capture, self.keypad = (lambda _: True) if keys else show, None, None
        self._finishing = False  # waiting for the rest of a number
        self._listening_since = 0.0  # when the agent last fell silent
        self._desk, self._at_desk, self._made, self._hang_up_after = desk, False, {}, False  # _made: (text, first words, sound, rest)
        if desk:
            desk._waiting = self._looking_up
        self._then = None  # what to do once the current line has been heard
        self._mouth = self._turn_end = None
        self._stt = None if busy else PoolSTT(self._stream, self._on_text)
        self._natural = getattr(pool, "checks_itself", False)
        # Reading a number group by group is not the default: the Acceptor asked for human listeners first (decision 88).
        self._reads_groups = self._natural and os.environ.get("VOICE_NATURAL_NUMBERS") == "1"
        self._said_before: Counter = Counter()
        self.read_paths: Counter = Counter()  # how each group of a number was read: voiced in one breath, or from recorded digits
        self._begin()

    # --- what the current reply is made of
    def _begin(self):
        self.marks: dict[str, float] = {}
        self.said: list[str] = []
        self.errors: list[str] = []
        self.usage, self.llm_done, self.play_until, self.heard, self._llm_started = None, False, 0.0, "", False
        self.replying = False
        if self._mouth:
            self._mouth.player.begin()
        self._asked_twice = False
        self._number_turn = False  # a number was given or checked in this turn, so its record holds only confirmed ones
        self._filled, self._stopped = False, False  # _stopped: the rest of this LLM reply must not be spoken

    def mark(self, name):
        self.marks.setdefault(name, now())

    def audio_out(self, seconds):
        self.mark("audio")
        self.play_until = max(self.play_until, now()) + seconds

    def _on_wait(self, seconds):
        self.marks["tts_wait"] = self.marks.get("tts_wait", 0.0) + seconds

    async def _finish_number(self):
        """Wait for the rest of a number that is being said slowly, then read the stream a last time (decision 34)."""
        limit, turn, pause, words_at = now() + DIGITS_S, self._stt.turn, DIGIT_PAUSE_S, 0.0
        if self._plain_yes(turn.text):
            await self._stt.read(final=True)
            if self._plain_yes(turn.text) and not self._stt.hears_speech:
                return
        while True:
            # The gate is held up by this wait and sees no new speech, so ask the ear, which does.
            while self.phase is Phase.LISTENING and now() < limit and (
                    self._stt.hears_speech or now() - max(self.speech_ended_at, self._stt.ended_at, words_at) < pause):
                await asyncio.sleep(0.02)
            if pause == DIGIT_PAUSE_S and not self._capture and self._too_short(turn.text):
                pause = MISSING_PAUSE_S  # noticing that they went on takes 0.2 s, which a pause of 0.95 s would otherwise not leave
                continue
            before = turn.text
            await self._stt.read(final=True)
            grew = turn.text is not None and turn.text != before
            if now() >= limit or self.phase is not Phase.LISTENING:
                return
            if not self._capture:  # the number is still being given for the first time: wait again as long as digits keep coming
                if self._whole_number(turn.text) or not (self._stt.hears_speech or grew and find(turn.text)):
                    return
                words_at, pause = now(), DIGIT_PAUSE_S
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

    def _plain_yes(self, text) -> bool:
        """A whole yes to "is that right?": there is no number to wait for. A "no" is often followed by the right one, and "yes that's" by "right"."""
        return bool(text) and self._capture is not None and self._capture.step is Step.CONFIRM and answer(text) is True \
            and text.lower().split()[-1].strip(".,") not in ("that's", "thats", "that", "is", "it's", "its", "it", "this", "the", "my")

    def _too_short(self, text) -> bool:
        """They are giving a number, and what came so far has fewer digits than it must have."""
        phone = self._capture.kind is Kind.PHONE if self._capture else PHONE.search(text or "")
        need = 10 if phone else self.business.order_digits[0]
        return (not self._capture or self._capture.step is Step.RETRY) and 0 < max((len(h.digits) for h in find(text or "")), default=0) < need

    def _whole_number(self, text) -> bool:
        """The text already holds a number of exactly the expected length, so there is nothing more to wait for."""
        low, high = self.business.order_digits
        if not self._capture and PHONE.search(text or ""):
            return any(Format().clean(Kind.PHONE, h.digits) for h in find(text))
        if not self._capture:  # it is not known yet which kind it will be
            return bool(text) and low == high and any(len(h.digits) == low for h in find(text) if low != 10)
        if self._capture.guessed and high > 10:  # ten digits may be the start of a longer order number
            return False
        kind = self._capture.kind
        return bool(text) and (kind is Kind.PHONE or low == high) and any(Format(low, high).clean(kind, h.digits) for h in find(text))

    async def take_turn(self, context: LLMContext) -> bool:
        """The caller's turn is over. True sends it to the LLM."""
        if self._stopping:  # a reply that was cut must be gone before the next one is asked for
            await self._stopping
            self._stopping = None
        turn = self._stt.turn
        early = self.speech_ended_at < self._listening_since + 0.2
        if self.phase is Phase.LISTENING and early and not self._carry and not turn.text and turn.text is not None:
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
        if self._carry and self.phase is Phase.LISTENING and text is not None:
            text, self._carry = f"{self._carry} {text}".strip(), ""
        elif self.phase is not Phase.LISTENING or not turn.heard_from:
            return False  # not our turn to listen, or left over from pauses inside a turn that has already been answered
        self.mark("turn")
        half_asked, self._half_asked = self._half_asked, False
        self._turn_ended = self.speech_ended_at  # speech over the reply moves the other one
        self._turns += 1
        self._raw = " ".join((text or "").split())
        if text and not self._capture and not SECRET.search(text):
            text = hours_apart(text)
        in_danger = self._desk is not None and self._desk.in_danger
        if text and in_danger:
            text = without_helplines(text)
        # Bare digits are an answer only if we had just asked for a number.
        asked = self._capture is not None or self._desk is not None and self._desk.wants is not None
        self.heard = redact(" ".join((text or "").split()), asked=asked)
        self._number_turn = self._capture is not None
        checked, self._checked_in = self._checked_in, False
        if self.heard:
            self._silences, self._patience = 0, SILENCE_S
        if self._desk and self.heard and (in_danger or self._desk.hears_danger(self.heard)):  # before anything else: no codes, no numbers, no repeats
            self._capture = None
            self.heard = counted(self.heard)  # digits have no place here: not on a ticket, not with the LLM
            self._close_keypad()
            return await self._ask_desk(damaged=gap or half_asked)
        if checked and answer(self.heard) is True:  # "yes" to "I'm still here" answers no question, so ask it again
            if self._capture and self._capture.step is Step.CONFIRM:
                self._capture_says(Say.CHECK)
                return False
            if self._desk and (act := self._desk.again()):
                return self._do(act, self.heard, private=True)
        if HOLD.match(self.heard) and "hold_on" in self.script.lines and not (self._desk and self._desk.guide):
            self.say("hold_on")
            self._patience = HOLD_S
            return False
        if AGAIN.match(self.heard) and self._last_said and not self._capture and not (self._desk and self._desk.guide):
            self.phase = Phase.REPLYING
            self._spawn(self._say_made("repeat", self._last_said))
            return False
        if self._capture and self._desk and self._desk.saves_without_number and refuses(self.heard):  # "please cancel", while a number is asked for
            self._capture = None
            self._close_keypad()
            return await self._ask_desk()
        if self._capture:
            self._empties = 0
            complete = self._capture.step is Step.RETRY and self._whole_number(text)
            damaged = text is None or gap and not complete
            self._replies.append(f"{counted(self.heard)}{' (damaged)' if damaged else ''}")
            self._capture_says(self._capture.turn(self.heard, damaged=damaged))
            return False
        if text is None:
            self.errors.append("caller audio lost")
            self.say("say_again")
            return False
        yes, self._just_said_yes = self._just_said_yes, None
        if yes and self._turns - yes[1] <= 1 and TAKES_BACK.match(self.heard) and not (self._desk and self._desk.need in WRITES):
            self._confirmed.discard(yes[2])
            self._start_capture([(yes[0], None)])  # "yes... no wait, that's wrong": the yes was answered before the no
            return False
        found = wanted(self.heard, damaged=gap) if self.script.captures_numbers else []
        if not self.heard and not found:
            self._empties += 1
            if self._empties % 2:  # not twice in a row: it may only be noise
                self.say("say_again")
            return False
        self._empties = 0
        old_ticket = OLD_TICKET.search(self.heard) and not NAMES_ORDER.search(self.heard)
        if found and self._desk and not self._desk.wants and old_ticket:  # a ticket's number is no order number
            self._confirmed |= {h.digits for h in find(self.heard) if len(h.digits) == 4}
            found = []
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
        if self.script.captures_numbers:
            self.heard = counted(self.heard, self._known_numbers, every=False)  # digits that led nowhere are for nobody, the LLM included
        if self._desk:
            return await self._ask_desk(damaged=gap or half_asked)
        self._answer(self.heard)
        return True

    # --- the desk: what code decides instead of the LLM
    async def _looking_up(self):
        if self.phase in (Phase.LISTENING, Phase.REPLYING) and not self._filled:
            self._filled = True
            self._mouth.fill("lookup_wait")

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
        if self._desk.guide and HOLD.match(heard):
            self._patience = HOLD_S
        return self._do(act, heard, private=got is not None)

    def _do(self, act: Act, heard, private=False) -> bool:
        """private: the caller's words hold a number, which the LLM must not see."""
        if act.do is Do.LLM and not self._llm.allow(self.id):
            self.errors.append("the LLM is unavailable")
            act = self._desk.llm_down(heard)
        elif act.do is Do.LLM:
            self._asked_llm = True
            if act.passages:
                self._context.add_message({"role": "user", "content": f"{REFERENCE}\n" + "\n".join(act.passages) + "\n</reference>"})
            self._answer(heard)
            return True
        if not private and act.name not in PRIVATE:
            self._context.add_message({"role": "user", "content": heard})
        self._hang_up_after = act.hang_up
        if act.do is Do.TEXT:
            text, sound = act.text, self.audio[act.name]
            if act.before:
                text, sound = f"{self.script.lines[act.before]} {text}", self.audio[act.before] + PAUSE + sound
            if act.after:
                text, sound = f"{text} {self.script.lines[act.after]}", sound + PAUSE + self.audio[act.after]
            self._made[act.name] = text, text, sound, None
            self.say(act.name)
        elif act.fields:
            self.phase = Phase.REPLYING
            self._spawn(self._say_filled(act.name, act.fields, act.after, act.text))
        else:
            self.say(act.name)
        return False

    async def _say_filled(self, name, fields, after="", more=""):
        await self._say_made(name, " ".join(filter(None, (fill(self.script.lines[name], **fields), self.script.lines.get(after), more))))

    async def _say_made(self, name, text):
        first, *more = sentences(text)
        try:
            pcm = await self._voice(first)
        except SpeechLost as e:
            self.errors.append(f"speech lost: {e}")
            if self.phase is Phase.REPLYING:
                self.say("llm_failed")
            return
        if self.phase is Phase.REPLYING:
            self._made[name] = text, first, pcm, self._rest_of(more) if more else None
            self.say(name)

    async def _voice(self, text) -> bytes:
        pcm = b"".join([p async for p in self._pool.speak(self._spelled(text))])
        return level(close_gaps(pcm))

    def _spelled(self, text):
        return self.business.said(text) if self._natural else text

    async def _rest_of(self, more):
        for text in more:
            yield text, PAUSE + await self._voice(text)

    def line_broke(self, why):
        self.errors.append(f"speech lost: {why}")
        self.say("llm_failed")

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

    def llm_worked(self):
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
        self._kind_asked = bool(self._desk and self._desk.wants and len(found) == 1)
        self._next_number()

    def _next_number(self):
        kind, heard = self._found[len(self._got)]
        self._capture, self._capture_began = Capture(kind, Format(*self.business.order_digits), keypad=self._show is not None,
                                                         guessed=not self._kind_asked and guessed(kind, self._asked_with)), now()
        self._replies = []  # what the caller said to each question about this number, without its digits
        self._capture_says(self._capture.start(heard))

    def _capture_says(self, say: Say | None):
        c, self._number_turn = self._capture, True
        if c.step is Step.DONE:
            self._number_done()
        elif c.step is Step.GAVE_UP:
            self._number_done(gave_up=True)
        elif say is Say.KEYPAD and not self.keypad:
            self.keypad = Keypad(secrets.token_hex(8), now())
            if not self._show({"type": "keypad", "open": True, "id": self.keypad.id, "kind": "number" if c.guessed else c.kind.value}):
                self._keypad_failed("the page cannot be reached")
            elif self._phone_keys:
                self.keypad_shown(self.keypad.id)
            # Otherwise the line waits until the page says that the keypad is on screen.
        elif say:
            name = "keypad_open_phone" if say is Say.KEYPAD and self._phone_keys else say.value
            if say is Say.CHECK and c.guessed and f"{name}_{c.kind.value}" in self.script.lines:
                name = f"{name}_{c.kind.value}"
            self.say(name, tuple(groups(c.kind, c.number)) if say is Say.CHECK else ())

    def _number_done(self, gave_up=False):
        c, self._capture = self._capture, None
        self._found[len(self._got)] = c.kind, self._found[len(self._got)][1]  # a guess may have changed
        self._close_keypad()
        self._recorder.add(Turn(self.id, self.business.id, self.channel, self._turns, "capture", simulated=self.settings.llm == "fake", capture={
            "type": c.kind.value, "result": "gave_up" if gave_up else "confirmed", "by": c.by, "misses": c.misses, "exchanges": c.exchanges,
            "seconds": round(now() - self._capture_began, 1), "heard": self._replies}))
        self._got.append(None if gave_up else c.number)
        self._confirmed |= {c.number} - {""}
        self._just_said_yes = (c.kind, self._turns, c.number) if c.by == "voice" and not gave_up else None
        if gave_up and self._desk and self._desk.saves_without_number and not STOP.search(self.heard):
            self._after_number()  # they agreed to a ticket, which is saved without a number to call
        elif gave_up:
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
            if self._capture.step is Step.CONFIRM:  # its kind is a guess, so it is read back
                self._close_keypad()
                self._capture_says(Say.CHECK)
            else:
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
            if "called a tool" in self.errors[-1] and not self.said and not self._asked_twice and self._llm.allow(self.id):
                self._asked_twice = True  # its tokens are never reported, so what this turn cost is not known
                # this model now and then asks for a tool it does not have. The same request mostly works the second time
                self._spawn(self._gate.push_frame(LLMContextFrame(context=self._context)))
                return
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
        self._capture = None
        self.say("speech_failed", then=self._ask_for_keys)

    def _quiet_too_long(self, t) -> bool:
        if (self.phase is not Phase.LISTENING or "silence_first" not in self.script.lines or self.keypad or self._finishing or self._at_desk
                or self._stt.hears_speech):
            return False
        since = max(self._listening_since, 0 if self._silences else self._stt.ended_at)  # after a check-in, sound without words changes nothing
        return t - since > self._patience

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
                    self._mouth.fill("one_moment")
            if t - start > self.settings.max_call_s + OVERTIME_S and self.phase not in (Phase.LINE, Phase.CONNECTING, Phase.OPENING):
                await self._gate.push_frame(InterruptionFrame())
                self._begin()
                self.say("time_up")
                continue
            never_connected = self.phase is Phase.CONNECTING and t - start > OPENING_S + 10
            if never_connected or (self.phase is Phase.OPENING and not self.speaking and t - self.marks["asked"] > OPENING_S):
                logger.error("call %s: the opening could not be played, ending the call", self.id)
                await self.hang_up()
            elif self.phase is Phase.REPLYING and not self._at_desk:
                quiet = not self.speaking and t > self.play_until + STALL_S if self.play_until else t > self.marks["turn"] + REPLY_S
                if quiet:
                    self.errors.append("reply timed out")
                    self._llm_failed("timed out")
                    self._to_history(" ".join(self.said))
                    await self._gate.push_frame(InterruptionFrame())
                    self.say("llm_failed")
            elif self.keypad and not self.keypad.shown and t - self.keypad.asked_at > KEYPAD_SHOWN_S:
                self._keypad_failed("the page did not show it")
            elif self._typed and t - self._typed_at > KEY_GAP_S:
                self._keys_done()
            elif self.keypad and self.phase is Phase.LISTENING and t - self.keypad.asked_at > KEYPAD_S:
                self._keypad_failed("nothing was entered")
            elif self._quiet_too_long(t) and t - start < self.settings.max_call_s - self.settings.warn_before_s:
                name, self._silences, self._patience, self._checked_in = SILENCES[self._silences], self._silences + 1, SILENCE_S, True
                if self._silences == len(SILENCES):
                    self._capture, self._hang_up_after = None, True
                self._begin()
                self.say(name)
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
        self.phase, self._line, self._then = Phase.LINE, name, then
        self.marks["asked"] = now()
        self._spawn(self._gate.push_frame(PlayLine(line=self.other_words(name), groups=digit_groups)))

    def other_words(self, name):
        """A line heard before in this call is said in its other words (name__2, name__3), if it has any."""
        if name in self._made:
            return name
        n, self._said_before[name] = self._said_before[name], self._said_before[name] + 1
        ways = [name, *(w for k in "23" if (w := f"{name}__{k}") in self.audio)]
        return ways[n % len(ways)]

    def line_sound(self, name, digit_groups):
        """The whole text, the first words with their sound, and the rest of the line as pieces still to be made, or None."""
        if name == "opening" and self._busy:
            text = self.script.lines["busy"]
            return text, (text, self.audio["busy"]), None
        if name in self._made:
            text, first, pcm, rest = self._made.pop(name)
            return text, (first, pcm), rest
        if not name.startswith("number_check"):
            text = self.script.opening if name == "opening" else self.script.lines[name]
            return text, (text, self.audio[name]), None
        read_out = ", ".join(" ".join(SAY[int(d)] for d in g) for g in digit_groups)
        text = self.script.lines[name].replace("{digits}", read_out)
        pause, begin, end = b"\0\0" * int(OUT_RATE * GROUP_PAUSE_S), self.audio[f"{name}_before"], self.audio[f"{name}_after"]
        if self._reads_groups:  # the digits belong to the piece that carries their sound, or the record claims words the caller never heard
            start = text.index(read_out)
            return text, (text[:start], begin), self._number_read(digit_groups, pause, text[start:].strip(" ,"), end)
        read = pause.join(self._digits(g) for g in digit_groups)
        return text, (text, begin + pause + read + pause + end), None

    def _digits(self, group) -> bytes:
        return b"".join(self.audio[f"digit_{d}"] for d in group)

    async def _number_read(self, digit_groups, pause, after, end):
        """Each group in one breath, as a person reads it. A group that our own ear does not hear right is put together from single digits."""
        made = [asyncio.create_task(self._group(g, g is digit_groups[-1])) for g in digit_groups]
        try:
            await asyncio.wait(made, timeout=READ_OUT_S)
            read = [t.result() if t.done() and not t.exception() and t.result() else self._digits(g) for t, g in zip(made, digit_groups, strict=True)]
        finally:
            for t in made:
                t.cancel()
        self.read_paths.update("voiced" if t.done() and not t.exception() and t.result() else "recorded" for t in made)
        logger.info("read a number back: %s", dict(self.read_paths))  # after a bad call, which path spoke must be known
        yield after, pause.join([b"", *read, end])

    async def _group(self, group, last) -> bytes:
        try:
            pcm = await self._voice(" ".join(SAY[int(d)] for d in group) + ("." if last else ","))
        except SpeechLost:
            return b""
        return pcm if digits_heard(await hear(self._pool, pcm)) == group else b""

    def line_starting(self, name, text):
        if self.said and self._llm_started:  # the part of a reply that was spoken before code stopped it
            self._to_history(" ".join(self.said))
        self.said.append(text)
        if name not in NUMBER_LINES | PRIVATE or name == Say.GAVE_UP.value:  # the LLM never sees a number being checked
            self._context.add_message({"role": "assistant", "content": text})

    def playback_started(self):
        self.mark("playing")

    @property
    def speaking(self) -> bool:
        return self._mouth.player.busy

    def line_heard(self):
        """A fixed line has been heard to its end."""
        self._listening_since = now()
        if self.phase is Phase.OPENING:
            self._record("opening")
            self.phase = Phase.LISTENING
            if self._busy:
                self._ask_for_keys()
        elif self.phase is Phase.LINE:
            self._record("reply" if self._llm_started else "fixed_line")
            self._remember()
            then, self._then = self._then, None
            if self._line == "time_up" or self._hang_up_after:
                self._spawn(self.hang_up())
                return
            self.phase = Phase.LISTENING
            if self._early_yes and self._capture and self._capture.step is Step.CONFIRM:
                self._early_yes = False  # "yes" before the last digit was heard proves nothing, so ask plainly
                self._begin()
                self.say(Say.YES_NO.value)
            elif then:
                self._begin()
                then()

    def reply_heard(self):
        """An LLM reply has been heard to its end, or there was nothing to hear."""
        if self.phase is Phase.REPLYING and self.replying:
            self._listening_since = now()
            self._to_history(" ".join(self.said))
            self._record("reply")
            self._remember()
            self.phase = Phase.LISTENING

    def _remember(self):
        if self._line not in SILENCES and self.said:
            self._last_said = " ".join(self.said)

    def _to_history(self, text):
        """The LLM's history holds what the caller heard, and nothing else."""
        if text.strip():
            self._context.add_message({"role": "assistant", "content": redact(text, agent=True)})

    # --- the caller speaks while the agent does (decision 63)
    @property
    def interruptible(self) -> bool:
        return self.settings.interruptions and not self._busy and not self._keys_only and not self._hang_up_after and (
            self.phase is Phase.REPLYING or self.phase is Phase.LINE and self._line not in WHOLE_LINES)

    def heard_sound(self):
        """Voice detection fired. Silence first, and decide once there are words."""
        if self._turn_end:
            self._turn_end.wait(PAUSE_S)
        if not self.interruptible or self._at_desk:
            return
        if self.phase is Phase.REPLYING and not self.replying:
            if self._llm_started:  # they went on before hearing any of the reply. What code decided stands: it may have saved something
                self._reopen()
        elif self.speaking:
            self._over, self._second = True, now() - self._over_ended < SECOND_S
            self._mouth.player.pause()
            self.mark("paused")

    def _on_text(self):
        self.text_at = now()
        text = self._stt.turn.text
        if self._turn_end and self.settings.interruptions and not self._capture and not may_hold_number(text or "") and sounds_finished(text):
            self._turn_end.wait(FINISHED_S)
        elif self._turn_end and self._plain_yes(text):
            self._turn_end.wait(YES_S)
        if self._over and not self._stt.hears_speech:
            self._judge(self._stt.turn.text)

    def _judge(self, text):
        self._over, self._over_ended = False, now()
        player, said = self._mouth.player, " ".join(self.said)
        if text is None:
            text = ""  # lost: not a word can be relied on
        heard = player.heard()
        if self.phase is Phase.LINE and self._line.startswith(Say.CHECK.value):
            cut = corrects(text, said)
            self._early_yes = self._early_yes or not cut and answer(text) is True
        else:
            asked = "?" in heard and player.left_s < ASKED_S
            cut = meaning(text, said, asked, self._second) is not Over.GO_ON
            self._half_asked = cut and not asked and "?" in said  # a yes to half a question agrees to nothing
        if cut:
            self._cut_in()
        else:
            self._stt.next_turn()
            player.resume()

    def _cut_in(self):
        """The caller takes the turn. What they have said so far, from the first word, is the start of it."""
        heard = self._mouth.player.cut()
        line = self.phase is Phase.LINE
        self.said = [heard]
        self.errors.append("interrupted by the caller")
        if not line or self._line not in NUMBER_LINES | PRIVATE:
            self._to_history(heard)
        self._record("reply" if self._llm_started else "fixed_line")
        self._stop_making()
        self._then, self.phase, self._listening_since = None, Phase.LISTENING, 0.0

    def _reopen(self):
        """The turn was not over: take the question back, and join it with what comes next."""
        messages = self._context.get_messages()
        while messages and (messages[-1]["role"] == "user"):
            messages = messages[:-1]
        self._context.set_messages(messages)
        self._carry, self._reopened = self._raw, self._reopened + 1
        self._mouth.player.cut()
        self.errors.append("reply dropped: the caller went on")
        self._record("dropped")
        self._stop_making()
        self.phase, self._listening_since = Phase.LISTENING, 0.0

    def _stop_making(self):
        """Cancel the LLM request and the speech still being made."""
        if self._asked_llm:
            self._asked_llm = False
            self._llm.abandoned()
        self.replying = False
        self._stopping = asyncio.create_task(self._gate.push_frame(InterruptionFrame()))

    # --- records
    @property
    def _known_numbers(self):
        return self._confirmed | {"112"}  # the emergency number is no secret

    def _record(self, kind):
        m, u = self.marks, self.usage
        ms = {}
        if kind != "opening" and "turn" in m:
            points = [("end_of_turn", self._turn_ended, m["turn"]), ("speech_to_text", self._turn_ended, getattr(self, "text_at", None)),
                      ("llm", m["turn"], m.get("llm_first")), ("speech", m.get("llm_first", m["turn"]), m.get("audio")),
                      ("playout", m.get("audio"), m.get("playing")), ("filler", self._turn_ended, m.get("filler")),
                      ("total", self._turn_ended, m.get("playing"))]
            ms = {n: round((b - a) * 1000, 1) for n, a, b in points if a is not None and b is not None}
            ms["speech_wait"] = round(m.get("tts_wait", 0.0) * 1000, 1)
        caller, agent = self.heard, redact(" ".join(self.said), agent=True)
        if not self.settings.keep_rejected_numbers:
            caller = counted(caller, self._known_numbers, every=self._number_turn)
            agent = counted(agent, self._known_numbers) if self._number_turn else agent
        t = Turn(self.id, self.business.id, self.channel, self._turns, kind, caller=caller, agent=agent, ms=ms,
                 prompt=f"system.{self.settings.prompt_version}", simulated=self.settings.llm == "fake", errors=list(self.errors))
        if self._llm_started:
            t.model = "stand-in" if t.simulated else self.settings.llm_model  # the stand-in's echoes are no reply of the named model
            if u and not self._asked_twice:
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
        self._mouth.player.start()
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
        smart_turn, vad = await asyncio.to_thread(lambda: (TurnEnd(params=SmartTurnParams(stop_secs=PAUSE_S)), SileroVADAnalyzer()))
        self._turn_end = smart_turn
        turns = UserTurnStrategies(start=[VADUserTurnStartStrategy(enable_interruptions=False)],
                                   stop=[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=smart_turn)])
        pair = LLMContextAggregatorPair(self._context, user_params=LLMUserAggregatorParams(
            vad_analyzer=vad, user_turn_strategies=turns, user_mute_strategies=[Muted(self)]))
        self._worker = PipelineWorker(
            Pipeline([
                transport.input(), FillGaps(), self._stt, pair.user(), self._gate,
                make_llm(s, self.script.system), ReplyText(self),
                LLMTextProcessor(text_aggregator=Clauses(), text_transforms=[("*", self._speakable)]),
                PoolTTS(self._pool, self._on_wait, self._spelled), self._mouth, transport.output()]),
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
            await self._mouth.player.stop()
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
