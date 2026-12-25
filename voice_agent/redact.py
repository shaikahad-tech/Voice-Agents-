"""Removes OTPs, PINs, passwords, card and Aadhaar numbers before text reaches the LLM, storage or a log.

It works on a whole turn, in this order:
1. Set aside numbers that are plainly harmless: a named order number, a phone number, a postal code, money, a date, a clock time.
   A restaurant and a hospital say a price and a closing time in every call, so a guard that takes those takes the business's own figures.
2. If the turn mentions an OTP, PIN or CVV, remove every other number in it. If it mentions a card or Aadhaar, do so from 8 digits in all.
3. Remove numbers said digit by digit unless the caller plainly said what they are, or the agent had just asked for one. The speech engine
   turns "OTP" and "PIN" into almost any word, so a list of what to remove can never be complete (decision 59).
4. Otherwise remove numbers said close together that come to 12 digits or more, counting a written amount on its own.

Length decides, never a checksum, because one misheard digit breaks a checksum. When in doubt it removes: a caller can repeat an order number,
but nobody can take back a leaked OTP.
"""

import re
from dataclasses import replace

from voice_agent.numbers import (
    DATE,
    IS_MY_PHONE,
    MONEY,
    REPEAT,
    SOUNDS_LIKE,
    TEENS,
    TENS,
    UNITS,
    WITH_NUMBER,
    Format,
    Heard,
    Kind,
    find,
    spelled,
    words_in,
)

REMOVED = "[removed]"
# Each figure set aside as harmless stands in the text as its own private-use character while the rest of the turn is judged, so that the
# one put back at the end is the one that was taken out. A single shared mark made the last value fill the first gap when a later removal
# ate some of the marks: a caller's "6" came back as "12, 12" (decision 94).
HELD_FIRST = 0xE200
HELD = re.compile(f"[{chr(HELD_FIRST)}-{chr(HELD_FIRST + 0xFF)}]")
SECRET = re.compile(
    r"\b(?:o\W?t\W?p|one[\s-]time (?:password|code|pin)|m\W?pin|t\W?pin|pin(?! ?code)|pass ?code|pass ?word|c\W?v\W?v"
    r"|(?:upi|atm|card|debit|credit|bank|secret)[\s-]*pin(?: ?code)?|(?:verification|security|secret|three[\s-]digit|3[\s-]digit) number|back of (?:my|the) card)\b"
    + "|" + "".join(f"(?<!{w} )" for w in "error product model coupon promo country postal area zip pin bar std".split()) + r"\bcode\b", re.I)
LONG_SECRET = re.compile(r"\b(?:a+dh?a+r|adh?ar|aadhar|credit card|debit card|card)\b", re.I)
POSTAL = re.compile(r"(?<!upi )(?<!atm )(?<!card )(?<!bank )\b(?:pin ?code|postal code|zip code|area pin)(?: is| number)*\W*$", re.I)
ORDER_NAME = re.compile(
    r"\b(?:order|ticket|invoice|booking|bill|complaint|customer|account|reference)(?: id| no| number)(?: is| was|:)?\W*$", re.I)
PHONE_NAME = re.compile(r"(?:\+|\bplus|\b(?:phone|mobile|whats ?app|landline|contact|call me|reach me)(?: number| no)?(?: is| on| at)*)\W*$", re.I)
MENTION = re.compile(r"\b(?:order|ticket|invoice|booking|bill|complaint|account)(?: is| was)\W*$", re.I)  # weaker: "my order is 45771"
# "482913 came as OTP"
IS_SECRET = re.compile(rf"^\W*(?:(?:that|this|it|which)\b(?:'s| is| was)?|is|was|came|as)\b[^.]{{0,20}}?(?:{SECRET.pattern})", re.I)
# "the OTP for my order number is 482913", but not "the OTP did not come for order number 45771"
FOR_ORDER = re.compile(rf"(?:{SECRET.pattern})\s+(?:for|of|on|from|to)\b(?:(?!\bnot\b|n't)[^.,]){{0,40}}\bis\W*$", re.I)
ABOUT_ORDER = re.compile(r"\b(?:for|of|on|about) (?:(?:my|the|your|this|that) )?(?:order|ticket|booking|bill|complaint|account)(?: is| was)?\W*$", re.I)
PAYING = re.compile(r"\b(?:upi|g ?pay|google ?pay|phone ?pe|paytm|bhim|net ?banking|banking|bank|atm|card|wallet|log ?in)\b", re.I)  # here a "pin code" is a PIN
PIN_CODE = re.compile(r"\bpin ?code\b", re.I)
MIXED = re.compile(r"\b(?=\w*\d)(?=\w*[a-z])\w{4,}\b", re.I)  # tiger22
RUPEES = re.compile(r"^\W*(?:rupees?|rs|lakhs?|crores?|percent)\b", re.I)
PASSWORD = re.compile(
    r"\bpass ?word\b(?:\s+(?!(?:is|was|and|but|order|phone|number)\b)[\w']+){0,5}?\s*(?:is|was|:|=|-)\s*+"
    r"(?!(?:not|wrong|incorrect|expired|invalid|showing|being|still|also|the problem|now (?:not|working))\b)(?P<value>[^.!?\n]+)", re.I)
