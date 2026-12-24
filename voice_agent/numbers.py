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
FILLER = {"uh", "um", "umm", "hmm", "ah", "er", "dash", "hyphen", "space", "plus"}
HINDI = {"ek": "1", "do": "2", "teen": "3", "char": "4", "chaar": "4", "paanch": "5", "panch": "5", "chhe": "6", "chhah": "6", "che": "6",
         "saat": "7", "aath": "8", "nau": "9", "shunya": "0"}
BETWEEN = {*"and then okay ok yes haan ji right next hundred thousand lakh is".split()}  # said between groups of a long number
WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|[0-9]+", re.I)  # not \\d, which also matches digits of other scripts
SAY = list(UNITS)[:10]

MONEY = re.compile(r"^\W*(?:rupees?|rs|lakhs?|crores?|thousand|hundred|percent|days?|years?|months?|minutes?|hours?|am|pm|mbps|degrees?)\b", re.I)
MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
WHEN = re.compile(rf"\b(?:{MONTHS}|in|since|on|at|from|by|around|till|until|before|after|between|year|time)\W*$", re.I)  # a year or a time follows
BEFORE_OTHER = re.compile(r"(?:₹|\b(?:paid|pay|costs?|charged|price|rs|rupees|pin ?code|postal code|date|on the|year|card ending)(?:\s+(?:is|was|number))*)\W*$", re.I)
PHONE = re.compile(r"\b(?:phone|mobile|whats ?app|call(?:ing)? me|contact|reach me)\b", re.I)
ORDER = re.compile(r"\b(?:order|booking|ticket|invoice|complaint|customer|consumer|account|reference|docket|registration)\b", re.I)
NO = re.compile(r"\b(?:no|nope|nah|nahi|nahin|wrong|incorrect|not|galat|never|\w+n't)\b", re.I)
YES = {*"yes yeah yep yup ya haan han haa correct right exactly perfect sahi".split()}  # not "okay": people say it while they think
# Words that may stand beside a yes. Anything else, such as "but", "think" or a digit, makes the reply unclear, never a yes.
WITH_YES = YES | {
    *"that's thats that is it's its it this the number my all please thank thanks you".split(),
    *"sir madam ma'am ji hai absolutely sure fine good okay ok only".split()}


@dataclass(frozen=True)
class Heard:
    digits: str
    start: int
    end: int
    damaged: bool = False  # part of it was plainly lost, such as "double" with no digit after it


def find(text: str, soft=True, loose=False) -> list[Heard]:
    """Every spoken or written number, in order. soft: whether words that sound like digits may count.

    loose is for finding what must be hidden, where taking too much is the safe mistake: sound-alikes count at the edges, Hindi digits
    count, and a word like "okay" or "hundred" does not end a number.
    """
    words = [(m.start(), m.end(), m.group().lower()) for m in WORD.finditer(text)]
    word = lambda k: words[k][2] if k < len(words) else ""  # noqa: E731
    units = UNITS | HINDI if loose else UNITS
    solid = lambda w: w[:1].isdigit() or w in units or w in TEENS or w in TENS or w in REPEAT  # noqa: E731
    alike = SOUNDS_LIKE if soft or loose else {}
    filler = FILLER | BETWEEN if loose else FILLER
    only_digits = any(solid(w) for *_, w in words) and all(solid(w) or w in SOUNDS_LIKE or w in FILLER for *_, w in words)

    def leads_to_digit(k):
        while word(k) in alike:
            k += 1
        return solid(word(k))

    def goes_on(k):
        """A run of soft words counts only if a real digit or the end of the text follows it."""
        while word(k) in SOUNDS_LIKE or word(k) in filler:
            k += 1
        return k == len(words) or solid(word(k))

    out, i = [], 0
    while i < len(words):
        if not solid(word(i)) and not (word(i) in alike and (only_digits or loose and leads_to_digit(i))):
            i += 1
            continue
        digits, damaged, j, last = "", False, i, i
        while j < len(words):
            w, nxt = word(j), word(j + 1)
            if w[:1].isdigit():
                digits += w
            elif w in REPEAT:
                d = nxt if nxt[:1].isdigit() else units.get(nxt) or alike.get(nxt)
                if d:
                    digits += d[0] * REPEAT[w] + d[1:]
                    j += 1
                else:
                    damaged = True
            elif w in units:
                digits += units[w]
            elif w in TEENS:
                digits += TEENS[w]
            elif w in TENS:
                follows = nxt in UNITS and UNITS[nxt] != "0"
                digits += TENS[w] + (UNITS[nxt] if follows else "0")
                j += follows
            elif w in alike and (loose or (digits or only_digits) and goes_on(j + 1)):
                digits += alike[w]
            elif w in filler and digits and goes_on(j + 1) and j + 1 < len(words):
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


