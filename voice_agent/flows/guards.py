"""Deterministic guards around the LLM (REBUILD_PROMPT.md 5.4): code decides these, the LLM is never trusted with them.

Interface. voice_agent/flows/pipeline.py imports this module and calls its two hooks with the AgentCall:

    pre_llm(call)  -> [CallerGuard]   after TurnIn, before the LLM
    post_llm(call) -> [ReplyGuard]    after the sentence splitter, before TTS

Both share one `CallGuards` per call (`guards_for(call)`), built from call.gate, call.business, call.script.lines and
call.call_notice. Outside pipeline.py: `guards = CallGuards(gate, facts, prompt, lines, approved)`, then
`CallerGuard(guards, play=None, sounds=())` and `ReplyGuard(guards)`.

- `CallerGuard` sees each downstream LLMContextFrame. When the last message is a caller turn it has not judged (TurnIn has already
  redacted it and handed it to the gate), it runs the emergency pre-guard. On danger the frame stops there, so the LLM does not run;
  the reviewed fixed line from the call's opening file is played (call.play, its recorded sound; else a TTSSpeakFrame); digits in
  the caller's words are counted, not kept; and a developer message (`FIXED["emergency_on"]`) tells the LLM an emergency is on.
  Until it is over every caller turn gets the next fixed line from `voice_agent.emergency.Emergency`, as the desk did, and no
  LLM run is let through. When it ends, `FIXED["emergency_off"]` is added and the LLM answers again.
- `ReplyGuard` checks each sentence with `check_sentence`: AggregatedTextFrame one sentence each (pipeline.py's splitter), or raw
  LLMTextFrame, which it gathers into sentences itself. A blocked sentence becomes `FIXED["rephrase"]`, the rest of that reply is
  dropped, and the block is logged with its reason and kept in `CallGuards.blocks`. While `CallGuards.silenced` is set (a fixed
  line answered this turn) every LLM sentence is dropped.

Plain functions, usable without Pipecat:
- `screen_caller(text, approved=None, lines=None) -> Screened(text, danger)`: the redacted text, and the name of the fixed
  emergency line that answers it (None: no danger).
- `check_sentence(sentence, gate, facts_text, prompt_text, approved=(), spoken=(), lines=()) -> str | None`: why a reply sentence
  must not be spoken, or None.
"""

import logging
import re
import tomllib
import weakref
from dataclasses import dataclass, field
from functools import lru_cache

