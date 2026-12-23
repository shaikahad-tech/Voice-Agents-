"""The Sarvam adapter against a stand-in that behaves as the real service did on 2026-12-23. No network, no key, no cost."""

import asyncio
import json
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest
from aiohttp import WSMsgType, web

from voice_agent.config import ConfigError, Settings
from voice_agent.speech import sarvam
from voice_agent.speech.pool import SpeechLost

LOUD, QUIET = np.full(1600, 5000, "int16").tobytes(), np.zeros(1600, "int16").tobytes()  # 100 ms each


class Fake:
    """Each utterance's text is the next one in `texts`. Without speech_start, audio is ignored, as the real one does."""

    def __init__(self, texts=(), status=200, delay=0.0):
        self.texts, self.status, self.delay, self.said, self.sockets, self.audio = list(texts), status, delay, [], [], 0

    async def ears(self, request):
        assert request.headers["api-subscription-key"] == "k"
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets.append(ws)
        on = False
        async for m in ws:
            if m.type is WSMsgType.BINARY:
                self.audio += len(m.data) * on
                if len(m.data) > 16000:
                    await ws.send_json({"event": "error", "code": "transcriber_error", "is_fatal": True})
                    return ws
                continue
            event = json.loads(m.data)["event"]
            if event == "speech_start":
                on = True
            elif event == "flush" and on:
                on = False
                await asyncio.sleep(self.delay)
                await ws.send_json({"event": "transcript.final", "text": self.texts.pop(0)})
        return ws

    async def mouth(self, request):
        self.said.append(await request.json())
        return web.Response(status=self.status, body=b"\1\2" * 999 + b"\3" if self.status == 200 else b"{}")


def use(monkeypatch, fake, test, daily=50, folder=None):
    async def main(folder):
        app = web.Application()
        app.router.add_get("/ears", fake.ears)
        app.router.add_post("/mouth", fake.mouth)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        monkeypatch.setattr(sarvam, "STT_URL", f"http://127.0.0.1:{port}/ears")
        monkeypatch.setattr(sarvam, "TTS_URL", f"http://127.0.0.1:{port}/mouth")
        pool = await sarvam.SarvamPool.start("k", daily, Path("cost/prices.toml"), folder / "spend.json")
        try:
            await test(pool)
        finally:
            await pool.close()
            await runner.cleanup()

    if folder:
        asyncio.run(main(folder))
    else:
        with tempfile.TemporaryDirectory() as made:
            asyncio.run(main(Path(made)))


def speak(s, pieces=5):
    s.speech_started()
    for _ in range(pieces):
        s.feed(LOUD)


def test_a_turn_joins_its_pauses_and_silence_costs_nothing(monkeypatch):
    fake = Fake(["my order number is four five", "seven seven one two", "yes"])

    async def t(pool):
        s = pool.listen("c")
        for _ in range(50):
            s.feed(QUIET)
        speak(s)
        assert await s.so_far() == "my order number is four five"
        for _ in range(30):
            s.feed(QUIET)
        speak(s)
        assert await s.so_far() == "my order number is four five seven seven one two" == await s.so_far()
        s.next_turn()
        assert await s.so_far() == ""
        speak(s)
        assert await s.so_far() == "yes"
        pool._settle()
        assert s.seconds < 1.5 + 3 * 0.7 and pool.spent == pytest.approx(s.seconds / 60 * 0.49, rel=0.01) and fake.audio > 0

    use(monkeypatch, fake, t)


def test_a_short_digit_that_voice_detection_missed_is_sent(monkeypatch):
    async def t(pool):
        s = pool.listen("c")
        speak(s)
        assert await s.so_far() == "one two"
        s.feed(LOUD)
        assert await s.so_far() == "one two three"

    use(monkeypatch, Fake(["one two", "three"]), t)


def test_a_missed_sound_is_sent_in_small_pieces_and_harms_no_other_call(monkeypatch):
    async def t(pool):
        s = pool.listen("c")
        for _ in range(10):
            s.feed(LOUD)  # a whole second, and voice detection never fired
        assert await s.so_far() == "seven" and pool.healthy()

    use(monkeypatch, Fake(["seven"]), t)


def test_words_of_a_dropped_turn_never_reach_the_next(monkeypatch):
    async def t(pool):
        s = pool.listen("c")
        speak(s)
        s.next_turn()
        speak(s)
        assert await s.so_far() == "new"

    use(monkeypatch, Fake(["old", "new"]), t)


def test_a_lost_connection_is_a_lost_turn_and_then_heals(monkeypatch):
    fake = Fake(["never", "fine"], delay=0.3)

    async def t(pool):
        s = pool.listen("c")
        speak(s)
        waiting = asyncio.create_task(s.so_far())
        await asyncio.sleep(0.15)
        await fake.sockets[0].close()
        with pytest.raises(SpeechLost):
            await waiting
        with pytest.raises(SpeechLost):
            await s.so_far()  # still the same, damaged turn
        s.next_turn()
        fake.texts = ["the old answer, too late", "fine"]
        await asyncio.sleep(0.3)
        speak(s)
        assert await s.so_far() == "fine"

    use(monkeypatch, fake, t)


def test_too_slow_is_lost(monkeypatch):
    monkeypatch.setattr(sarvam, "FINISH_S", 0.2)

    async def t(pool):
        s = pool.listen("c")
        speak(s)
        with pytest.raises(SpeechLost):
            await s.so_far()

    use(monkeypatch, Fake(["late"], delay=1), t)


def test_the_voice_is_whole_samples_and_is_paid_for(monkeypatch):
    async def t(pool):
        pcm = [p async for p in pool.speak("x" * 500)]
        assert all(len(p) % 2 == 0 for p in pcm) and len(b"".join(pcm)) == 1998 and pool.spent == pytest.approx(1.0)
        assert pool.may_start
        [p async for p in pool.speak("x" * 1000)]
        assert not pool.may_start  # over the day's limit: no new calls, but this one still speaks
        assert [p async for p in pool.speak("hello")]

    use(monkeypatch, Fake(), t, daily=2.5)


def test_no_credit_stops_new_calls(monkeypatch):
    async def t(pool):
        with pytest.raises(SpeechLost):
            [p async for p in pool.speak("hello")]
        assert not pool.may_start and pool.spent == 0 and pool.healthy()
        for _ in range(2):
            with pytest.raises(SpeechLost):
                [p async for p in pool.speak("hello")]
        assert not pool.healthy()

    use(monkeypatch, Fake(status=402), t)


def test_it_needs_a_key():
    with pytest.raises(ConfigError, match="SARVAM_API_KEY"):
        Settings.from_env({"VOICE_SPEECH": "sarvam"})
    assert "secret" not in repr(Settings.from_env({"VOICE_SPEECH": "sarvam", "SARVAM_API_KEY": "secret"}))


def test_a_restart_does_not_reset_the_limit(monkeypatch, tmp_path):
    async def spend(pool):
        [p async for p in pool.speak("x" * 900)]
        assert pool.may_start

    async def over(pool):
        assert pool.spent == pytest.approx(1.8) and pool.may_start
        [p async for p in pool.speak("x" * 900)]
        assert not pool.may_start

    async def still(pool):
        assert not pool.may_start

    for test in (spend, over, still):
        use(monkeypatch, Fake(), test, daily=2, folder=tmp_path)
    (tmp_path / "spend.json").write_text(json.dumps({"day": "2020-01-01", "rupees": 99}))

    async def new_day(pool):
        assert pool.may_start and time.strftime("%Y") != "2020"

    use(monkeypatch, Fake(), new_day, daily=2, folder=tmp_path)