DATE = re.compile(r"(?:0?[1-9]|[12]\d|3[01])(?:0?[1-9]|1[0-2])(?:19|20)\d\d")  # 15 12 2025, said or written without a word between
NAMES_NUMBER = re.compile(
    r"\b(?:order|\w{0,2}odd?[eo]r|booking|ticket|invoice|complaint|customer|consumer|account|reference|docket|registration|phone|mobile|contact)(?: ?id| no| number| num)\b", re.I)


CALL_ME_ON = re.compile(r"\b(?:call|reach|contact) me (?:on|at)\b", re.I)
GIVES_NUMBER = re.compile(
    rf"(?:{NAMES_NUMBER.pattern}|\b(?:call|reach) me)(?:\W+(?!card|aadha?ar|adhar|otp|pin|password|cvv)[\w']+){{0,3}}\W*\[removed\]", re.I)


def counted(text: str, keep=(), every=True) -> str:
    """How many digits each number had, not the digits, unless they are in keep. An attempt that the caller rejected is nobody's number.

    every=False leaves prices and dates alone: only three or more digits said one by one go, Hindi ones too.
    """
    one_by_one = lambda h: sum(w in UNITS or w in HINDI or w in REPEAT or len(w) == 1 and w.isdigit() for w in words_in(text[h.start : h.end]))  # noqa: E731
    runs = [h for h in find(text, loose=True) if len(h.digits) >= 3 and one_by_one(h) >= min(3, len(h.digits) - 1)]
    if every:
        runs += [h for h in find(text) if len(h.digits) > 1 and all(h.end <= r.start or h.start >= r.end for r in runs)]
    for h in sorted(runs, key=lambda h: -h.start):
        if h.digits not in keep:
            text = f"{text[: h.start]}[{len(h.digits)} digits]{text[h.end :]}"
    return text


IT_IS = re.compile(rf"\b(?:it'?s|it is|its|this is|this's|that'?s|that is)(?: actually| really)?(?: my| the| an?| our)? ({NAMES_NUMBER.pattern}|(?:phone|mobile)\b)", re.I)
IS_NOT = re.compile(rf"\bnot (?:my |the |an? |our )?(?:{NAMES_NUMBER.pattern}|(?:phone|mobile)\b)", re.I)


def named_kind(text: str) -> Kind | None:
    """The kind the caller says that the number is: "it's my order number", "no, my order number is". Only mentioning an order says nothing."""
    text = IS_NOT.sub(" ", text)
    found = [m[1] for m in IT_IS.finditer(text)] or NO.search(text) and [m.group() for m in NAMES_NUMBER.finditer(text)] or []
    kinds = {Kind.PHONE if PHONE.search(m) else Kind.ORDER for m in found}
    return kinds.pop() if len(kinds) == 1 else None


def guessed(kind: Kind, text: str) -> bool:
    """Known only by its look: the caller never said this kind. The name may have been misheard, and a digit lost or added."""
    return not (PHONE.search(text) if kind is Kind.PHONE else ORDER.search(text) or NAMES_NUMBER.search(text))


_HOUR = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|1[0-2]|[1-9])"
_ABOUT_TIME = re.compile(r"\b(?:visit|slot|timings?|today|tomorrow|morning|afternoon|evening|come|coming|send|technician|o'?clock|you (?:people )?said|free|suits?|monday|tuesday"
                         r"|wednesday|thursday|friday|saturday|sunday)\b", re.I)
_NOT_HOURS = re.compile(r"\b(?:number|card|code|pin|otp|password|back|account|bank|message|sms)\b", re.I)
_HOURS = re.compile(rf"(?<!\w )\b({_HOUR}) to ({_HOUR})\b(?!\W+(?:{_HOUR}|zero|oh|double|triple|\d))|\b({_HOUR}) to ({_HOUR})\b(?!\W+(?:{_HOUR}|zero|oh|double|triple|\d))", re.I)


