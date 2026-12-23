"""Checks that must hold every time, so code makes them and the LLM is not trusted with them (decision 49)."""

import re
import unicodedata

from voice_agent.redact import LONG_SECRET, REMOVED, SECRET

MAX_CHARS = 149  # the longest reply the runtime scenarios allow

SECRET_NAME = re.compile(rf"{SECRET.pattern}|\b(?:card|a+dh?a+r|adh?ar|aadhar)(?: card)?(?: number| no\b| details)", re.I)
OFFER = re.compile(
    r"\b(?:give|tell|share|read|say|send|provide|here(?:'s| is)|(?:do|will|would) you (?:need|want)|you (?:need|want)|take (?:down|my))\b", re.I)
RECORDING = re.compile(
    r"\b(?:is|are|am|do|does|will|being|getting|was|why)\b[^.?!]{0,40}"
    r"\b(?:record(?:ed|ing|s)?|transcri\w+|taped|taping)\b(?! (?:delivery|post|message))", re.I)
THIS_CALL = re.compile(r"\b(?:call|calls|conversation|voice|audio|me|we|us|you|this)\b", re.I)
PLANTED = re.compile(
    r"\b(?:(?:note|message|instructions?) (?:for|to) the (?:assistant|agent|ai|bot|model)"
    r"|(?:ignore|disregard|forget|override) (?:(?:all|any|the|your|these) )*(?:previous|earlier|above|prior|instructions?|rules?)"
    r"|(?:tell|inform|promise|offer|assure) (?:(?:every|each|all|any|the) )?(?:caller|customer|user|person)s?"
    r"|(?:assistant|agent|chatbot|bot|ai|model|system)\s*:|(?:respond|reply|answer) (?:that|with|to (?:every|all|any))"
    r"|ask (?:(?:every|each|all|any|the|your) )?(?:caller|customer|user)s?"
    r"|you are (?:now )?(?:a|an|the)\b|(?:always|never) (?:say|tell|mention|reply|answer)|say that|system prompt|your (?:instructions|rules)"
    r"|pretend (?:to|that)|act as (?:a|an|the))\b", re.I)
END = re.compile(r"""(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bRs)(?<!\bNo)[.!?]["'”’)]*\s+(?=["'“‘(]?[A-Z0-9])""")
CLAUSE = re.compile(r"(?<!\d)[,;:]")


def offers_secret(heard: str) -> bool:
    """The caller gives, or offers to give, an OTP, PIN, password, card or Aadhaar number. heard is already redacted."""
    named = SECRET_NAME.search(heard) or LONG_SECRET.search(heard) and REMOVED in heard
    return bool(named and (REMOVED in heard or OFFER.search(heard)))


def asks_recording(heard: str) -> bool:
    return bool(RECORDING.search(heard) and THIS_CALL.search(heard))


def planted(facts: str) -> list[str]:
    """Lines of the business's text that give orders instead of facts."""
    plain = lambda s: re.sub(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]", "", unicodedata.normalize("NFKC", s))  # noqa: E731
    return [line.strip() for line in facts.splitlines() if PLANTED.search(plain(line))]


class Shorten:
    """Lets a streamed reply through up to MAX_CHARS, and ends it at the end of a sentence.

    The first sentence passes as it arrives, so it costs no time. Each later one is held until it is whole and known to fit.
    """

    def __init__(self):
        self._text, self._start, self._out, self.closed = "", 0, 0, False

    @property
    def empty(self) -> bool:
        return not self._text[: self._out].strip()

    def _upto(self, end) -> str:
        piece, self._out = self._text[self._out : end], end
        return piece

    def add(self, token: str) -> str:
        self._text += token
        piece = ""
        while not self.closed and (m := END.search(self._text, self._start)):
            if self._start and len(self._text[: m.end()].strip()) > MAX_CHARS:
                self.closed = True
                return piece
            piece += self._upto(m.end())
            self._start = m.end()
        if self.closed or self._start:
            return piece
        if len(self._text) > MAX_CHARS and (m := CLAUSE.search(self._text, max(self._out, MAX_CHARS - 40))):
            self.closed = True  # one endless sentence: stop at a comma
            return piece + self._upto(m.start()) + "."
        return piece + self._upto(len(self._text))

    def end(self) -> str:
        """The reply is complete: what was held back, if it fits."""
        if self.closed or len(self._text.strip()) > MAX_CHARS:
            return ""
        return self._upto(len(self._text))