BARE_PASSWORD = re.compile(r"\bpass ?word\s+(?P<value>(?!(?:is|was|and|but|for|to|reset|not)\b)(?:[a-z]+ ?)?\d[^.!?\n]*)", re.I)
# What an order or phone number is called, with the ways the engine mishears "order" (seen in the number gates). It counts only right before
# the digits: in "my order audifi is 4829" the word that names the digits is the unknown one.
_ORDER = (r"(?:order|od[aeio]\w{0,5}|odd[aeio]\w{0,3}|otto|odd a|p?od?der|odor|theodor\w*|ticket|invoice|booking|bill|complaint|customer|consumer|account|reference|docket|registration|tracking"
          r"|model|serial|flat|house|door|room|plot|floor|building|error|part|vehicle|car|bike|toll|version|warranty|policy|licen[cs]e)")
_LINK = r"(?:\W+(?:is|was|it's|its|are|as|sir|madam|actually|here|the|a|and|number|no|id|iv|code|(?!t?p\b)[a-z]{1,2}))*\W*$"
NAMED = re.compile(
    rf"(?:\b(?:{_ORDER}\W+(?:id\w*|iv|no|number|a number)|\w{{0,3}}doid|odid|(?:the|my|our|this|three|c) ?id|(?:my|the) number)"
    rf"|(?<!for )(?<!for my )(?<!for the )(?<!for your )(?<!for this )(?<!on my )(?<!of my )(?<!about my )\b{_ORDER}"
    r"|(?<!on my )(?<!on the )(?<!to my )(?<!in my )(?<!from my )\b(?:phone|mobile|whats ?app|landline|contact)|\b(?:call(?:ing)?|reach|contact) me(?: on| at)?|\bcall(?: on)?"
    rf"|\b(?:pin ?code|postal code|zip code|area pin)|\bcard ending(?: in| with)?|\btesting){_LINK}", re.I)
# "my order number which I got yesterday from your shop is 4829"
# "the bank sent me the number", "it came on whatsapp": what arrives like that is an OTP, unless it is plainly called an order or phone number
ARRIVED = re.compile(r"\b(?:bank|sent|came|received|message|sms|text)\b", re.I)
CALLED = re.compile(rf"\b(?:{_ORDER}|phone|mobile|whats ?app|contact)\W+(?:id|no|number)\b|\b(?:call(?:ing)?|reach|contact) me\b", re.I)
NAMED_FAR = re.compile(rf"\b{_ORDER} (?:number|id|no)\b,? (?:which|that|from|for|on|given|written|printed|you)\b(?:\W+[\w']+){{0,10}}\W*$", re.I)
SPENT = re.compile(r"\b(?:paid|pay|paying|cost|costs|price|worth|spent|charged|bought (?:it |this )?for|bill of|amount(?: of| is)?)(?: (?:is|was|me|about|around|only|rupees|rs))*\W*$", re.I)
BESIDE = WITH_NUMBER | set("no not actually sorry correct right wrong its it's full whole again then said say saying number numbers digits digit i have got mean meant but and or".split())
_TENS = r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[ -](?:one|two|three|four|five|six|seven|eight|nine))?"
PAIRS = re.compile(rf"\b{_TENS}(?:\W+(?:{_TENS}|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen))+\b", re.I)  # 48 29
NEAR = 5  # words between two pieces that may still be one number
# A figure written with its thousands separators is an amount, and no group of a card or Aadhaar number is ever written that way. Four of
# them inside five words -- the hospital's own "twin sharing 3,500, a single room 5,500, and intensive care 9,000" -- came to twelve digits
# together and lost three of the four figures, on the agent's own path, which call.py speaks to the caller (decision 94).
AMOUNT = re.compile(r"\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+")
# A time of day, and a range of them. Every closing time and every visiting hour is spoken like this: "eleven at night", "eleven to twelve",
# "open seven to eleven", "five to seven". An hour is one to twelve, so a run of them holds too few digits to be a card or an Aadhaar number,
# and a turn that mentions a secret is never let through here (see _harmless).
_HOUR = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|0?[1-9]|1[0-2])"
_JOIN = r"(?:to|till|until|and|or|past|through)"
_DAY_PART = r"(?:o'? ?clock|a\.? ?m\.?|p\.? ?m\.?|in the (?:morning|afternoon|evening|night)|at (?:night|noon|midday)|tonight|noon|midnight|hours)"
MINUTE = re.compile(r"\b(?:thirty|fifteen|forty[ -]?five)\b", re.I)  # the minutes of a clock reading, which only ever follow the hour
CLOCK = re.compile(rf"^\W*{_HOUR}\b(?:\W*(?:{_JOIN}\b)?\W*(?:{_HOUR}|thirty|fifteen|forty five)\b)?\W*$", re.I)  # the digits themselves are hours
CLOCK_AFTER = re.compile(rf"^\W*(?:{_DAY_PART}\b|{_JOIN}\b\W*{_HOUR}\b(?!\W*(?:{_HOUR}|zero|oh|double|triple)\b))", re.I)
CLOCK_BEFORE = re.compile(
    r"\b(?:open|opens|opening|close[sd]?|closing|timings?|hours|shift|slot|visiting|lunch|dinner|breakfast|kitchen|canteen|pharmacy|lab"
    r"|opd|billing|counter|reception|desk|window|between|from|after|before|serve|serves|serving|till|until)\b(?:\W+[a-z']+){0,4}\W*$", re.I)