_ONLY_HOURS = re.compile(  # nothing but the slot: "yes, that three to six only", "9 to 12 is fine"
    rf"^\W*(?:(?:(?:yes|yeah|haan|ok|okay|so|please|the|that|then|sir|madam)\W+)+{_HOUR} to {_HOUR}\W+(?:only|then)|{_HOUR} to {_HOUR}\W+(?:if possible|is (?:fine|okay|good)))"
    r"(?:\W+(?:please|yes|sir|madam|okay|ok))*\W*$", re.I)
_AWAY = re.compile(rf"\b(?:sleep|work|office|busy|free|home)(?: \w+)? (?:till|until|after|before) {_HOUR}\b", re.I)  # "I sleep till three"


def hours_apart(text: str) -> str:
    """"Nine to twelve" is a time, not the digits 9 2 12. Not after another digit, nor before one: "four nine to one" stays a number."""
    def fix(m):
        before = words_in(text[: m.start()])[-1:]
        a, b = m[1] or m[3], m[2] or m[4]
        return m[0] if before and (before[0] in UNITS or before[0] in REPEAT or before[0].isdigit()) else f"{a} till {b}"

    if NAMES_NUMBER.search(text) or PHONE.search(text) or _NOT_HOURS.search(text) or re.search(rf"\bis {_HOUR} to {_HOUR}\b", text, re.I):
        return text  # "the audifi today is four to nine": a misheard name, and perhaps a code
    if not (_ABOUT_TIME.search(text) or any(_ONLY_HOURS.match(p) for p in re.split(r"[.!?]\s*", text)) or _AWAY.search(text)):
        return text
    fixed = _HOURS.sub(fix, text)
    left = re.sub(rf"\b{_HOUR} till {_HOUR}\b", " ", fixed, flags=re.I)
    left = _AWAY.sub(" ", left, count=1)
    return text if re.search(rf"\b(?:{_HOUR}|zero|oh|double|triple|\d+)\b", left, re.I) else fixed  # other digits beside it: perhaps one long number


def _something_else(text: str, h: Heard, kind: Kind) -> bool:
    """A number that is plainly not the one being checked."""
    before = text[: h.start]
    near = " ".join(before.split()[-5:])
    other_kind = NAMES_NUMBER.search(near) and (PHONE.search(near) is not None) is not (kind is Kind.PHONE)
    return bool(MONEY.match(text[h.end :]) or BEFORE_OTHER.search(before) or DATE.fullmatch(h.digits) or other_kind)


def without_numbers(text: str) -> str:
    """The sentence with anything that may be part of the number taken out."""
    named = NAMES_NUMBER.search(text)
    for h in reversed(find(text)):
        if len(h.digits) > 2 or (named and h.start > named.start()):
            text = text[: h.start] + text[h.end :]
    return " ".join(text.replace("[removed]", " ").split())


OTHER_ID = re.compile(  # spelled out too, but never an order number
    r"\b(?:model|serial|flat|house|door|room|plot|floor|building|error|card|part|vehicle|car|bike|toll|version|testing"
    r"|warranty|policy|gst|pan|licen[cs]e|passport)\b|\bcall$", re.I)


def spelled(piece: str) -> int:
    """How many digits were said one at a time. People spell out an ID that way, but not a price, a year or a flat number."""
    words = words_in(piece)
    alone = [w in UNITS or w in SOUNDS_LIKE or len(w) == 1 and w.isdigit() for w in words]
    return sum(ok * REPEAT.get(before, 1) for ok, before in zip(alone, ["", *words], strict=False))


def may_hold_number(text: str) -> bool:
    """Worth a moment's wait for more digits."""
    return NAMES_NUMBER.search(text) is not None or any(len(h.digits) > 1 or h.damaged for h in find(text))


