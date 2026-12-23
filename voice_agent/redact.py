"""Removes OTPs, PINs, passwords, card and Aadhaar numbers before text reaches the LLM, storage or a log.

It works on a whole turn, in this order:
1. Set aside numbers that are plainly harmless: a named order number, a phone number, a postal code, money, a date.
2. If the turn mentions an OTP, PIN or CVV, remove every other number in it. If it mentions a card or Aadhaar, do so from 8 digits in all.
3. Remove numbers said digit by digit unless the caller plainly said what they are, or the agent had just asked for one. The speech engine
   turns "OTP" and "PIN" into almost any word, so a list of what to remove can never be complete (decision 59).
4. Otherwise remove numbers said close together that come to 12 digits or more.

Length decides, never a checksum, because one misheard digit breaks a checksum. When in doubt it removes: a caller can repeat an order number,
but nobody can take back a leaked OTP.
"""

import re

from voice_agent.numbers import DATE, IS_MY_PHONE, MONEY, OTHER_ID, WITH_NUMBER, Format, Heard, Kind, find, spelled, words_in

REMOVED = "[removed]"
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
ABOUT_ORDER = re.compile(r"\b(?:for|of|on|about) (?:my|the|your|this|that) (?:order|ticket|booking|bill|complaint|account)(?: is| was)?\W*$", re.I)
PAYING = re.compile(r"\b(?:upi|g ?pay|google ?pay|phone ?pe|paytm|bhim|net ?banking|banking|bank|atm|card|wallet|log ?in)\b", re.I)  # here a "pin code" is a PIN
PIN_CODE = re.compile(r"\bpin ?code\b", re.I)
MIXED = re.compile(r"\b(?=\w*\d)(?=\w*[a-z])\w{4,}\b", re.I)  # tiger22
RUPEES = re.compile(r"^\W*(?:rupees?|rs|lakhs?|crores?|percent)\b", re.I)
PASSWORD = re.compile(
    r"\bpass ?word\b(?:\s+(?!(?:is|was|and|but|order|phone|number)\b)[\w']+){0,5}?\s*(?:is|was|:|=|-)\s*+"
    r"(?!(?:not|wrong|incorrect|expired|invalid|showing|being|still|also|the problem|now (?:not|working))\b)(?P<value>[^.!?\n]+)", re.I)
BARE_PASSWORD = re.compile(r"\bpass ?word\s+(?P<value>(?!(?:is|was|and|but|for|to|reset|not)\b)(?:[a-z]+ ?)?\d[^.!?\n]*)", re.I)
# What an order number is called, with the ways the engine mishears "order" (seen in the number gates). Not "the code for my order is 4829".
NAMED = re.compile(
    r"\b(?:(?<!for my )(?<!for the )(?<!for your )(?<!for this )(?<!on my )(?<!of my )order|(?:order|od[aeio]\w{0,5}|odd a|p?od?der|odor|theodor\w*|ticket|invoice|booking|bill"
    r"|complaint|customer|consumer|account|reference|docket|registration)\W+(?:id\w*|iv|no|number|a number)|odoid|odid|id"
    r"|phone|mobile|whats ?app|landline|contact|call(?:ing)? me|call|reach me|pin ?code|postal code|zip code|area pin)\b", re.I)
NEAR = 5  # words between two pieces that may still be one number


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
    if IS_SECRET.match(after) or FOR_ORDER.search(before) or risky and SECRET.search(" ".join(before.split()[-3:])):
        return False
    named = n < 12 and not ABOUT_ORDER.search(before) and (ORDER_NAME.search(before) or MENTION.search(before) and not SECRET.search(before))
    return bool(named or n == 6 and POSTAL.search(before) and not PAYING.search(text) or not risky and DATE.fullmatch(h.digits)  # an OTP can look like a date: 871909 is 8 7 1909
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


def _unnamed(text, h) -> bool:
    """Digits said one at a time, with other words around them that do not say what they are."""
    if not (spelled(text[h.start : h.end]) >= 3 or len(h.digits) >= 5) or not 3 <= len(h.digits) <= 11:
        return False
    before, after = " ".join(text[: h.start].split()[-7:]), text[h.end :]
    if NAMED.search(before) or OTHER_ID.search(before) or IS_MY_PHONE.match(after) or re.match(r"\W*(?:is|that's|that is) my (?:order|ticket|bill|complaint)", after, re.I):
        return False
    return not set(words_in(text[: h.start] + " " + after)) <= WITH_NUMBER


def redact(text: str, asked=False) -> str:
    """asked: the agent has just asked for an order or phone number, so bare digits are the answer."""
    secret = _mentions_secret(text)
    risky = secret or LONG_SECRET.search(text) is not None
    for pattern in (PASSWORD, BARE_PASSWORD):
        text = pattern.sub(lambda m: m.group()[: m.start("value") - m.start()] + REMOVED, text)
    if re.search(r"\bpass ?word\b", text, re.I):
        text = MIXED.sub(REMOVED, text)
    kept = []
    for h in reversed(find(text, soft=False)):  # sound-alikes would join two harmless numbers into one odd one
        if _harmless(text, h, risky):
            kept.append(text[h.start : h.end])
            text = text[: h.start] + "\ue200" + text[h.end :]
    runs = find(text, loose=True)
    total = sum(len(h.digits) for h in runs)
    if secret and total >= 3 or LONG_SECRET.search(text) and total >= 8:
        gone = runs
    else:
        gone = [h for g in _together(text, runs) if sum(len(x.digits) for x in g) >= 12 for h in g]
        if not asked:
            gone += [h for h in runs if h not in gone and _unnamed(text, h)]
    for h in sorted(gone, key=lambda h: -h.start):
        text = text[: h.start] + REMOVED + text[h.end :]
    text = re.sub(r"\[removed\](?:\W+\[removed\])+", REMOVED, text)
    return re.sub("\ue200", lambda _: kept.pop(), text)
