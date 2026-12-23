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
# Read as digits only between digits, at the very end of a sentence, or when the whole reply is digits (decision 33).
SOUNDS_LIKE = {"to": "2", "too": "2", "for": "4", "foot": "4", "fire": "5", "ate": "8", "it": "8", "eat": "8", "o": "0", "won": "1", "tree": "3"}
FILLER = {"uh", "um", "umm", "hmm", "ah", "er", "and", "then", "dash", "hyphen", "space", "plus"}
WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|[0-9]+", re.I)  # not \\d, which also matches digits of other scripts
SAY = list(UNITS)[:10]

MONEY = re.compile(r"^\W*(?:rupees?|rs|lakhs?|crores?|thousand|hundred|percent|days?|years?|months?|minutes?|hours?|am|pm|mbps|degrees?)\b", re.I)
MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
WHEN = re.compile(rf"\b(?:{MONTHS}|in|since|at|from|by|around|till|until|before|after|between|year)\W*$", re.I)  # a year or a time follows
BEFORE_OTHER = re.compile(r"(?:₹|\b(?:rs|rupees|pin ?code|postal code|date|on the|year|card ending)(?:\s+(?:is|was|number))*)\W*$", re.I)
PHONE = re.compile(r"\b(?:phone|mobile|whats ?app|call(?:ing)? me|contact|reach me)\b", re.I)
ORDER = re.compile(r"\b(?:order|booking|ticket|invoice|complaint|customer|account|reference)\b", re.I)
NO = re.compile(r"\b(?:no|nope|nah|nahi|nahin|wrong|incorrect|not|galat|never|\w+n't)\b", re.I)
YES = {*"yes yeah yep yup ya haan han haa correct right exactly perfect sahi okay ok".split()}
# Words that may stand beside a yes. Anything else, such as "but", "think" or a digit, makes the reply unclear, never a yes.
WITH_YES = YES | {
    *"that's thats that is it's its it this the number my all please thank thanks you sir madam ma'am ji hai absolutely sure fine good".split()}


@dataclass(frozen=True)
class Heard:
    digits: str
    start: int
    end: int
    damaged: bool = False  # part of it was plainly lost, such as "double" with no digit after it


def find(text: str, soft=True) -> list[Heard]:
    """Every spoken or written number, in order. soft: whether words that sound like digits may count."""
    words = [(m.start(), m.end(), m.group().lower()) for m in WORD.finditer(text)]
    word = lambda k: words[k][2] if k < len(words) else ""  # noqa: E731
    solid = lambda w: w.isdigit() or w in UNITS or w in TEENS or w in TENS or w in REPEAT  # noqa: E731

    only_digits = any(solid(w) for *_, w in words) and all(solid(w) or w in SOUNDS_LIKE or w in FILLER for *_, w in words)

    def goes_on(k):
        """A run of soft words counts only if a real digit or the end of the text follows it."""
        while word(k) in SOUNDS_LIKE or word(k) in FILLER:
            k += 1
        return k == len(words) or solid(word(k))

    alike = SOUNDS_LIKE if soft else {}

    out, i = [], 0
    while i < len(words):
        if not solid(word(i)) and not (only_digits and word(i) in alike):
            i += 1
            continue
        digits, damaged, j, last = "", False, i, i
        while j < len(words):
            w, nxt = word(j), word(j + 1)
            if w.isdigit():
                digits += w
            elif w in REPEAT:
                d = nxt if nxt.isdigit() else UNITS.get(nxt) or alike.get(nxt)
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
            elif w in alike and (digits or only_digits) and goes_on(j + 1):
                digits += alike[w]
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
            return digits if re.fullmatch(r"[6-9][0-9]{9}", digits) else None
        return digits if re.fullmatch(r"[0-9]+", digits) and self.order_min <= len(digits) <= self.order_max else None


NAMES_NUMBER = re.compile(
    r"\b(?:order|oder|odor|booking|ticket|invoice|complaint|customer|account|reference|phone|mobile|contact)(?: id| no| number| num)\b", re.I)


GIVES_NUMBER = re.compile(
    rf"(?:{NAMES_NUMBER.pattern}|\b(?:call|reach) me)(?:\W+(?!card|aadha?ar|adhar|otp|pin|password|cvv)[\w']+){{0,3}}\W*\[removed\]", re.I)


def without_numbers(text: str) -> str:
    """The sentence with anything that may be part of the number taken out."""
    named = NAMES_NUMBER.search(text)
    for h in reversed(find(text)):
        if len(h.digits) > 2 or (named and h.start > named.start()):
            text = text[: h.start] + text[h.end :]
    return " ".join(text.replace("[removed]", " ").split())


def may_hold_number(text: str) -> bool:
    """Worth a moment's wait for more digits."""
    return NAMES_NUMBER.search(text) is not None or any(len(h.digits) > 1 or h.damaged for h in find(text))