def wanted(text: str, damaged=False) -> list[tuple[Kind, Heard | None]]:
    """The order and phone numbers a caller has just given (decisions 29 and 32). None instead of a number: named, but not usable."""
    out = []
    # Sound-alikes count only once the caller is known to be giving a number: "open from nine to five thirty" is not one.
    named_somewhere = NAMES_NUMBER.search(text) or CALL_ME_ON.search(text)
    runs = find(text, soft=bool(named_somewhere))
    if any(MONEY.match(text[h.end :]) for h in runs):  # "457712 for 2400 rupees": here "for" is only a word
        runs = find(text, soft=False)
    last = 0
    for h in runs:
        before, after = text[: h.start], text[h.end :]
        near = " ".join(text[last : h.start].split()[-8:])  # a name counts for the first number after it, not for later ones
        last = h.end
        phone, order = PHONE.search(near), ORDER.search(near)
        named = NAMES_NUMBER.search(near) or len(h.digits) > 4 and CALL_ME_ON.search(near)
        looks_phone = Format().clean(Kind.PHONE, h.digits) is not None
        when = WHEN.search(before) and len(h.digits) < 10 or DATE.fullmatch(h.digits)
        if MONEY.match(after) or BEFORE_OTHER.search(before) or when and not named:
            continue
        unnamed = not (named or order or phone or looks_phone)
        if out and out[-1][1] and unnamed and len(h.digits) >= 3 and len(text[out[-1][1].end : h.start].split()) <= 5:
            out[-1] = (out[-1][0], None)  # more of the same number, heard apart
            continue
        alone = set(words_in(text[: h.start] + " " + after)) <= WITH_NUMBER
        apart = spelled(text[h.start : h.end])
        if alone and apart == 3:  # "zero nine seven" as a whole answer: most of a longer number was missed
            out.append((Kind.ORDER, None))
            continue
        spelled_id = apart >= 4 and not OTHER_ID.search(near)
        if not (named or order or looks_phone or alone or spelled_id) or not named and len(h.digits) < 4 and not (h.damaged and order):
            continue
        # "call me about my order on 98450 12345": the order is only mentioned, and the number is a phone number.
        by_name = phone and (not order or phone.end() > order.end()) or IS_MY_PHONE.match(after)
        by_look = looks_phone and (phone or not order) and not NAMES_NUMBER.search(near)
        kind = Kind.PHONE if by_name or by_look else Kind.ORDER
        out.append((kind, None if damaged else h))
    if len(out) > 1 and len(ORDER.findall(text)) + len(PHONE.findall(text)) < len(out):
        out = [(out[0][0], None)]  # one number heard in pieces, so none of the pieces can be it
    # Misheard with too many digits, a number looks like a card or Aadhaar number and is removed. Ask again; never ask for what was removed.
    hidden = GIVES_NUMBER.search(text)
    if not out and (hidden or damaged and NAMES_NUMBER.search(text)):
        named = (hidden or NAMES_NUMBER.search(text)).group()
        out.append((Kind.PHONE if PHONE.search(named) else Kind.ORDER, None))
    return out


TAKES_BACK = re.compile(
    r"^\W*(?:(?:oh|sorry|sir|madam|actually|yes)\W+)*(?:no\W+(?:no\W+)*(?:wait|sorry|that's|that is|it's|it is|the number)|wait\W+(?:no|that's|that is|it's|it is|the number))\b"
    r"(?:\W+(?:no|wait|sorry|sir|madam|is|was|a|the|number|please|that's|it's|not|wrong|right|correct|incorrect|mistake))*\W*$", re.I)  # "no wait, that's wrong"


def answer(text: str) -> bool | None:
    """Yes, no, or None when it is not clear. A doubtful yes is not a yes."""
    if NO.search(text):
        return False
    return True if YES & set(words_in(text)) and _agrees(text) else None


IS_MY_PHONE = re.compile(r"\W*(?:is|that's|that is) my (?:phone|mobile|contact|whats ?app)", re.I)
WITH_NUMBER = FILLER | {  # words that may stand beside a number given as a bare answer
    *"it's its it is the number my that's this yes yeah sure okay ok so sorry sir madam ma'am please one second and here only".split()}


def _agrees(text: str) -> bool:
    """Nothing but agreement, or nothing at all beside the number itself."""
    words = words_in(text)
    asks = "?" in text or words[:1] in (["is"], ["was"])  # "is that right?" is a question back
    if "correct" in words and not YES & set(words) - {"correct"}:  # alone it can be a request: "correct that please"
        if not re.fullmatch(r"\W*(?:(?:that's|thats|that is|it's|it is|this is|(?:the |my )?number is)\W+)?(?:absolutely )?correct(?:\W+(?:sir|madam|ma'am|thank you|thanks))*\W*",
                            text, re.I):
            return False
    return set(words) <= WITH_YES and not asks and not re.search(r"\bcorrect (?:it|this|that|the|my|number)\b", text, re.I)


