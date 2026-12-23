import asyncio
from types import SimpleNamespace

from voice_agent.server import _spoken


def test_fixed_lines_are_made_once_and_never_go_stale(tmp_path):
    made = []

    async def speak(text):
        made.append(text)
        yield text.encode()

    async def main():
        pool, a, b = SimpleNamespace(speak=speak), SimpleNamespace(tts="x", voice="v1"), SimpleNamespace(tts="x", voice="v2")
        for speech, text in ((a, "hello"), (a, "hello"), (a, "hello there"), (b, "hello"), (b, "hello")):
            assert await _spoken(pool, text, speech, tmp_path / "spoken") == text.encode()

    asyncio.run(main())
    assert made == ["hello", "hello there", "hello"] and len(list((tmp_path / "spoken").iterdir())) == 3
