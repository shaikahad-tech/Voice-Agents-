import asyncio
from types import SimpleNamespace

import numpy as np

from voice_agent.server import GAP_S, OUT_RATE, _spoken, close_gaps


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
