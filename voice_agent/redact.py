"""Removes OTPs, PINs, passwords, card and Aadhaar numbers before text reaches the LLM, storage or a log.

It works on a whole turn, in this order:
1. Set aside numbers that are plainly harmless: a named order number, a phone number, a postal code, money, a date.
2. If the turn mentions an OTP, PIN or CVV, remove every other number in it. If it mentions a card or Aadhaar, do so from 8 digits in all.
3. Otherwise remove numbers said close together that come to 12 digits or more.

Length decides, never a checksum, because one misheard digit breaks a checksum. When in doubt it removes: a caller can repeat an order number,
but nobody can take back a leaked OTP.
"""

import re

from voice_agent.numbers import DATE, MONEY, Format, Heard, Kind, find

REMOVED = "[removed]"
SECRET = re.compile(
    r"\b(?:o\W?t\W?p|one[\s-]time (?:password|code|pin)|m\W?pin|t\W?pin|pin(?! ?code)|pass ?code|pass ?word|c\W?v\W?v"
    r"|(?:upi|atm|card|debit|credit|bank|secret)[\s-]*pin(?: ?code)?)\b"
    + "|" + "".join(f"(?<!{w} )" for w in "error product model coupon promo country postal area zip pin bar std".split()) + r"\bcode\b", re.I)
LONG_SECRET = re.compile(r"\b(?:a+dh?a+r|adh?ar|aadhar|credit card|debit card|card)\b", re.I)
POSTAL = re.compile(r"(?<!upi )(?<!atm )(?<!card )(?<!bank )\b(?:pin ?code|postal code|zip code|area pin)(?: is| number)*\W*$", re.I)
ORDER_NAME = re.compile(
    r"\b(?:order|ticket|invoice|booking|bill|complaint|customer|account|reference)(?: id| no| number)(?: is| was|:)?\W*$", re.I)
PHONE_NAME = re.compile(r"(?:\+|\bplus|\b(?:phone|mobile|whats ?app|landline|contact|call me|reach me)(?: number| no)?(?: is| on| at)*)\W*$", re.I)
MENTION = re.compile(r"\b(?:order|ticket|invoice|booking|bill|complaint|account)(?: is| was)\W*$", re.I)  # weaker: "my order is 45771"
# "482913 came as OTP"
IS_SECRET = re.compile(rf"^\W*(?:(?:that|this|it|which)\b(?:'s| is| was)?|is|was|came|as)\b[^.]{{0,20}}?(?:{SECRET.pattern})", re.I)
RUPEES = re.compile(r"^\W*(?:rupees?|rs|lakhs?|crores?|percent)\b", re.I)
PASSWORD = re.compile(
    r"\bpass ?word\b(?:\s+(?!(?:is|was|and|but|order|phone|number)\b)[\w']+){0,5}?\s*(?:is|was|:|=|-)\s*+"
    r"(?!(?:not|wrong|incorrect|expired|invalid|showing|being|still|also|the problem|now (?:not|working))\b)(?P<value>[^.!?\n]+)", re.I)
BARE_PASSWORD = re.compile(r"\bpass ?word\s+(?P<value>(?!(?:is|was|and|but|for|to|reset|not)\b)(?:[a-z]+ ?)?\d[^.!?\n]*)", re.I)
NEAR = 5  # words between two pieces that may still be one number


def _harmless(text, h, risky) -> bool:
    before, after, n = text[: h.start], text[h.end :], len(h.digits)
    clean = lambda d: Format().clean(Kind.PHONE, d) is not None  # noqa: E731
    if n == 20 and h.digits[:10] == h.digits[10:] and clean(h.digits[:10]):
        return not risky  # a phone number said twice
    if clean(h.digits):
        # "91" and ten digits can also be an Aadhaar number, so it must be named as a phone number, and the turn must mention no secret.
        return PHONE_NAME.search(before) is not None and not risky if n == 12 else not risky or PHONE_NAME.search(before) is not None
    if IS_SECRET.match(after):
        return False
    named = n < 12 and (ORDER_NAME.search(before) or MENTION.search(before) and not SECRET.search(before))
    return bool(named or n == 6 and POSTAL.search(before) or not risky and DATE.fullmatch(h.digits)  # an OTP can look like a date: 871909 is 8 7 1909
                or (RUPEES if risky else MONEY).match(after))


def _together(text, runs) -> list[list[Heard]]:
    """Runs with only a few words between them."""
    out = []
    for h in runs:
        if out and len(text[out[-1][-1].end : h.start].split()) <= NEAR and "\ue200" not in text[out[-1][-1].end : h.start]:
            out[-1].append(h)
        else:
            out.append([h])
    return out


def redact(text: str) -> str:
    risky = bool(SECRET.search(text) or LONG_SECRET.search(text))
    for pattern in (PASSWORD, BARE_PASSWORD):
        text = pattern.sub(lambda m: m.group()[: m.start("value") - m.start()] + REMOVED, text)
    kept = []
    for h in reversed(find(text, soft=False)):  # sound-alikes would join two harmless numbers into one odd one
        if _harmless(text, h, risky):
            kept.append(text[h.start : h.end])
            text = text[: h.start] + "\ue200" + text[h.end :]
    runs = find(text, loose=True)
    total = sum(len(h.digits) for h in runs)
    if SECRET.search(text) and total >= 3 or LONG_SECRET.search(text) and total >= 8:
        gone = runs
    else:
        gone = [h for g in _together(text, runs) if sum(len(x.digits) for x in g) >= 12 for h in g]
    for h in sorted(gone, key=lambda h: -h.start):
        text = text[: h.start] + REMOVED + text[h.end :]
    text = re.sub(r"\[removed\](?:\W+\[removed\])+", REMOVED, text)
    return re.sub("\ue200", lambda _: kept.pop(), text)
