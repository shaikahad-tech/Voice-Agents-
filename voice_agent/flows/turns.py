"""Turn-taking for the Flows pipeline: who may start a turn, when a turn ends, and capture mode for numbers.

Interface for the pipeline (REBUILD_PROMPT.md section 6)::

    from voice_agent.flows.turns import Capture, turn_settings

    capture = Capture()
    params = LLMUserAggregatorParams(vad_analyzer=vad, **turn_settings(capture))
    # turn_settings returns user_turn_strategies, user_mute_strategies and user_turn_stop_timeout (5 s backstop).
    # Pass turn_analyzer=... to use an already loaded Smart Turn (loading it takes tens of milliseconds).

    # After each agent message (the text it is about to say, or has said):
    capture.follow(agent_text)  # asks for a phone number or pincode -> capture on; anything else -> off
    # or set it yourself from the active node:
    capture.expect("phone")     # "phone" (10 digits, a leading 0 or 91 accepted), "pincode" (6), "order" (4 to 11)
    capture.stop()
    # Digits heard so far, across pauses and turns, for the tool call or the read-back:
    capture.draft               # e.g. "9845012345"; capture.number is it in stored form, or None while it cannot be right

Start (a turn that would interrupt the agent):
- While the agent speaks, a turn starts on two or more words (Pipecat's MinWordsUserTurnStartStrategy), never on VAD alone.
- Backchannels (BACKCHANNEL) while the agent speaks never start a turn and are dropped from the aggregation, so they never reach
  the LLM. Nothing said in the first GRACE_S of each agent utterance starts one either. "no", "wait" and "stop" alone do.
- While the agent is quiet, speech (VAD) or any transcript starts a turn, a lone "yes" included: that is an answer.
- The caller is muted while a tool runs (Pipecat's FunctionCallUserMuteStrategy).

Stop:
- Smart Turn v3 (Pipecat's TurnAnalyzerUserTurnStopStrategy), unchanged while capture is off.
- Capture on: Smart Turn's verdict is ignored while digits are missing. The turn ends at once when the expected count is reached or
  the caller says "that's it"; otherwise after MIN_SILENCE_S of quiet if the digits could already be a whole number (or none were
  said this turn and Smart Turn thinks the caller finished), and after MAX_SILENCE_S of quiet in any case.
  Digits are kept as a draft across pauses and turns until the pipeline calls expect() for a fresh number or stop().

What this does not prove: real audio. Whether 1.0 / 2.4 s holds the tail of a number said by real callers, through real STT, must be
measured by the number gate on Kaggle.
"""

import asyncio
import re
import time

from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.turns.user_mute import FunctionCallUserMuteStrategy
from pipecat.turns.user_start import MinWordsUserTurnStartStrategy, VADUserTurnStartStrategy
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from voice_agent.numbers import Format, Kind, find

MIN_WORDS = 2  # raise to 3 if false barge-ins persist (REBUILD_PROMPT.md 6.3)
GRACE_S = 1.0  # no barge-in this soon after the agent starts an utterance
MIN_SILENCE_S = 1.0  # capture mode: quiet before a number that could be whole is taken as finished
MAX_SILENCE_S = 2.4  # capture mode: quiet after which the turn ends whatever was heard
STOP_TIMEOUT_S = 5.0  # Pipecat's backstop for a turn no strategy ends

BACKCHANNEL = {*"haan han haa ji achha acha accha hmm hm mhm mm ok okay right yes yeah uh-huh uh huh".split()}
URGENT = {*"no nahi nahin wait stop".split()}  # one of these alone is enough to stop the agent
THATS_IT = re.compile(r"\b(?:that'?s it|that is it|that'?s all|that is all|that'?s the number|bas|done)\b", re.I)
_WORDS = re.compile(r"[a-z]+(?:[-'][a-z]+)*", re.I)

