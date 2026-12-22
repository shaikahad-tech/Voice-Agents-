import asyncio
import os
import signal
import subprocess
import sys
import textwrap
import time

import numpy as np
import psutil
import pytest

from voice_agent.speech import pool as P
from voice_agent.speech.pool import CHUNK, SpeechConfig, SpeechLost, SpeechPool


def say(value, chunks=1):
    return np.full(CHUNK // 2 * chunks, value, np.int16).tobytes()


def run(test, **cfg):
    async def main():
        pool = await asyncio.wait_for(SpeechPool.start(SpeechConfig(**cfg)), 30)
        try:
            return await asyncio.wait_for(test(pool), 40)
        finally:
            pids = [w.pid for w in [*pool._stt, *pool._tts]]
            await pool.close()
            assert not any(psutil.pid_exists(p) for p in pids)
            assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []

    return asyncio.run(main())


async def healthy(pool, seconds=20):
    end = time.monotonic() + seconds
    while not pool.healthy():
        assert time.monotonic() < end, "never became healthy again"
        await asyncio.sleep(0.05)


async def audio(pool, text):
    return b"".join([c async for c in pool.speak(text)])


def test_calls_stay_separate_and_turns_leave_nothing_over():
    async def t(pool):
        a, b = pool.listen("a"), pool.listen("b")
        for i in range(1, 41, 2):
            for _ in range(3):
                a.feed(say(i))
                b.feed(say(1000 + i))
            assert await asyncio.gather(a.so_far(), b.so_far()) == [str(i), str(1000 + i)]
            a.next_turn()
            b.next_turn()
        a.feed(b"\x05\x00" * 10)  # shorter than one chunk
        assert await a.so_far() == "5"
        a.next_turn()
        assert await a.so_far() == ""

    run(t)


def test_a_pause_does_not_end_the_turn():
    async def t(pool):
        s = pool.listen("a")
        for i in range(1, 6):
            s.feed(say(i))
        first = asyncio.create_task(s.so_far())
        for i in range(6, 16):  # the caller goes on while the pause is being read
            await asyncio.sleep(0.02)
            s.feed(say(i))
        assert not first.done()
        assert await first == "1 2 3 4 5"
        assert await s.so_far() == "1 2 3 4 5 6 7 8 9 10 11 12 13 14 15"

    run(t, stt_options={"slow": 0.4})


def test_audio_after_the_turn_ends_belongs_to_the_next():
    async def t(pool):
        s = pool.listen("a")
        s.feed(say(1))
        first = asyncio.create_task(s.so_far())
        await asyncio.sleep(0.05)
        s.next_turn()
        s.feed(say(2))
        assert await first == "1"
        assert await s.so_far() == "2"

    run(t, stt_options={"slow": 0.2})


def test_a_loss_damages_the_whole_turn():
    async def t(pool):
        s = pool.listen("a")
        s.feed(say(1))
        assert await s.so_far() == "1"
        os.kill(pool._stt[0].pid, signal.SIGKILL)
        await asyncio.sleep(0.3)
        await healthy(pool)
        s.feed(say(2))
        for _ in range(2):
            with pytest.raises(SpeechLost):  # "2" alone would look like a complete turn
                await s.so_far()
        s.next_turn()
        s.feed(say(3))
        assert await s.so_far() == "3"

    run(t)


def test_killed_stt_worker_fails_every_open_turn_then_recovers():
    async def t(pool):
        a, b, quiet = pool.listen("a"), pool.listen("b"), pool.listen("quiet")
        a.feed(say(1))
        b.feed(say(2))
        flushing = asyncio.create_task(a.so_far())
        await asyncio.sleep(0.05)
        t0 = time.monotonic()
        os.kill(pool._stt[0].pid, signal.SIGKILL)
        with pytest.raises(SpeechLost, match="died"):
            await flushing
        assert time.monotonic() - t0 < 0.5  # noticed from the process, not from a timeout
        assert not pool.healthy()
        with pytest.raises(SpeechLost):
            await b.so_far()
        await healthy(pool)
        a.next_turn()
        b.next_turn()
        for s, v in ((a, 3), (b, 4), (quiet, 5)):
            s.feed(say(v))
            assert await s.so_far() == str(v)

    run(t, stt_options={"slow": 0.3})


def test_stalled_stt_worker_drops_audio_within_a_limit_and_is_replaced(monkeypatch):
    async def t(pool):
        s = pool.listen("a")
        pid = pool._stt[0].pid
        s.feed(say(7))
        for _ in range(100):  # 8 s of audio
            s.feed(say(8))
        assert s.pending <= P.MAX_PENDING_S * 32000
        assert s.dropped > 5 * 32000
        with pytest.raises(SpeechLost, match="fell behind"):
            await s.so_far()
        await asyncio.sleep(P.STUCK_S + 0.5)
        await healthy(pool)
        s.next_turn()
        assert pool._stt[0].pid != pid
        s.feed(say(9))
        assert await s.so_far() == "9"

    run(t, stt_options={"stall_on": 7})


def test_slow_final_text_is_an_error_not_a_hang_and_is_never_used_later():
    async def t(pool):
        s = pool.listen("a")
        s.feed(say(1))
        t0 = time.monotonic()
        with pytest.raises(SpeechLost, match="no text within"):
            await s.so_far()
        assert time.monotonic() - t0 < P.FINISH_S + 0.2
        s.next_turn()
        s.feed(say(2))  # the late "1" arrives while this turn is being flushed
        assert await s.so_far() == "2"

    run(t, stt_options={"slow": 1.5, "slow_on": 1})


def test_speech_length_and_reuse():
    async def t(pool):
        assert len(await audio(pool, "one two three")) == 3 * 2400 * 2
        got = await asyncio.gather(*(audio(pool, "word " * n) for n in (1, 2, 3, 4)))
        assert [len(g) // 4800 for g in got] == [1, 2, 3, 4]

    run(t, tts_workers=2)


def test_closing_a_reply_early_frees_the_worker():
    async def t(pool):
        reply = pool.speak("word " * 100)
        await anext(reply)
        await reply.aclose()
        timing, t0 = {}, time.monotonic()
        assert len(b"".join([c async for c in pool.speak("hi", timing)])) == 4800
        assert time.monotonic() - t0 < 0.4
        assert 0 <= timing["wait_s"] < 0.3

    run(t, tts_options={"slow": 0.05})


def test_killed_tts_worker_fails_only_its_own_reply():
    async def t(pool):
        crash, fine = await asyncio.gather(audio(pool, "a CRASH b"), audio(pool, "a b c d e f"), return_exceptions=True)
        assert isinstance(crash, SpeechLost) and len(fine) == 6 * 4800
        await healthy(pool)
        assert len(await audio(pool, "again")) == 4800

    run(t, tts_workers=2, tts_options={"slow": 0.05})


def test_no_free_or_stalled_worker_is_an_error_in_time():
    async def t(pool):
        stalled = asyncio.create_task(audio(pool, "STALL"))
        await asyncio.sleep(0.05)
        t0 = time.monotonic()
        with pytest.raises(SpeechLost, match="free"):
            await audio(pool, "hello")
        assert time.monotonic() - t0 < P.WORKER_WAIT_S + 0.2
        with pytest.raises(SpeechLost, match="no audio"):
            await stalled
        await asyncio.sleep(P.STUCK_S)
        await healthy(pool)
        assert len(await audio(pool, "hello")) == 4800

    run(t)


def test_not_healthy_until_warm():
    async def main():
        pool = await SpeechPool.start(SpeechConfig(), wait=False)
        assert not pool.healthy()
        await healthy(pool)
        await pool.close()

    asyncio.run(main())


def test_workers_exit_when_the_parent_is_killed(tmp_path):
    script = tmp_path / "parent.py"
    script.write_text(textwrap.dedent("""
        import asyncio
        from voice_agent.speech.pool import SpeechConfig, SpeechPool

        async def main():
            pool = await SpeechPool.start(SpeechConfig(tts_workers=2))
            print(*[w.pid for w in [*pool._stt, *pool._tts]], flush=True)
            await asyncio.sleep(60)

        if __name__ == "__main__":
            asyncio.run(main())
    """))
    env = {**os.environ, "PYTHONPATH": os.getcwd()}
    parent = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True, env=env)
    pids = [int(p) for p in parent.stdout.readline().split()]
    assert len(pids) == 3
    parent.kill()
    parent.wait()
    end = time.monotonic() + 5
    while any(psutil.pid_exists(p) for p in pids) and time.monotonic() < end:
        time.sleep(0.05)
    assert not any(psutil.pid_exists(p) for p in pids)


def test_capacity_file_sets_the_layout(tmp_path):
    f = tmp_path / "capacity.json"
    f.write_text('{"stt": "x", "tts": "y", "voice": "marius (CC0)", "stt_processes_threads": [1, 4], "tts_processes_threads": [3, 1]}')
    assert SpeechConfig.from_capacity(f) == SpeechConfig("x", 1, 4, "y", 3, 1, "marius")
    f.write_text('{"stt": null, "tts": null}')
    with pytest.raises(ValueError, match="no chosen models"):
        SpeechConfig.from_capacity(f)


@pytest.mark.parametrize("pauses,last,text,gap", [
    (["four"], "four", "four", False),
    (["four", "four five"], "four five", "four five", False),
    (["four", "four"], "four", "four", True),  # the second stretch never became a word
    (["four", "four"], "four five", "four five", False),  # it came late
    (["four", "four", "four five six"], "four five six", "four five six", False),
    (["", "four"], "four", "four", True),
    (["my order number is four", "my order number is four"], "my order number is four", "my order number is four", True),
    (["four", "for five"], "for five", "for five", True),  # an earlier word changed
    (["fi", "five six"], "five six", "five six", False),
    (["four", None, "six"], "six", None, False),
])
def test_what_a_turn_adds_up_to(pauses, last, text, gap):
    t = P.TurnText()
    for p in pauses:
        t.add(p)
    t.add(last, final=True)
    assert (t.text, t.gap) == (text, gap)
