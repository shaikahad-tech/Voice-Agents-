"""Thousands of generated sentences. Ordinary numbers must survive and be captured exactly; secrets must never survive."""

import random

from bench.texts import DIGITS, speak_digits
from voice_agent.numbers import Kind, wanted
from voice_agent.redact import redact

TAILS = ["", "", " please help", " can you check", " it has not come"]
ORDER = ["my order number is {}", "the order ID is {}", "it is order number {}", "where is my order number {}"]
PHONE = ["my phone number is {}", "you can call me on {}", "my mobile number is {}", "call me on {}"]
SHORT = ["the OTP is {}", "OTP {}", "{} is my OTP", "I got the OTP on my phone it is {}", "the OTP for my order is {}", "my PIN is {}",
         "the code they sent is {}", "my UPI pin is {}", "I received an OTP just now {}", "OTP came {}", "the one time password for the delivery is {}",
         "cvv is {}"]
LONG = ["my card number is {}", "card {}", "my aadhaar is {}", "{}", "the aadhaar number of my father is {}", "I will read the card {}"]


def digits(rng, n, first="123456789"):
    return rng.choice(first) + "".join(rng.choice("0123456789") for _ in range(n - 1))


def said(rng, d):
    return rng.choice([speak_digits(d, rng), d, " ".join(d), " ".join(DIGITS[int(c)] for c in d)])


def test_ordinary_numbers_survive_and_are_captured_exactly():
    rng = random.Random(8)
    for _ in range(4000):
        for forms, kind, d in ((ORDER, Kind.ORDER, digits(rng, rng.randint(4, 11))), (PHONE, Kind.PHONE, digits(rng, 10, "6789"))):
            text = rng.choice(forms).format(said(rng, d)) + rng.choice(TAILS)
            assert redact(text) == text
            assert [(k, h and h.digits) for k, h in wanted(text)] == [(kind, d)], text


def test_secrets_never_survive():
    rng = random.Random(9)
    for _ in range(6000):
        short = rng.choice(SHORT).format(said(rng, digits(rng, rng.choice([3, 4, 6, 6, 8]))))
        d = digits(rng, rng.choice([12, 16]), "2345678")
        groups = [d[i : i + 4] for i in range(0, len(d), 4)]
        long = rng.choice(LONG).format(rng.choice([said(rng, d), " okay ".join(groups), " then ".join(groups), " and after that ".join(groups)]))
        for text in (short, long):
            left = redact(text).replace("one time", "").split()
            assert not any(c.isdigit() for w in left for c in w) and not set(left) & {*DIGITS, "double", "triple"}, (text, redact(text))