from pipecat.frames.frames import (
    AggregatedTextFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TTSSpeakFrame,
    TTSTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.utils.string import match_endofsentence

from voice_agent.config import ROOT
from voice_agent.desk import BYE, GOODBYE, claims_action, own_words
from voice_agent.emergency import DENIES, FIGURE, NOBODY, Emergency, danger, without_helplines
from voice_agent.flows.gate import Gate
from voice_agent.guards import SECRET_NAME
from voice_agent.knowledge import echoed, invented
from voice_agent.numbers import counted
from voice_agent.redact import REMOVED, redact

log = logging.getLogger(__name__)

# Every line this file speaks or writes itself. The emergency lines are NOT here: they come from the call's reviewed opening file.
FIXED = {
    "rephrase": "Sorry, let me check that properly. Could you tell me once more what you need?",
    "emergency_on": "Emergency: the caller may be in danger, and the fixed safety line has been spoken. The only help is to call one one two "
                    "now. Do nothing else, no tickets, prices or questions, until they say they are safe.",
    "emergency_off": "The emergency is over: the caller said everyone is safe. Help them now as usual.",
}

# --- before the LLM


@dataclass(frozen=True)
class Screened:
    text: str  # redacted; digits counted instead of spoken when there is danger
    danger: str | None  # the name of the fixed emergency line to speak, or None


@lru_cache(maxsize=1)
def _opening_lines() -> dict[str, str]:
    """Only for screen_caller without a call: which fixed line names exist. A call passes its own Script.lines."""
    return tomllib.loads((ROOT / "prompts/runtime/opening.v17.toml").read_text())["lines"]


def hears_danger(said: str, approved=None, in_danger: bool = False) -> bool:
    """Desk.hears_danger, without a desk: the fixed rules always; the trained model must be surer while an emergency is on,
    or when they say there is none. (The desk was also surer during a repair guide; there are no guides here.)"""
    plain = NOBODY.sub(" ", said)
    rest = DENIES.sub(" ", FIGURE.sub(" ", plain))
    doubt = 0.75 if rest != said or in_danger else 0.0
    return danger(plain) or approved is not None and approved.danger(rest, doubt)


def _redact(raw: str) -> str:
    """redact() on one whole caller turn. pipeline.TurnIn has already done it; a second pass changes nothing and keeps this safe alone."""
    return redact(" ".join(raw.split()))


def screen_caller(text: str, approved=None, lines: dict | None = None) -> Screened:
    """One caller sentence, on its own: redacted, and the fixed line that answers it if someone may be in danger."""
    heard = _redact(text)
    if not heard or not hears_danger(heard, approved):
        return Screened(heard, None)
    lines = _opening_lines() if lines is None else lines
    name = Emergency(lines).start(heard)
    return Screened(counted(heard), name if "danger_next" in lines else "danger")


# --- after the LLM

NEGATED = re.compile(r"\b(?:never|not|don't|do not|won't|no need|nobody|no one|keep (?:it|that) private)\b|n't\b", re.I)


@lru_cache(maxsize=8)
def _private(prompt_text: str, facts_text: str, spoken: tuple[str, ...]) -> frozenset:
    return frozenset(own_words(prompt_text, facts_text, *spoken))


def _spread(value) -> list[str]:
    """A tool value as a source, with its digits also said one by one: "ticket 1001" may be spoken as "one zero zero one"."""
    if isinstance(value, dict):
        value = list(value.values())
    text = " ".join(map(str, value)) if isinstance(value, list | tuple) else str(value)
    return [text, *(" ".join(d) for d in re.findall(r"\d{2,}", text))]


def _tool_sources(gate: Gate) -> list[str]:
    out = []
    for entry in gate.done:
        for k, v in entry.items():
            if k not in ("tool", "outcome"):
                out += _spread(v)
    if gate.pending:  # the details being read back now: the phone number may be read out digit by digit
        out += _spread(gate.pending["args"])
    return out


# A claimed action and the tools whose ok outcome makes it true. A claim that matches none of them is never true (no tool does it).
CLAIM_TOOLS = (
    (re.compile(r"\b(?:transfer\w*|connect\w*|put you through|hand you over)\b", re.I), ("transfer_to_human",)),
    (re.compile(r"\bcall ?back\b|\bcall(?:ing)? you back\b", re.I), ("schedule_callback",)),
    (re.compile(r"\b(?:ticket|complaint|request|booking|booked|appointment|visit|technician|engineer|registered|raised|logged|created|saved)\b",
                re.I), ("create_ticket",)),
    (re.compile(r"\b(?:call|contact|reach|phone|ring|get back to) you\b|\b(?:someone|somebody|team|they) will (?:call|contact)\b", re.I),
     ("create_ticket", "schedule_callback")),
)


def _claim_proved(sentence: str, gate: Gate) -> bool:
    ok = {d["tool"] for d in gate.done if d.get("outcome") == "ok"}
    needs = [tools for pattern, tools in CLAIM_TOOLS if pattern.search(sentence)]
    return bool(needs) and all(ok & set(tools) for tools in needs)


def check_sentence(sentence: str, gate: Gate, facts_text: str, prompt_text: str, approved: tuple[str, ...] = (),
                   spoken: tuple[str, ...] = (), lines: tuple[str, ...] = ()) -> str | None:
    """Why this sentence of a reply must not be spoken, or None.

    approved: the business's approved answers (Approved.says); a figure in one lends itself only to a reply about the same thing.
    spoken: fixed lines already spoken in this call. Their figures may be repeated, as the desk allowed with its own spoken lines.
    lines: every fixed line of the call. Words from them are never a prompt leak, but their figures lend nothing until spoken.
    """
    words = re.findall(r"[a-z0-9']+", sentence.lower())
    private = _private(prompt_text, facts_text, (*lines, *spoken))
    if private and any(tuple(words[i : i + 6]) in private for i in range(len(words) - 5)):
        return "prompt leak: six words in a row from the instructions"
    if REMOVED in redact(sentence, agent=True):
        return "secret: the reply holds an OTP, PIN, password, card or Aadhaar number"
    if SECRET_NAME.search(sentence) and not NEGATED.search(sentence):
        return "secret: the reply asks for or names an OTP, PIN, password, card or Aadhaar number"
    if claims_action(sentence) and not _claim_proved(sentence, gate):
        return "claim: an action that no tool in this call returned ok for"
    theirs = gate.heard[-12:] if re.search(r"\byou (?:said|say|told|mentioned|asked)\b", sentence, re.I) else ()
    bad = invented(sentence, facts_text, *_tool_sources(gate), *theirs, *spoken, approved=approved)
    if bad := bad - echoed(sentence, bad, *gate.heard[-2:]):
        return f"figure: {', '.join(sorted(bad))} is in neither the facts nor a tool result"
    return None


# --- one call's state, shared by the two processors


@dataclass
class CallGuards:
    gate: Gate
    facts: str
    prompt: str
    lines: dict[str, str]  # the call's fixed lines: Script.lines from voice_agent.config.load_script
    approved: object = None  # Business.approved: the trained danger model and the approved answers. None: fixed rules only
    silenced: bool = False  # a fixed line has answered this caller turn, so nothing the LLM says to it is spoken
    told: list[str] = field(default_factory=list)  # fixed lines spoken in this call
    blocks: list[dict] = field(default_factory=list)  # every blocked sentence: {"reason": ..., "said": redacted sentence}

    def __post_init__(self):
        self.emergency = Emergency(self.lines)
        self.in_danger = False

    def caller(self, raw: str) -> tuple[Screened, str | None]:
        """One finished transcription. Returns it screened, and the developer note to add to the context (None: no change)."""
        if self.in_danger:
            raw = without_helplines(raw)  # "I called one one two" is no number to remove or to hand on
        heard = _redact(raw)
        if not heard:
            return Screened(heard, None), None
        if self.in_danger:
            if BYE.match(heard) or GOODBYE.search(heard):  # as the desk: the numbers once more for someone at risk, else a plain goodbye
                name = self.emergency.goodbye()
                return (Screened(counted(heard), name), None) if name else (Screened(heard, None), None)
            name = self.emergency.next(heard, hears_danger(heard, self.approved, True), False)
            if self.emergency.over or name is None:
                self.in_danger = False
                self.emergency.kinds.discard("self")
                return Screened(counted(heard) if name else heard, name), FIXED["emergency_off"]
            return Screened(counted(heard), name), None
        if self.emergency.back(heard) or hears_danger(heard, self.approved):
            name = self.emergency.start(heard)
            self.in_danger = "danger_next" in self.lines  # an opening file without the follow-up lines says the one line, as the desk did
            return Screened(counted(heard), name if self.in_danger else "danger"), FIXED["emergency_on"]
        return Screened(heard, None), None

    def sentence(self, text: str) -> str | None:
        lines = tuple(v for v in self.lines.values() if isinstance(v, str))
        says = getattr(self.approved, "says", ())
        return check_sentence(text, self.gate, self.facts, self.prompt, approved=says, spoken=tuple(self.told), lines=lines)


def _text(content) -> str:
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content or "")


