"""What it means when a caller makes a sound while the agent is speaking (decision 62)."""

import re
from enum import Enum, auto

from voice_agent.numbers import NO, find

BACK = set("""ah aha acha achha accha alright fine good great haan ha han hmm hm huh mhm mm mmm oh ok okay right sure theek thik hai ji uh um un wow yeah yep yes ya
yup i see got it sir madam""".split())
HOLD = re.compile(
    r"^\W*(?:(?:ok|okay|yes|yeah|please|sorry|no|uh|um)\W+)*(?:(?:hold on|hang on|wait|one (?:minute|moment|second|sec)|just a (?:minute|moment|second|sec)|give me a (?:minute|moment|second|sec)"
    r"|two minutes|let me (?:check|see|find it|look))\W*)+(?:(?:please|sir|madam|let me (?:check|see|find|look|get|go)(?: (?!if\b|whether\b)\w+){0,7})\W*)*$", re.I)
AGAIN = re.compile(
    r"^\W*(?:(?:sorry|pardon|what|please|excuse me|can you|could you|will you|once|i didn't (?:hear|get|catch) (?:that|you))\W+)*"
    r"(?:(?:repeat|say) (?:that|it|this)(?: (?:again|once more|one more time))?|repeat|come again|say again|what did you say|pardon|once more)\W*(?:(?:please|sir|madam|slowly|more slowly|slower|loudly|louder|clearly|a bit|little)\W*)*$", re.I)


# A sentence that stops on one of these is going on: "my order is", "I want to", "and".
# Also a pronoun: with Smart Turn in doubt, "I want someone to fix it" was "fix it at my home" (a played call, 2026-12-31).
GOING_ON = set("""a about after also an and any are as at because been before but by can could do does during for from had has have he how i if in into is it's its
just like may might my need no not of on or our please she should so than that the their then there these they this those to um uh er hmm umm until very want
was we were what when where which while who why will with without would you your actually basically means mean number order
it them him her me""".split())


def sounds_finished(text: str | None) -> bool:
    """The words so far could be a whole sentence. Used only when Smart Turn doubts it, to wait less (decision 66)."""
    words = _words(text or "")
    return len(words) >= 3 and words[-1] not in GOING_ON and not words[-1].isdigit() and not text.rstrip().endswith((",", "-", "..."))


class Over(Enum):
    GO_ON = auto()  # a cough, "haan", or the agent's own echo
    CUT = auto()  # the caller wants to speak
    ANSWER = auto()  # a short answer to the question the agent has just finished asking


def _words(text):
    return re.findall(r"[a-z']+|\d", text.lower().replace("’", "'"))


def is_echo(heard: str, said: str) -> bool:
    """Most of what was heard is what the agent was saying, in the same order. Short words prove nothing."""
    h, s = _words(heard), _words(said)
    if len(h) < 2:
        return False
    at = hits = 0
    for w in h:
        if w in s[at:]:
            at, hits = at + s[at:].index(w) + 1, hits + 1
    return hits / len(h) >= 0.75


def meaning(heard: str, said: str, asked: bool, second: bool) -> Over:
    """heard: the caller's words so far. said: what the agent has said in this utterance, and what comes next.

    asked: the agent's question has just been heard to its end. second: another sound came a moment ago.
    """
    words = _words(heard)
    if not words:
        return Over.CUT if second else Over.GO_ON
    if is_echo(heard, said):
        return Over.GO_ON
    if asked:
        return Over.ANSWER
    return Over.GO_ON if set(words) <= BACK and not NO.search(heard) else Over.CUT


def corrects(heard: str, said: str) -> bool:
    """Over a number being read back: a no, a wait, or other digits. A yes over it confirms nothing."""
    if is_echo(heard, said):
        return False
    return bool(NO.search(heard) or re.search(r"\b(?:wait|stop|hold on|hang on)\b", heard, re.I) or any(len(h.digits) >= 2 for h in find(heard)))