EXPECTED = {"phone": 10, "pincode": 6, "order": None}
_FORMAT = Format()


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORDS.findall(text.replace("’", "'"))]


def is_backchannel(text: str) -> bool:
    """Only listening noises: "haan ji", "okay okay", "uh-huh". Empty text is not one."""
    words = _words(text)
    return bool(words) and not re.search(r"\d", text) and all(w in BACKCHANNEL for w in words)


def digits_in(text: str) -> str:
    """Every digit said, in order, joined: "nine eight, uh, four five" -> "9845". Uses numbers.find, the parser of decision 33."""
    return "".join(h.digits for h in find(text))


# --- capture mode -----------------------------------------------------------------------------------------------------------------

_SENTENCE = re.compile(r"[^.?!]+[.?!]*")
_REQUEST = re.compile(
    r"\b(?:what(?:'s| is)|which|tell me|share|give me|say|can i (?:have|get|take)|may i (?:have|get|take)|could (?:you|i)|"
    r"would you|please)\b", re.I)
_READ_BACK = re.compile(
    r"\b(?:is that (?:right|correct)|did i get|ending (?:in|with)|(?<!may )(?<!can )(?<!could )i have|i've got|let me read|you said)\b", re.I)
_ASKS = {
    "pincode": re.compile(r"\b(?:pin ?code|postal code|zip(?: code)?)\b", re.I),
    "order": re.compile(r"\b(?:order|booking|ticket|complaint|reference|invoice|docket|registration)(?: id| no| number| num)\b", re.I),
    "phone": re.compile(
        r"\b(?:phone|mobile|whats ?app|contact|call ?back)(?: number| no)?\b|\bbest number\b"
        r"|\bnumber\b.*\b(?:reach|call|contact|text|message)\b|\b(?:reach|call|contact) you\b.*\bnumber\b", re.I),
}


def asks_for(agent_text: str) -> str | None:
    """The kind of number the agent's message asks for ("phone", "pincode", "order"), or None. Only a question or a request counts,
    and a read-back ("I have 98450 12345, is that right?") is not one."""
    for sentence in reversed(_SENTENCE.findall(agent_text)):
        if _READ_BACK.search(sentence) or not (sentence.rstrip().endswith("?") or _REQUEST.search(sentence)):
            continue
        for kind, pattern in _ASKS.items():
            if pattern.search(sentence):
                return kind
    return None


class Capture:
    """Whether the caller is giving a number now, and the digits heard so far. Shared by the pipeline and the stop strategy."""

    def __init__(self):
        self.kind: str | None = None
        self.draft = ""

    @property
    def active(self) -> bool:
        return self.kind is not None

    def expect(self, kind: str, keep_draft: bool | None = None):
        """Capture on for kind. The draft is kept when the same kind is asked again before it was whole (a retry or "and the
        rest?"); a fresh request after a whole number starts empty. keep_draft decides it explicitly."""
        if kind not in EXPECTED:
            raise ValueError(f"unknown kind {kind!r}, expected one of {sorted(EXPECTED)}")
        keep = keep_draft if keep_draft is not None else kind == self.kind and not self.complete(self.draft)
        self.kind = kind
        if not keep:
            self.draft = ""

    def stop(self):
        """Capture off. The draft stays readable until the next fresh expect()."""
        self.kind = None

    def follow(self, agent_text: str) -> str | None:
        """Set capture from what the agent just said. Returns the kind now expected, or None."""
        kind = asks_for(agent_text)
        if kind:
            self.expect(kind)
        else:
            self.stop()
        return kind

    def target(self, digits: str) -> int | None:
        """How many digits make the number whole. A leading 0 or 91 on a mobile adds to it."""
        n = EXPECTED.get(self.kind or "")
        if self.kind == "phone":
            return 11 if digits.startswith("0") else 12 if digits.startswith("91") else 10
        return n

    def complete(self, digits: str) -> bool:
        n = self.target(digits)
        return n is not None and len(digits) >= n

    def plausible(self, digits: str) -> bool:
        """The digits could already be the whole number, e.g. a mobile that happens to start with 91, or an order number."""
        if self.kind == "phone":
            return _FORMAT.clean(Kind.PHONE, digits) is not None
        if self.kind == "order":
            return _FORMAT.clean(Kind.ORDER, digits) is not None
        return self.complete(digits)

    @property
    def number(self) -> str | None:
        """The draft in stored form, or None while it cannot be right. Never a confirmation: the read-back and the yes still decide."""
        if self.kind == "pincode" or (self.kind is None and len(self.draft) == 6):
            return self.draft if len(self.draft) == 6 else None
        kind = Kind.ORDER if self.kind == "order" else Kind.PHONE
        return _FORMAT.clean(kind, self.draft)


