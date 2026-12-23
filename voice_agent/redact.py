"""Removes OTPs, PINs, passwords, card and Aadhaar numbers before text reaches the LLM, storage or a log.

Works on a whole turn. Long numbers are judged by length, never by checksum, because one misheard digit breaks a checksum.
When in doubt it removes: a caller can repeat an order number, but nobody can take back a leaked OTP.
"""

import re

from voice_agent.numbers import Format, Kind, find

REMOVED = "[removed]"
CODE = (r"(?:o\W?t\W?p|one[\s-]time (?:password|code|pin)|(?:upi|atm|card|debit|credit|bank|secret)[\s-]*pin(?: ?code| number)?|m\W?pin|t\W?pin"
        r"|pin(?! ?code)(?: number)?|pass ?code|c\W?v\W?v|(?:verification|security|secret|login|access) (?:code|number))")
SECRET = re.compile(rf"\b{CODE}\b", re.I)
BEFORE_CODE = re.compile(rf"^\W*(?:is|was|as)?\s*(?:my|the|your|that)?\s*{CODE}\b", re.I)  # "482913 is my OTP"
POSTAL = re.compile(r"\b(?:pin ?code|postal code|zip code|area pin)\b", re.I)
LONG_SECRET = re.compile(r"\b(?:a+dh?a+r|adh?ar|aadhar|credit card|debit card|card)\b", re.I)
OTHER_NAME = re.compile(  # the number is named as something harmless, right before it
    r"\b(?:order|ticket|invoice|booking|bill|complaint|customer|account|reference)(?: id| no| number)?(?: is| was|:)?\W*$", re.I)
PASSWORD = re.compile(
    r"\bpass ?word\b(?:\s+(?!is\b|was\b)[\w']+){0,6}?\s*(?:is|was|:|=|-)\s*+"
    r"(?!(?:not|wrong|incorrect|expired|invalid|showing|being|now|still|also|the problem)\b)(?P<value>[^.!?\n]+)", re.I)


def _is_secret(text, h) -> bool:
    n, before, after = len(h.digits), text[: h.start], text[h.end :]
    phone = Format().clean(Kind.PHONE, h.digits) is not None
    if n == 20 and h.digits[:10] == h.digits[10:] and Format().clean(Kind.PHONE, h.digits[:10]):
        return False  # a phone number said twice
    if n >= 12:
        # "91" and ten digits can also be an Aadhaar number, so it stays only when it is clearly given as a phone number.
        said = re.search(r"(?:\+|\bplus|\b(?:phone|mobile|whats ?app|call|contact|landline|reach me)\b[^.]{0,40})\W*$", before, re.I)
        return not (phone and said and not LONG_SECRET.search(before))
    if n < 3 or OTHER_NAME.search(before):
        return False
    if BEFORE_CODE.match(after) and not POSTAL.match(after.lstrip(" ,.").removeprefix("is ").removeprefix("my ")):
        return True
    if SECRET.search(before):
        return not phone  # any other number after the word OTP or PIN, wherever it comes
    if POSTAL.search(" ".join(before.split()[-7:])) and n != 6:
        return True  # "pin code is 4521" is not a postal code
    return n >= 8 and LONG_SECRET.search(before) is not None and not phone


def redact(text: str) -> str:
    text = PASSWORD.sub(lambda m: m.group()[: m.start("value") - m.start()] + REMOVED, text)
    for h in reversed(find(text, loose=True)):
        if _is_secret(text, h):
            text = text[: h.start] + REMOVED + text[h.end :]
    return text