# "the audifi is eleven to twelve": a word nobody knows, right before the digits, names them, and the engine turns OTP and PIN into any word
# (decision 59). A range alone does not make that a time.
NAMED_BY_UNKNOWN = re.compile(
    r"\b(?!(?:the|my|our|your|a|an|is|was|it|this|that|and|or|at|on|in|from|to|till|until|between|number|no|id|sir|madam|actually|so|then)\b)"
    r"[a-z]{2,}(?:\W+(?:id|number|no))?\W+(?:is|was|are)\W*$", re.I)
_JOINS = set(_JOIN.strip("(?:)").split("|"))


def _digit_word(w: str) -> bool:
    return bool(w[:1].isdigit()) or w in UNITS or w in TEENS or w in TENS or w in REPEAT


def _clock(before, piece, after) -> bool:
    """A time of day, or a range of them, with no other digits crowding it: in "four nine to one" the time is part of a number
    (numbers.hours_apart reads a slot with the same care)."""
    if not CLOCK.match(piece):
        return False
    said, rest = words_in(before), words_in(after)
    pair = len(said) >= 2 and said[-1] in _JOINS and CLOCK.match(said[-2]) is not None  # the other half of "eleven to eleven"
    if said and _digit_word(said[-1]) and not pair:
        return False  # digits stand right before this one, so they may all be one number
    if pair and len(said) >= 3 and _digit_word(said[-3]):
        return False  # and before that half too
    after_time = CLOCK_AFTER.match(after)
    if after_time and (nxt := words_in(after[after_time.end() :])) and _digit_word(nxt[0]):
        after_time = None  # the digits run on past the time
    if rest and _digit_word(rest[0]) and not after_time:
        return False
    head = re.sub(rf"(?:\W+|\b{_HOUR}\b|\b{_JOIN}\b)+$", "", before, flags=re.I)  # the words before the time itself
    # The business's own opening words: "we are open", "visiting hours are", "between". They count against the head as well, because the
    # four-word window is measured to the end of what was said, and a list of times fills it with its own digits: "the visiting slots are
    # 9 to 12, 12 to 3, and 3 to 6" lost two of its slots that way (decision 94).
    if CLOCK_BEFORE.search(before) or CLOCK_BEFORE.search(head + " "):
        return True
    if not (after_time or pair) or NAMED_BY_UNKNOWN.search(head + " "):
        return False
    return _said_as_a_time(piece)