# --- start ------------------------------------------------------------------------------------------------------------------------


class BargeInStartStrategy(MinWordsUserTurnStartStrategy):
    """Pipecat's MinWords (min_words while the agent speaks, one word otherwise), plus: backchannels and anything in the first
    GRACE_S of an agent utterance are dropped from the aggregation, and a lone "no", "wait" or "stop" interrupts."""

    def __init__(self, *, min_words: int = MIN_WORDS, grace_s: float = GRACE_S, **kwargs):
        super().__init__(min_words=min_words, **kwargs)
        self._grace_s = grace_s
        self._agent_since: float | None = None  # when the agent's current utterance began; None while it is quiet

    async def process_frame(self, frame: Frame):
        if isinstance(frame, BotStartedSpeakingFrame):
            self._agent_since = time.monotonic()
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._agent_since = None
        elif isinstance(frame, (TranscriptionFrame, InterimTranscriptionFrame)) and self._agent_since is not None:
            if time.monotonic() - self._agent_since < self._grace_s or is_backchannel(frame.text):
                await self.trigger_reset_aggregation()
                return
            words = _words(frame.text)
            if len(words) == 1 and words[0] in URGENT:
                await self.report_user_turn_started()
                return
        await super().process_frame(frame)


class QuietVADStartStrategy(VADUserTurnStartStrategy):
    """Pipecat's VAD start, only while the agent is quiet. While it speaks, words decide (BargeInStartStrategy)."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._agent_speaking = False

    async def process_frame(self, frame: Frame):
        if isinstance(frame, BotStartedSpeakingFrame):
            self._agent_speaking = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._agent_speaking = False
        elif not self._agent_speaking:
            await super().process_frame(frame)


# --- stop -------------------------------------------------------------------------------------------------------------------------


class CaptureStopStrategy(TurnAnalyzerUserTurnStopStrategy):
    """Smart Turn, overruled while capture mode is on (see the module docstring)."""

    def __init__(self, *, turn_analyzer: BaseTurnAnalyzer, capture: Capture,
                 min_silence_s: float = MIN_SILENCE_S, max_silence_s: float = MAX_SILENCE_S, **kwargs):
        super().__init__(turn_analyzer=turn_analyzer, **kwargs)
        self._capture = capture
        self._min_s, self._max_s = min_silence_s, max_silence_s
        self._releasing = False
        self._clear_turn()

    def _clear_turn(self):
        self._heard: list[str] = []  # final transcripts of this turn
        self._interim_pending = False  # an interim newer than the last final: more words are on their way
        self._quiet_since: float | None = None  # when the caller went quiet, by VAD
        self._analyzer_done = False  # Smart Turn (with Pipecat's transcript wait) would have ended the turn
        self._timer: asyncio.Task | None = None

    @property
    def turn_text(self) -> str:
        return " ".join(self._heard)

    @property
    def decision_scheduled(self) -> bool:
        return self._timer is not None or super().decision_scheduled

    async def _cancel_timer(self):
        if self._timer:
            await self.task_manager.cancel_task(self._timer)
            self._timer = None

    async def handle_user_turn_started(self):
        await super().handle_user_turn_started()
        await self._cancel_timer()
        self._clear_turn()

    async def handle_user_turn_stopped(self):
        if self._capture.active:
            self._capture.draft += digits_in(self.turn_text)
            if self._capture.complete(self._capture.draft) or THATS_IT.search(self.turn_text):
                self._capture.stop()
        await super().handle_user_turn_stopped()
        await self._cancel_timer()
        self._clear_turn()

    async def cleanup(self):
        await self._cancel_timer()
        await super().cleanup()

    async def process_frame(self, frame: Frame):
        await super().process_frame(frame)
        if isinstance(frame, TranscriptionFrame):
            self._heard.append(frame.text)
            self._interim_pending = False
            await self._decide()
        elif isinstance(frame, InterimTranscriptionFrame):
            self._interim_pending = True
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self._quiet_since = None
            await self._cancel_timer()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._quiet_since = frame.timestamp - frame.stop_secs
            if self._capture.active:
                await self._cancel_timer()
                self._timer = self.task_manager.create_task(self._silence_timer(), f"{self}::capture_silence")
            await self._decide()

    async def report_user_turn_stopped(self, **kwargs):
        if self._releasing or not self._capture.active:
            await super().report_user_turn_stopped(**kwargs)
            return
        self._analyzer_done = True  # Smart Turn's word is only advice in capture mode
        await self._decide()

    async def _release(self):
        await self._cancel_timer_from_inside()
        self._releasing = True
        try:
            await super().report_user_turn_stopped()
        finally:
            self._releasing = False

    async def _cancel_timer_from_inside(self):
        timer, self._timer = self._timer, None
        if timer and timer is not asyncio.current_task():
            await self.task_manager.cancel_task(timer)

    async def _silence_timer(self):
        try:
            for limit in (self._min_s, self._max_s):
                await asyncio.sleep(max(0.0, (self._quiet_since or time.time()) + limit - time.time()))
                await self._decide()
                if self._timer is None:  # released
                    return
        except asyncio.CancelledError:
            return
        finally:
            if self._timer is asyncio.current_task():
                self._timer = None

    async def _decide(self):
        """Capture mode only: end the turn now if the rules say so."""
        if not self._capture.active:
            return
        said = digits_in(self.turn_text)
        digits = self._capture.draft + said
        if self._capture.complete(digits) or THATS_IT.search(self.turn_text):
            await self._release()  # Pipecat waits for the caller to stop speaking before it ends the turn
            return
        if self._quiet_since is None or self._interim_pending:
            return
        quiet = time.time() - self._quiet_since
        if quiet >= self._max_s - 0.01:
            await self._release()
        elif quiet >= self._min_s - 0.01 and (self._capture.plausible(digits) or (not said and self._analyzer_done)):
            await self._release()


# --- what the pipeline uses -------------------------------------------------------------------------------------------------------


def turn_strategies(capture: Capture, turn_analyzer: BaseTurnAnalyzer | None = None) -> UserTurnStrategies:
    """Start and stop strategies. turn_analyzer defaults to Pipecat's LocalSmartTurnAnalyzerV3 (bundled v3.2 weights)."""
    if turn_analyzer is None:
        from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

        turn_analyzer = LocalSmartTurnAnalyzerV3()
    return UserTurnStrategies(
        start=[QuietVADStartStrategy(), BargeInStartStrategy()],
        stop=[CaptureStopStrategy(turn_analyzer=turn_analyzer, capture=capture)])


def turn_settings(capture: Capture, turn_analyzer: BaseTurnAnalyzer | None = None) -> dict:
    """Keyword arguments for LLMUserAggregatorParams (add vad_analyzer yourself)."""
    return {
        "user_turn_strategies": turn_strategies(capture, turn_analyzer),
        "user_mute_strategies": [FunctionCallUserMuteStrategy()],
        "user_turn_stop_timeout": STOP_TIMEOUT_S,
    }