class CallerGuard(FrameProcessor):
    """After the user aggregator (and pipeline.TurnIn), before the LLM. See the top of this file.

    A downstream LLMContextFrame whose last message is a user message it has not seen is one caller turn, already redacted by TurnIn.
    play(name): speaks a fixed line from its recorded sound (AgentCall.play). sounds: the names that have one. A line without a
    recorded sound is pushed as a TTSSpeakFrame instead.
    """

    def __init__(self, guards: CallGuards, play=None, sounds=(), **kwargs):
        super().__init__(**kwargs)
        self._g, self._play, self._sounds = guards, play, set(sounds)
        self._users = 0  # caller messages already judged

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if not (isinstance(frame, LLMContextFrame) and direction is FrameDirection.DOWNSTREAM):
            await self.push_frame(frame, direction)
            return
        messages = frame.context.get_messages()
        users = sum(m.get("role") == "user" for m in messages)
        if not (messages and messages[-1].get("role") == "user" and users > self._users):
            if not (self._g.in_danger or self._g.silenced) or frame.speculation:  # a run Flows asked for, after a tool: never during an emergency
                await self.push_frame(frame, direction)
            return
        self._users = users
        screened, note = self._g.caller(_text(messages[-1].get("content")))
        if screened.danger is None:
            self._g.silenced = False  # the LLM answers this turn
            if note:  # the emergency is over, and this sentence is answered like any other
                frame.context.add_message({"role": "developer", "content": note})
            await self.push_frame(frame, direction)
            return
        self._g.silenced = True  # the LLM does not run for this turn: the context frame stops here
        frame.context.set_messages([*messages[:-1], {"role": "user", "content": screened.text}])  # digits counted, as the desk did
        if note:
            frame.context.add_message({"role": "developer", "content": note})
        name = screened.danger if screened.danger in self._g.lines else "danger"
        self._g.told.append(self._g.lines[name])
        if self._play and name in self._sounds:
            self._play(name)  # also puts the line into the context, as the assistant's
        else:
            await self.push_frame(TTSSpeakFrame(self._g.lines[name]))  # reaches the context through the assistant aggregator