def wanted(text: str, damaged=False) -> list[tuple[Kind, Heard | None]]:
    """The order and phone numbers a caller has just given (decisions 29 and 32). None instead of a number: named, but not usable."""
    out = []
    # Sound-alikes count only once the caller is known to be giving a number: "open from nine to five thirty" is not one.
    for h in find(text, soft=bool(ORDER.search(text) or PHONE.search(text))):
        before, after = text[: h.start], text[h.end :]
        near = " ".join(before.split()[-8:])
        phone, order = PHONE.search(near), ORDER.search(near)
        if MONEY.match(after) or BEFORE_OTHER.search(before):
            continue
        if len(h.digits) < 10 and WHEN.search(before) and not NAMES_NUMBER.search(near):
            continue
        if len(h.digits) < 4 and not h.damaged and not NAMES_NUMBER.search(near):
            continue
        if phone and (not order or phone.end() > order.end()):
            kind = Kind.PHONE
        else:
            kind = Kind.PHONE if not order and Format().clean(Kind.PHONE, h.digits) else Kind.ORDER
        out.append((kind, None if damaged else h))
    if len(out) > 1 and len(ORDER.findall(text)) + len(PHONE.findall(text)) < len(out):
        out = [(out[0][0], None)]  # one number heard in pieces, so none of the pieces can be it
    # Misheard with too many digits, a number looks like a card or Aadhaar number and is removed. Ask again; never ask for what was removed.
    hidden = GIVES_NUMBER.search(text)
    if not out and (hidden or damaged and NAMES_NUMBER.search(text)):
        named = (hidden or NAMES_NUMBER.search(text)).group()
        out.append((Kind.PHONE if PHONE.search(named) else Kind.ORDER, None))
    return out


def answer(text: str) -> bool | None:
    """Yes, no, or None when it is not clear. A doubtful yes is not a yes."""
    if NO.search(text):
        return False
    words = [w.lower() for w in re.findall(r"[\w']+", text.replace("’", "'"))]
    return True if YES & set(words) and set(words) <= WITH_YES else None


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
    """The line to play. Values are the names in opening.v2.toml."""

    CHECK = "number_check"
    YES_NO = "number_yes_no"
    RETRY = "number_retry"
    WRONG_LENGTH = "number_wrong_length"
    KEYPAD = "keypad_open"
    THANKS = "keypad_thanks"
    GAVE_UP = "number_given_up"


STOP = re.compile(
    r"\b(?:person|human|agent|someone|somebody|operator|representative|manager|supervisor)\b"
    r"|\b(?:skip|leave it|forget it|never ?mind|stop|don't have (?:it|the number)|don't (?:know|remember))\b", re.I)


class Capture:
    """One number, from first hearing to confirmed. Each method returns what to say next, or None when there is nothing to say."""

    def __init__(self, kind: Kind, fmt: Format, keypad: bool):
        self.kind, self.fmt, self._keypad = kind, fmt, keypad
        self.step, self.number = Step.CONFIRM, ""
        self.misses, self.exchanges, self._unclear, self._reminded, self.by = 0, 0, False, False, ""

    def _offer(self, heard: Heard | None, damaged: bool) -> Say:
        number = None if heard is None or heard.damaged or damaged else self.fmt.clean(self.kind, heard.digits)
        if number is None:
            return self._miss(Say.WRONG_LENGTH if heard and not heard.damaged and not damaged else Say.RETRY)
        self.step, self.number, self._unclear = Step.CONFIRM, number, False
        return Say.CHECK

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

    def start(self, heard: Heard | None) -> Say:
        return self._offer(heard, damaged=False)

    def turn(self, text: str, damaged=False) -> Say | None:
        """The caller spoke. damaged: some of their speech gave no words."""
        self.exchanges += 1
        if STOP.search(text) and self.step is not Step.DONE:
            return self.close()
        numbers = [h for h in find(text) if len(h.digits) >= 4 or h.damaged]
        said = max(numbers, key=lambda h: len(h.digits), default=None)
        if self.step is Step.RETRY:
            return self._offer(said, damaged)
        if self.step is Step.KEYPAD and not self._reminded:
            self._reminded = True
            return Say.KEYPAD
        if self.step is not Step.CONFIRM:
            return None
        if said:  # "no, it's 4 4 7 1": a correction, which uses up the spoken retry
            same = self.fmt.clean(self.kind, said.digits) == self.number and not said.damaged and not damaged
            if same and not NO.search(text):
                return self._accept("voice")
            if self.misses:
                return self._miss(Say.RETRY)
            self.misses = 1
            return self._offer(said, damaged)
        reply = answer(text)
        if reply and damaged:
            reply = None  # part of what they said was lost, and it may have been the part that mattered
        if reply:
            return self._accept("voice")
        if reply is None and not self._unclear:
            self._unclear = True
            return Say.YES_NO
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
        """The caller wants to stop, or the keypad failed."""
        self.step, self.number = Step.GAVE_UP, ""
        return Say.GAVE_UP
