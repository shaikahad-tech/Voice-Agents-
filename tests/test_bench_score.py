import numpy as np
import pytest

from bench.audio import SR, add_noise, g711, speech_mask
from bench.score import dropped, errors, exact, normalise
from bench.texts import stt_texts, tts_texts


@pytest.mark.parametrize("heard,digits", [
    ("double seven", "77"), ("triple nine", "999"), ("four five double 7", "4577"), ("45, 77", "4577"),
    ("forty five seventy seven", "4577"), ("9845 012345", "9845012345"), ("oh nineteen", "019"),
    ("98-45", "9845"), ("BK4577", "bk4577"), ("twenty", "20"),
])
def test_spoken_numbers(heard, digits):
    assert "".join(normalise(heard)) == digits


def test_one_wrong_digit_fails():
    assert exact("order", "45771", "My order number is four five double seven one")
    assert not exact("order", "45771", "My order number is four five double seven two")
    assert not exact("order", "45771", "My order number is four five double seven one one")
    assert not exact("order", "45771", "My order number is for five double seven one")  # never repaired
    assert not exact("phone", "9845012345", "984501234")


def test_names_and_words():
    assert exact("name", "venkatesh iyer", "My name is Venkatesh Iyer.")
    assert not exact("name", "venkatesh iyer", "My name is Venkatesh Ayer.")
    assert errors("double seven", "7 7") == (0, 2)
    assert errors("hello there", "") == (2, 2)


def test_skipped_word_is_counted():
    assert dropped("Thank you, Mister Venkatesh.", "Thank you, mister.") == ["venkatesh"]
    assert dropped("Thank you, Mister Venkatesh.", "Thank you, mister Wenkatesh.") == []


def test_noise_level_and_phone_band():
    rng = np.random.default_rng(1)
    t = np.arange(SR * 2) / SR
    speech = (0.3 * np.sin(2 * np.pi * 300 * t) + 0.1 * np.sin(2 * np.pi * 6000 * t)).astype("float32")
    speech[: SR // 2] = 0
    mixed = add_noise(speech, rng.normal(0, 0.05, SR * 10).astype("float32"), 10, rng)
    active = speech_mask(speech)
    added = mixed - speech
    snr = 10 * np.log10(np.mean(speech[active] ** 2) / np.mean(added[active] ** 2))
    assert abs(snr - 10) < 0.5
    power = np.abs(np.fft.rfft(g711(speech))) ** 2
    hz = np.fft.rfftfreq(len(speech), 1 / SR)
    assert power[hz > 4100].sum() / power.sum() < 1e-3


def test_text_sets():
    texts = stt_texts()
    assert {k: sum(t["kind"] == k for t in texts) for k in ("order", "phone", "name", "general")} == dict.fromkeys(
        ("order", "phone", "name", "general"), 30)
    joined = " ".join(t["text"] for t in texts)
    assert "double" in joined and "triple" in joined
    for t in texts:  # the scorer must accept its own references
        assert exact(t["kind"], t["expect"], t["text"]), t
    assert len(tts_texts()) == 30 and any("Venkatesh" in t for t in tts_texts())
