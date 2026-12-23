"""Removes OTPs, PINs, passwords, card and Aadhaar numbers before text reaches the LLM, storage or a log.

Works on a whole turn. Long numbers are judged by length, never by checksum, because one misheard digit breaks a checksum.
When a number could be either a phone number or an Aadhaar number, it is removed.
"""

import re

from voice_agent.numbers import FILLER, SOUNDS_LIKE

REMOVED = "[removed]"
UNITS = "zero one two three four five six seven eight nine".split()
ONE_DIGIT = {*UNITS, "oh", "nought"}
TWO_DIGITS = {*"ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),
              *"twenty thirty forty fifty sixty seventy eighty ninety".split()}
REPEAT = {"double": 2, "triple": 3}

WORD = re.compile(r"[a-z]+|\d+", re.I)
CODE = (r"\b(?:o\W?t\W?p|one[\s-]time (?:password|code|pin)|(?:m|upi|atm|card)?[\s-]?pin(?: number)?|pass ?code|c\W?v\W?v"
        r"|(?:verification|security|secret) code)\b")
SECRET = re.compile(CODE, re.I)
PASSWORD = re.compile(
    r"\bpass ?word\b\s*(?:is|was|:|=|-)\s*+"
    r"(?!(?:not|wrong|incorrect|expired|invalid|showing|being|now|still|also|the problem)\b)(?P<value>[^.!?\n]+)", re.I)
POSTAL = re.compile(r"\b(?:pin ?code|postal code|zip code|area pin)\b", re.I)
LONG_SECRET = re.compile(r"\b(?:a+dh?a+r|adhar|aadhar|credit card|debit card|card number|card)\b", re.I)
PHONE = re.compile(r"\b(?:phone|mobile|whats ?app|call|contact|landline|reach me)\b", re.I)
OTHER_NUMBER = re.compile(r"\b(?:order|ticket|invoice|booking|phone|mobile|account|bill|complaint|rupees|amount)\b", re.I)
AFTER = re.compile(rf"^\W*(?:is|was|as)?\s*(?:my|the|your|that)?\s*(?:{CODE})", re.I)


def _goes_on(words, k):
    """Misheard digits and fillers count only when a real digit follows them."""
    while k < len(words) and (words[k][2] in SOUNDS_LIKE or words[k][2] in FILLER):
        k += 1
    return k < len(words) and (words[k][2].isdigit() or words[k][2] in ONE_DIGIT or words[k][2] in TWO_DIGITS or words[k][2] in REPEAT)


def _runs(text):
    """[(start, end, digits)] for each spoken or written number. digits uses '?' where the value is unclear."""
    words = [(m.start(), m.end(), m.group().lower()) for m in WORD.finditer(text)]
    runs, i = [], 0
    while i < len(words):
        start, digits, j, last = i, "", i, None
        while j < len(words):
            w = words[j][2]
            nxt = words[j + 1][2] if j + 1 < len(words) else ""
            if w.isdigit():
                digits += w
            elif w in ONE_DIGIT:
                digits += str(UNITS.index(w)) if w in UNITS else "0"
            elif w in TWO_DIGITS:
                digits += "??"
            elif w in REPEAT and (nxt in ONE_DIGIT or nxt.isdigit() or nxt in SOUNDS_LIKE):
                digits += "?" * (REPEAT[w] - 1)
            elif digits and (w in SOUNDS_LIKE or w in FILLER) and _goes_on(words, j + 1):
                digits += "?" if w in SOUNDS_LIKE else ""
                j += 1
                continue
            else:
                break
            last = j
            j += 1
        if last is None:
            i += 1
        else:
            runs.append((words[start][0], words[last][1], digits))
            i = last + 1
    return runs


def _secret(text, start, end, digits):
    n, before, after = len(digits), text[:start], text[end:]
    near = " ".join(before.split()[-7:])
    if n == 20 and digits[:10] == digits[10:] and digits[0] in "6789":
        return False  # a phone number said twice
    if n >= 12:
        plus = re.search(r"(?:\+|\bplus)\s*$", before) is not None
        phone = n == 12 and re.match(r"[9?][1?][6-9?]", digits) and (plus or (PHONE.search(near) and not LONG_SECRET.search(near)))
        return not phone
    if n >= 8 and LONG_SECRET.search(near) and not OTHER_NUMBER.search(near[LONG_SECRET.search(near).end():]):
        return True
    if n < 3:
        return False
    if n == 6 and POSTAL.search(near):
        return False
    said = list(SECRET.finditer(near))
    if said and not OTHER_NUMBER.search(near[said[-1].end():]):
        return True
    return AFTER.match(after) is not None and not re.match(r"^\W*(?:is|was)?\s*(?:my|the)?\s*pin ?code", after, re.I)


def redact(text: str) -> str:
    text = PASSWORD.sub(lambda m: m.group()[: m.start("value") - m.start()] + REMOVED, text)
    for start, end, digits in reversed(_runs(text)):
        if _secret(text, start, end, digits):
            text = text[:start] + REMOVED + text[end:]
    return text