def _said_as_a_time(piece: str) -> bool:
    """Two hours run together with nothing joining them -- "it is eleven twelve at night" -- is how four digits are handed over as hour
    words (decision 93), and away from a business's own opening words no business needs that shape: a business says "eleven to twelve",
    or an hour and its minutes, or one hour with the part of day, or stammers the same hour twice.

    Measured over 93,312 hour-shaped sentences: the run-together shape carried 9 distinct four-digit values before and carries 3 after,
    all three a repeated hour ("eleven eleven at night"), which is kept because a stammer reads the same way. It costs nothing -- the 52
    caller sentences the change of decision 92 recovered all still keep, none of the project's 39,774 is newly hidden, and no assertion
    in the suite breaks. The nine readings of a quarter or half hour ("it is ten thirty tonight") are what MINUTE keeps: the Acceptor's
    own narrowing closed those nine and nothing else, since every two-hour value is reachable through a range as well (decision 94)."""
    if len("".join(h.digits for h in find(piece, loose=True))) < 4:
        return True  # one hour: too few digits to be a secret
    if MINUTE.search(piece):
        return True  # a clock reading: "it is ten thirty tonight", "eleven forty five at night"
    if re.search(rf"\b{_JOIN}\b", piece, re.I):
        return True  # a range: "eleven to twelve at night"
    words = words_in(piece)
    return len(words) == 2 and words[0] == words[1]  # a stammered hour: "eleven ... eleven at night"


def _core(piece: str, n: int) -> tuple[str, int]:
    """The run without the words at its ends that merely sound like a digit, and how many digits it then holds. "it two fifty", "two fifty for
    the thali", "eleven at" -- an edge word like that is a word, not a digit. Decision 33 counts it, which finds a damaged number but makes an
    ordinary price or time look like a long number nobody named. A sound-alike between two digits still counts."""
    words = words_in(piece)
    while len(words) > 1 and words[0] in SOUNDS_LIKE and words[0] not in UNITS and words[1] not in REPEAT:
        words, n = words[1:], n - 1
    while len(words) > 1 and words[-1] in SOUNDS_LIKE and words[-1] not in UNITS and words[-2] not in REPEAT:
        words, n = words[:-1], n - 1
    return " ".join(words), n


def _mentions_secret(text) -> bool:
    return bool(SECRET.search(text) or PIN_CODE.search(text) and PAYING.search(text))


def _harmless(text, h, risky) -> bool:
    before, after, n = text[: h.start], text[h.end :], len(h.digits)
    clean = lambda d: Format().clean(Kind.PHONE, d) is not None  # noqa: E731
    if n == 20 and h.digits[:10] == h.digits[10:] and clean(h.digits[:10]):
        return not risky  # a phone number said twice
    if clean(h.digits) and n < 12 and re.search(r"\b(?:on|to|from|at)\W*$", before, re.I):
        return True  # "I am not getting the OTP on 98450 12345"
    if clean(h.digits):
        # "91" and ten digits can also be an Aadhaar number, so it must be named as a phone number, and the turn must mention no secret.
        return PHONE_NAME.search(before) is not None and not risky if n == 12 else not risky or PHONE_NAME.search(before) is not None
    if spelled(text[h.start : h.end]) >= 4 and MONEY.match(after) and not (ORDER_NAME.search(before) or MENTION.search(before)):
        return False  # nobody says a price digit by digit: "four eight two nine one three 500 rupees"
    if IS_SECRET.match(after) or FOR_ORDER.search(before) or risky and SECRET.search(" ".join(before.split()[-3:])):
        return False
    named = n < 12 and not ABOUT_ORDER.search(before) and (ORDER_NAME.search(before) or MENTION.search(before) and not SECRET.search(before))
    piece, said_apart = text[h.start : h.end], spelled(text[h.start : h.end])
    # A clock time and a price are what a restaurant and a hospital say all day. Both are set aside only when the turn mentions no secret at all,
    # and only when the digits were not said one at a time, which is how an ID or an OTP is given.
    arrived = ARRIVED.search(before) and not CALLED.search(before)  # what the bank sent is an OTP, whatever shape it has (decision 40)
    ordinary = not risky and not arrived and said_apart < 3 and (_clock(before, piece, after) or SPENT.search(before) is not None)
    return bool(named or ordinary or n == 6 and POSTAL.search(before) and not PAYING.search(text) or not risky and said_apart < 3 and DATE.fullmatch(h.digits)  # an OTP can look like a date: 871909 is 8 7 1909
                or (RUPEES if risky else MONEY).match(after))


def _together(text, runs) -> list[list[Heard]]:
    """Runs with only a few words between them: one long number read out in groups. A written amount stands alone, whatever is said
    beside it."""
    out, amount = [], False
    for h in runs:
        written = AMOUNT.fullmatch(text[h.start : h.end].strip()) is not None
        gap = text[out[-1][-1].end : h.start] if out else ""
        if out and not written and not amount and len(gap.split()) <= NEAR and not HELD.search(gap):
            out[-1].append(h)
        else:
            out.append([h])
        amount = written
    return out


