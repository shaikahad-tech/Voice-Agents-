import asyncio
from types import SimpleNamespace

import numpy as np

from voice_agent.server import _spoken
from voice_agent.speech.pool import OUT_RATE
from voice_agent.speech.sound import GAP_S, Level, best_take, close_gaps, digits_heard, level, likeness, sentences


def test_fixed_lines_are_made_once_and_never_go_stale(tmp_path):
    made = []

    async def speak(text):
        made.append(text)
        yield text.encode() * 2  # whole samples

    async def main():
        pool, a, b = SimpleNamespace(speak=speak), SimpleNamespace(tts="x", voice="v1"), SimpleNamespace(tts="x", voice="v2")
        for speech, text in ((a, "hello"), (a, "hello"), (a, "hello there"), (b, "hello"), (b, "hello")):
            assert await _spoken(pool, text, speech, tmp_path / "spoken") == text.encode() * 2

    asyncio.run(main())
    assert made == ["hello", "hello there", "hello"] and len(list((tmp_path / "spoken").iterdir())) == 3


def test_long_silence_inside_a_line_is_shortened_and_words_are_untouched():
    word, quiet = np.full(4800, 9000, "int16"), lambda s: np.zeros(int(s * OUT_RATE), "int16")  # noqa: E731
    line = np.concatenate([quiet(0.03), word, quiet(1.9), word, quiet(0.3), word, quiet(0.2)])
    x = np.frombuffer(close_gaps(line.tobytes()), "int16")
    gaps = np.diff(np.flatnonzero(x)) / OUT_RATE
    assert np.count_nonzero(x) == 3 * len(word) and gaps.max() < GAP_S + 0.001 and sorted(gaps)[-2] > 0.299
    assert len(line) - len(x) == int(1.9 * OUT_RATE) - int(GAP_S * OUT_RATE)
    assert close_gaps(b"") == b"" and close_gaps(quiet(2).tobytes()) == quiet(2).tobytes()


def tone(seconds, loud):
    return (np.sin(np.arange(int(seconds * OUT_RATE)) / 20) * loud).astype("int16")


def decibels(pcm):
    x = np.frombuffer(pcm, "int16") / 32768
    return 20 * np.log10(np.sqrt((x**2).mean()))


def test_quiet_and_loud_lines_come_out_alike_and_silence_is_left_alone():
    quiet, loud = level(tone(1, 900).tobytes()), level(tone(1, 9000).tobytes())
    assert abs(decibels(quiet) - decibels(loud)) < 0.5 and abs(decibels(loud) + 21) < 0.5
    assert level(b"") == b"" and level(bytes(48000)) == bytes(48000)
    spike = tone(1, 900)
    spike[500] = 30000
    assert np.abs(np.frombuffer(level(spike.tobytes()), "int16")).max() < 32000


def test_a_live_reply_settles_at_the_same_loudness_without_jumps():
    for loud in (700, 1500, 9000):
        even, whole = Level(), tone(4, loud).tobytes()
        out = [even.add(whole[i : i + 3840]) for i in range(0, len(whole), 3840)]
        assert abs(decibels(out[-1]) + 21) < 1.5
        steps = np.abs(np.diff([decibels(p) for p in out]))
        assert steps.max() < 3.5


def test_a_line_is_voiced_in_whole_sentences():
    assert sentences("Your order is on its way. The expected day is Friday.") == ["Your order is on its way.", "The expected day is Friday."]
    assert sentences("Okay. That's saved for our team.") == ["Okay. That's saved for our team."]
    assert sentences("Goodbye") == ["Goodbye"]


def test_the_clearest_take_is_kept():
    takes = {"a": b"\1\0" * 4, "b": b"\2\0" * 4, "c": b"\3\0" * 4, "d": b"\4\0" * 4}
    order, hears = iter("abcd"), {b"\1\0": "So I raise a kit", b"\2\0": "Shall I raze a ticket", b"\3\0": "Shell raise", b"\4\0": "Raise"}

    class Ear:
        pending = 0

        def feed(self, data):
            pass

        async def so_far(self):
            return hears[now[0][:2]]

        async def close(self):
            pass

    now = []

    async def speak(text):
        now[:] = [takes[next(order)]]
        yield now[0]

    pool = SimpleNamespace(speak=speak, listen=lambda _: Ear())
    assert asyncio.run(best_take(pool, "Shall I raise a ticket?")) == takes["b"]
    assert next(order, None) is None  # none was clear enough to stop early
    assert likeness("It costs 1,500 rupees", "It costs one thousand five hundred rupees") == 1


def test_a_group_run_together_as_a_compound_number_is_not_taken_for_the_digits():
    """The ear-check exists for exactly this: a group read as "ninety eight four" is not nine eight four."""
    assert digits_heard("nine eight four") == "984"
    assert digits_heard("ninety eight four") == "84"  # it would have passed as 984 before the words were anchored
    assert digits_heard("someone said nineteen") == ""  # "one" inside a word is no digit