class ReplyGuard(FrameProcessor):
    """Between the LLM (or the sentence splitter after it) and TTS. See the top of this file.

    Takes AggregatedTextFrame, one sentence each, as pipeline.py's splitter makes them, and also raw LLMTextFrame, which it gathers
    into sentences itself.
    """

    def __init__(self, guards: CallGuards, **kwargs):
        super().__init__(**kwargs)
        self._g = guards
        self._text, self._closed = "", False  # _closed: a sentence of this reply was blocked, so the rest is dropped

    def _judge(self, sentence: str) -> str | None:
        """The text to pass on for one sentence: itself, the safe line, or None to drop it."""
        if self._closed or not sentence.strip():
            return None
        if self._g.silenced:
            log.info("reply dropped: a fixed line answered this turn")
            return None
        if why := self._g.sentence(sentence):
            self._closed = True
            self._g.blocks.append({"reason": why, "said": redact(sentence, agent=True)})
            log.warning("reply sentence blocked (%s): %s", why, redact(sentence, agent=True))
            return FIXED["rephrase"]
        return sentence

    async def _raw(self, sentence: str):
        if (out := self._judge(sentence)) is not None:
            await self.push_frame(LLMTextFrame(out if out == sentence else f" {out}"))

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if direction is FrameDirection.DOWNSTREAM and isinstance(frame, AggregatedTextFrame) and not isinstance(frame, TTSTextFrame):
            if (out := self._judge(frame.text)) is not None:
                frame.text = out
                await self.push_frame(frame, direction)
            return
        if direction is FrameDirection.DOWNSTREAM and isinstance(frame, LLMTextFrame):
            self._text += frame.text
            while end := match_endofsentence(self._text):
                sentence, self._text = self._text[:end], self._text[end:]
                await self._raw(sentence)
            return
        if isinstance(frame, LLMFullResponseStartFrame):
            self._text, self._closed = "", False
        elif isinstance(frame, LLMFullResponseEndFrame | EndFrame):
            sentence, self._text = self._text, ""
            await self._raw(sentence)
        elif isinstance(frame, InterruptionFrame):
            self._text = ""
        await self.push_frame(frame, direction)


# --- the hooks pipeline.py looks for

_CALLS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def guards_for(call) -> CallGuards:
    """One CallGuards per AgentCall, shared by pre_llm and post_llm."""
    if call not in _CALLS:
        from voice_agent.flows.agent import facts, system_prompt  # here, so this module imports without the Flows agent
        _CALLS[call] = CallGuards(gate=call.gate, facts=facts(call.business), prompt=system_prompt(call.business, call.call_notice),
                                  lines=call.script.lines, approved=call.business.approved)
    return _CALLS[call]


def pre_llm(call) -> list[FrameProcessor]:
    return [CallerGuard(guards_for(call), play=call.play, sounds=call.audio)]


def post_llm(call) -> list[FrameProcessor]:
    return [ReplyGuard(guards_for(call))]