def _loose_runs(text: str) -> list[Heard]:
    """Every run that must be judged, none of them crossing a figure already set aside. What stands on either side of a kept figure belongs
    to it: in "9 to [12, 12] to 3, and [3] to [6]" the lone 9 and 3 are the ends of the slots, not one number (decision 94)."""
    out, start = [], 0
    for m in [*HELD.finditer(text), None]:
        stop = m.start() if m else len(text)
        out += [replace(h, start=h.start + start, end=h.end + start) for h in find(text[start:stop], loose=True)]
        start = m.end() if m else stop
    return out


def _unnamed(text, start, end, digits, beside=WITH_NUMBER) -> bool:
    """Digits with other words around them that do not say what they are."""
    before, after = text[:start], text[end:]
    # Digits handed over by a word nobody knows, or that arrived in a message, are counted exactly as they were heard: there the phantom
    # digit of an edge sound-alike is the safe mistake.
    guarded = NAMED_BY_UNKNOWN.search(before) or ARRIVED.search(before) and not CALLED.search(before)
    piece, n = (text[start:end], len(digits)) if guarded else _core(text[start:end], len(digits))
    apart = spelled(piece) >= 3
    if not 3 <= n <= 11 or not apart and (n < 4 or DATE.fullmatch(digits) or n == 4 and digits[:2] in ("19", "20")):
        return False
    if len(digits) <= 3 and re.match(r"\W*times?\b", after, re.I):
        return False  # "I restarted it two three times"
    arrived = ARRIVED.search(before) and not CALLED.search(before) and n < 10
    if not arrived and NAMED.search(before) or NAMED_FAR.search(before) or IS_MY_PHONE.match(after) or re.match(r"\W*(?:is|that's|that is) my (?:order|ticket|bill|complaint)", after, re.I):
        return False
    if not apart and (SPENT.search(before) or re.match(r"\W*(?:rupees?|rs|percent|mbps|days?|years?|months?|hours?|minutes?|pieces?|degrees?|kg|km|litres?)\b", after, re.I)):
        return False
    return not set(words_in(before + " " + after)) <= beside


def redact(text: str, asked=False, agent=False) -> str:
    """agent: these are the agent's own words, where "one one two" and a number being read back are meant. asked: the agent has just asked for an order or phone number, so bare digits are the answer."""
    text = HELD.sub("", text)  # one of our own marks, arriving in the text, would be handed back as somebody else's figure
    secret = _mentions_secret(text)
    risky = secret or LONG_SECRET.search(text) is not None
    for pattern in (PASSWORD, BARE_PASSWORD):
        text = pattern.sub(lambda m: m.group()[: m.start("value") - m.start()] + REMOVED, text)
    if re.search(r"\bpass ?word\b", text, re.I):
        text = MIXED.sub(REMOVED, text)
    kept = {}
    for h in reversed(find(text, soft=False)):  # sound-alikes would join two harmless numbers into one odd one
        if _harmless(text, h, risky) and len(kept) <= 0xFF:
            mark = chr(HELD_FIRST + len(kept))
            kept[mark] = text[h.start : h.end]
            text = text[: h.start] + mark + text[h.end :]
    runs = _loose_runs(text)
    total = sum(len(h.digits) for h in runs)
    if secret and total >= 3 or LONG_SECRET.search(text) and total >= 8:
        gone = runs
    else:
        gone = [h for g in _together(text, runs) if sum(len(x.digits) for x in g) >= 12 for h in g]
        beside = BESIDE if asked else WITH_NUMBER  # asked: "no, it's 4 5 7" is an answer, but "the audifi is 4 5 7" still is not
        gone += [h for h in runs if not agent and h not in gone and _unnamed(text, h.start, h.end, h.digits, beside)]
    for h in sorted(gone, key=lambda h: -h.start):
        text = text[: h.start] + REMOVED + text[h.end :]
    if not asked and not agent:
        text = PAIRS.sub(lambda m: REMOVED if _unnamed(text, m.start(), m.end(), "0" * 2 * len(re.findall(r"(?:^|\W)(?:\w+(?:ty|teen)|ten|eleven|twelve)", m[0]))) else m[0], text)
    text = re.sub(r"\[removed\](?:\W+\[removed\])+", REMOVED, text)
    return HELD.sub(lambda m: kept[m.group()], text)