def words_in(text):
    return [w.lower() for w in re.findall(r"[\w']+", text.replace("’", "'"))]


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

    def __init__(self, kind: Kind, fmt: Format, keypad: bool, guessed=False):
        self.kind, self.fmt, self._keypad, self.guessed = kind, fmt, keypad, guessed
        self.step, self.number = Step.CONFIRM, ""
        self.misses, self.exchanges, self._unclear, self._reminded, self.by = 0, 0, False, False, ""
        self._told = False  # the caller has corrected the guess. It is still read back, and they can still change it
        self._typed = False

    def _clean(self, digits: str) -> str | None:
        """What fits decides again for a guess: too long for a phone number, it was an order number. Shorter, a digit may be missing.
        A changed guess is always read back with its kind."""
        if self.guessed and not self._told:
            fits = Kind.PHONE if self.fmt.clean(Kind.PHONE, digits) else Kind.ORDER if len(digits) > 10 else self.kind
            if self.fmt.clean(fits, digits):
                self.kind = fits
        return self.fmt.clean(self.kind, digits)

    def _offer(self, heard: Heard | None, damaged: bool) -> Say:
        number = None if heard is None or heard.damaged or damaged else self._clean(heard.digits)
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
        if self._keypad and self.misses < 4:  # a typed number that was read back may be typed once more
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
        if self.step is Step.RETRY:
            return self._offer(max(numbers, key=lambda h: len(h.digits), default=None), damaged)
        if self.step is Step.KEYPAD and not self._reminded:
            self._reminded = True
            return Say.KEYPAD
        if self.step is not Step.CONFIRM:
            return None
        if self.guessed and (kind := named_kind(text)):
            same = all(not h.damaged and h.digits == self.number for h in numbers)
            if same or NO.search(text):  # "no, it's my order number", with or without a number
                changed, self.kind, self._told = kind is not self.kind, kind, True
                if changed and same:
                    return self._offer(Heard(self.number, 0, 0, False), damaged)
        other = [h for h in numbers if h.damaged or self.fmt.clean(self.kind, h.digits) != self.number]
        if other and all(_something_else(text, h, self.kind) for h in other):
            return self._unsure()  # "yes, and my pin code is 560034": ask about this number again, never swap it
        if other:  # "no, it's 4 4 7 1": a correction, which uses up the spoken retry
            if self.misses:
                return self._miss(Say.RETRY)
            self.misses = 1
            return self._offer(other[-1], damaged)
        if numbers and not NO.search(text):  # the same number again: a yes only if nothing else was said with it
            rest = text
            for h in reversed(numbers):
                rest = rest[: h.start] + " " + rest[h.end :]
            return self._accept("voice") if _agrees(rest) and not damaged else self._unsure()
        reply = answer(text)
        if reply and damaged:
            reply = None  # part of what they said was lost, and it may have been the part that mattered
        if reply:
            return self._accept("voice")
        return self._unsure() if reply is None else self._miss(Say.RETRY)

    def _unsure(self) -> Say:
        """Ask once more; a second unclear answer counts as a no."""
        if self._unclear:
            return self._miss(Say.RETRY)
        self._unclear = True
        return Say.YES_NO

    def _accept(self, by) -> None:
        self.step, self.by = Step.DONE, "keypad" if self._typed else by

    def keys(self, digits: str) -> bool:
        """Digits typed on the keypad. False means they cannot be right and the keypad stays open.
        Typed digits need no read-back, unless the kind is a guess: then the step is CONFIRM again."""
        number = self._clean(digits) if self.step is Step.KEYPAD else None
        if number is None:
            return False
        self.number, self._typed, self._unclear = number, True, False
        if self.guessed:
            self.step = Step.CONFIRM
        else:
            self._accept("keypad")
        return True

    def close(self) -> Say:
        """The caller wants to stop, or the keypad failed."""
        self.step, self.number = Step.GAVE_UP, ""
        return Say.GAVE_UP
