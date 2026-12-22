"""Capturing an order or phone number by voice. Pure logic: text in, decisions out.

A number is only ever read back or refused, never repaired. The caller's "yes" is what makes it right.
"""

import re
from dataclasses import dataclass
from enum import Enum, auto

UNITS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())} | {"oh": "0", "nought": "0"}
TEENS = {w: str(i + 10) for i, w in enumerate("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: str(i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
REPEAT = {"double": 2, "triple": 3}
SOUNDS_LIKE = {"to": "2", "too": "2", "for": "4", "ate": "8", "o": "0", "won": "1", "tree": "3"}  # read as digits only between digits
FILLER = {"uh", "um", "umm", "hmm", "ah", "er", "and", "then", "dash", "hyphen", "space", "plus"}
WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|\d+", re.I)
SAY = list(UNITS)[:10]

MONEY = re.compile(r"^\W*(?:rupees?|rs|lakhs?|crores?|thousand|hundred|percent|days?|years?|months?|minutes?|hours?|am|pm|mbps|degrees?)\b", re.I)
BEFORE_OTHER = re.compile(r"(?:₹|\b(?:rs|rupees|pin ?code|postal code|date|on the|year|card ending)(?:\s+(?:is|was|number))*)\W*$", re.I)
PHONE = re.compile(r"\b(?:phone|mobile|whats ?app|call(?:ing)? me|contact|reach me)\b", re.I)
ORDER = re.compile(r"\b(?:order|booking|ticket|invoice|complaint|customer|account|reference)\b", re.I)
NO = re.compile(r"\b(?:no|nope|nah|nahi|nahin|wrong|incorrect|not|isn't|galat)\b", re.I)
YES = re.compile(r"\b(?:yes|yeah|yep|yup|ya|haan|han|haa|correct|right|exactly|perfect|sahi|okay|ok)\b", re.I)


@dataclass(frozen=True)
class Heard:
    digits: str
    start: int
    end: int
    damaged: bool = False  # part of it was plainly lost, such as "double" with no digit after it


def find(text: str) -> list[Heard]:
    """Every spoken or written number, in order."""
    words = [(m.start(), m.end(), m.group().lower()) for m in WORD.finditer(text)]
    word = lambda k: words[k][2] if k < len(words) else ""  # noqa: E731
    solid = lambda w: w.isdigit() or w in UNITS or w in TEENS or w in TENS or w in REPEAT  # noqa: E731

    def goes_on(k):
        """A run of soft words counts only if a real digit follows it."""
        while word(k) in SOUNDS_LIKE or word(k) in FILLER:
            k += 1
        return solid(word(k))

    out, i = [], 0
    while i < len(words):
        if not solid(word(i)):
            i += 1
            continue
        digits, damaged, j, last = "", False, i, i
        while j < len(words):
            w, nxt = word(j), word(j + 1)
            if w.isdigit():
                digits += w
            elif w in REPEAT:
                d = nxt if nxt.isdigit() else UNITS.get(nxt) or SOUNDS_LIKE.get(nxt)
                if d:
                    digits += d[0] * REPEAT[w] + d[1:]
                    j += 1
                else:
                    damaged = True
            elif w in UNITS:
                digits += UNITS[w]
            elif w in TEENS:
                digits += TEENS[w]
            elif w in TENS:
                follows = nxt in UNITS and UNITS[nxt] != "0"
                digits += TENS[w] + (UNITS[nxt] if follows else "0")
                j += follows
            elif w in SOUNDS_LIKE and digits and goes_on(j + 1):
                digits += SOUNDS_LIKE[w]
            elif w in FILLER and digits and goes_on(j + 1):
                j += 1
                continue
            else:
                break
            last, j = j, j + 1
        out.append(Heard(digits, words[i][0], words[last][1], damaged))
        i = last + 1
    return out


class Kind(Enum):
    PHONE = "phone"
    ORDER = "order"


@dataclass(frozen=True)
class Format:
    """How many digits an order number has. A business that states it gets wrong lengths caught without troubling the caller."""

    order_min: int = 4
    order_max: int = 11

    def clean(self, kind: Kind, digits: str) -> str | None:
        """The number in its stored form, or None if it cannot be right."""
        if kind is Kind.PHONE:
            digits = digits[2:] if len(digits) == 12 and digits.startswith("91") else digits[1:] if len(digits) == 11 and digits[0] == "0" else digits
            return digits if re.fullmatch(r"[6-9]\d{9}", digits) else None
        return digits if digits.isdigit() and self.order_min <= len(digits) <= self.order_max else None


def wanted(text: str) -> tuple[Kind, Heard] | None:
    """The order or phone number a caller has just given, if any (decision 29)."""
    for h in find(text):
        before, after = text[: h.start], text[h.end :]
        if len(h.digits) < 4 and not (h.damaged and (ORDER.search(before) or PHONE.search(before))):
            continue
        if MONEY.match(after) or BEFORE_OTHER.search(before):
            continue
        near = " ".join(before.split()[-8:])
        said_phone, said_order = PHONE.search(near), ORDER.search(near)
        if said_phone and (not said_order or said_phone.end() > said_order.end()):
            return Kind.PHONE, h
        looks_phone = not said_order and Format().clean(Kind.PHONE, h.digits) is not None
        return (Kind.PHONE if looks_phone else Kind.ORDER), h
    return None


def answer(text: str) -> bool | None:
    """Yes, no, or None when it is not clear. Anything negative wins: "that's not right" is a no."""
    if NO.search(text):
        return False
    return True if YES.search(text) else None


def groups(kind: Kind, digits: str) -> list[str]:
    """Phone numbers 5 and 5. Others in threes, ending in twos rather than leaving one digit alone."""
    if kind is Kind.PHONE:
        return [digits[:5], digits[5:]]
    sizes = [3] * (len(digits) // 3)
    rest = len(digits) % 3
    if rest == 1 and sizes:
        sizes[-1:] = [2, 2]
    elif rest:
        sizes.append(rest)
    out, k = [], 0
    for n in sizes:
        out.append(digits[k : k + n])
        k += n
    return out


def spoken(kind: Kind, digits: str) -> str:
    return ", ".join(" ".join(SAY[int(c)] for c in g) for g in groups(kind, digits))


class Step(Enum):
    CONFIRM = auto()  # read back, waiting for yes or no
    RETRY = auto()  # asked for one digit at a time
    KEYPAD = auto()
    DONE = auto()
    GAVE_UP = auto()


class Say(Enum):
    READ_BACK = "number_check"
    UNCLEAR = "number_unclear"
    RETRY = "number_retry"
    WRONG_LENGTH = "number_length"
    KEYPAD = "keypad_open"
    ACCEPTED = "keypad_thanks"
    GAVE_UP = "number_gave_up"


class Capture:
    """One number, from first hearing to confirmed. Each method returns what to say next, or None when there is nothing to say."""

    def __init__(self, kind: Kind, fmt: Format, keypad: bool):
        self.kind, self.fmt, self._keypad = kind, fmt, keypad
        self.step, self.number = Step.CONFIRM, ""
        self.misses, self.exchanges, self._unclear, self.by = 0, 0, False, ""

    def _offer(self, heard: Heard | None, damaged: bool) -> Say:
        number = None if heard is None or heard.damaged or damaged else self.fmt.clean(self.kind, heard.digits)
        if number is None:
            return self._miss(Say.WRONG_LENGTH if heard and not heard.damaged and not damaged else Say.RETRY)
        self.step, self.number, self._unclear = Step.CONFIRM, number, False
        return Say.READ_BACK

    def _miss(self, why: Say) -> Say:
        self.number, self._unclear = "", False
        self.misses += 1
        if self.misses < 2:
            self.step = Step.RETRY
            return why
        if self._keypad:
            self.step = Step.KEYPAD
            return Say.KEYPAD
        self.step = Step.GAVE_UP
        return Say.GAVE_UP

    def start(self, heard: Heard, damaged=False) -> Say:
        return self._offer(heard, damaged)

    def turn(self, text: str, damaged=False) -> Say | None:
        """The caller spoke. damaged: some of their speech gave no words."""
        self.exchanges += 1
        numbers = [h for h in find(text) if len(h.digits) >= 4 or h.damaged]
        said = max(numbers, key=lambda h: len(h.digits), default=None)
        if self.step is Step.RETRY:
            return self._offer(said, damaged)
        if self.step is not Step.CONFIRM:
            return None
        if said:  # "no, it's 4 4 7 1": a correction, which uses up the spoken retry
            same = self.fmt.clean(self.kind, said.digits) == self.number and not said.damaged and not damaged
            if same and answer(text) is not False:
                return self._accept("voice")
            if self.misses:
                return self._miss(Say.RETRY)
            self.misses = 1
            return self._offer(said, damaged)
        reply = answer(text)
        if reply:
            return self._accept("voice")
        if reply is None and not self._unclear:
            self._unclear = True
            return Say.UNCLEAR
        return self._miss(Say.RETRY)

    def _accept(self, by) -> None:
        self.step, self.by = Step.DONE, by

    def keys(self, digits: str) -> bool:
        """Digits typed on the keypad. False means they cannot be right and the keypad stays open."""
        number = self.fmt.clean(self.kind, digits) if self.step is Step.KEYPAD else None
        if number is None:
            return False
        self.number = number
        self._accept("keypad")
        return True

    def close(self) -> Say:
        """The keypad failed, or the caller did not use it."""
        self.step = Step.GAVE_UP
        return Say.GAVE_UP
