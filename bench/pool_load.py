"""Whole calls against the product's own speech pool, in real time. Used for the number that decides cost: safe calls per server.

Every call sends audio the whole time. Three in ten turns have a pause in the middle, which the product reads too, and one in four holds
a number, which it reads once more. Those two shares are guesses; a caller spelling out a number slowly pauses far more often.
Every reply is synthesised. Voice detection, Smart Turn, WebRTC and the LLM are not included.
"""

import asyncio
import random
import time

import numpy as np
import psutil

from bench.audio import SR, build
from bench.audio import load as clip
from bench.load import CHUNK, CYCLE, LIMIT, LLM_WAIT, playback
from bench.texts import tts_texts
from voice_agent.speech.pool import OUT_RATE, SpeechConfig, SpeechLost, SpeechPool

now = time.monotonic
LOST = 99.0  # seconds: a lost turn or reply counts as a miss of the limit


def step(n, stt, tts, want=100, cap=900, seed=1):
    return asyncio.run(_step(n, stt, tts, want, cap, seed))


def usage(pids, cpu):
    """Memory in MB. A worker killed for being stuck gets a new pid, or none while it restarts; its lost turns are counted elsewhere."""
    rss = 0
    for pid in filter(None, pids):
        try:
            p = psutil.Process(pid)
            rss += p.memory_info().rss
            cpu[pid] = sum(p.cpu_times()[:2])
        except psutil.NoSuchProcess:
            pass
    return rss / 1e6


async def _step(n, stt, tts, want, cap, seed):
    pool = await SpeechPool.start(SpeechConfig(stt[0], stt[1], stt[2], tts[0], tts[1], tts[2]))
    clips = [(np.clip(clip(i, "phone")[: i["eos"]], -1, 1) * 32767).astype("int16") for i in build() if i["source"] == "say"]
    replies, rng = tts_texts(), random.Random(seed)
    quiet = np.random.default_rng(2).integers(-3, 4, CHUNK).astype("int16").tobytes()
    finals, firsts, late, state = [], [], [], {"gaps": 0, "heard": 0.0, "spoke": 0.0, "lost": 0}
    begin = now() + 0.5

    async def one(k):
        stream, t, first_turn = pool.listen(f"load-{k}"), begin + rng.random() * CYCLE, True

        async def send(pcm, due):
            await asyncio.sleep(max(0, due - now()))
            late.append(now() - due)
            stream.feed(pcm)

        async def answer(eos, measured, number):
            """Read the turn, then speak a reply, as the call does."""
            try:
                await stream.so_far()
                got = now() - eos
                if number:
                    await asyncio.sleep(max(0, eos + 1.2 - now()))
                    asked = now()
                    await stream.so_far()
                    if measured:
                        finals.append(now() - asked)  # the caller waits for this read too
            except SpeechLost:
                got = LOST
                state["lost"] += 1
            stream.next_turn()
            await asyncio.sleep(LLM_WAIT)
            asked, chunks = now(), []
            try:
                async for pcm in pool.speak(rng.choice(replies)):
                    x = np.abs(np.frombuffer(pcm, "int16"))
                    loud = np.flatnonzero(x > 327)
                    chunks.append((len(x) / OUT_RATE, loud[0] / OUT_RATE if len(loud) else None, now()))
                first, gaps, end = playback(asked, chunks)
            except SpeechLost:
                first, gaps, end = LOST, 0, now()
                state["lost"] += 1
            if measured:
                finals.append(got)
                firsts.append(first if first is not None else LOST)
                state["gaps"] += gaps
            state["spoke"] += end - asked

        while True:
            x, pause, number = rng.choice(clips), rng.random() < 0.3, rng.random() < 0.25
            turn_start = t
            state["heard"] += len(x) / SR
            for i in range(0, len(x), CHUNK):
                piece = x[i : i + CHUNK]
                t += len(piece) / SR
                await send(piece.tobytes(), t)
                if pause and i // CHUNK == len(x) // CHUNK // 2:
                    reading = asyncio.create_task(stream.so_far())
                    reading.add_done_callback(lambda r: r.cancelled() or r.exception())
            replying = asyncio.create_task(answer(t, not first_turn, number))
            first_turn = False
            while t < turn_start + CYCLE:
                t += CHUNK / SR
                await send(quiet, t)
            await replying
            t = max(t, now())

    calls = [asyncio.create_task(one(k)) for k in range(n)]
    peak, cpu = 0.0, {}
    while min(len(finals), len(firsts)) < want and now() - begin < cap:
        await asyncio.sleep(0.5)
        peak = max(peak, usage([w.pid for w in [*pool._stt, *pool._tts]], cpu))
        for c in calls:
            if c.done():
                c.result()
    wall = now() - begin
    cores = sum(cpu.values()) / wall
    for c in calls:
        c.cancel()
    await asyncio.gather(*calls, return_exceptions=True)
    await pool.close()
    p = lambda v, q: float(np.percentile(v, q))  # noqa: E731
    failed = [name for name, bad in (("stt_final_p95", p(finals, 95) > LIMIT), ("tts_first_audio_p95", p(firsts, 95) > LIMIT),
                                     ("underruns", state["gaps"]), ("lost", state["lost"]), ("too_few", len(finals) < want)) if bad]
    return {"n": n, "stt": stt, "tts": tts, "stt_s": [round(v, 4) for v in finals], "tts_s": [round(v, 4) for v in firsts],
            "stt_p50": p(finals, 50), "stt_p95": p(finals, 95), "tts_p50": p(firsts, 50), "tts_p95": p(firsts, 95), "underruns": state["gaps"],
            "lost": state["lost"], "late_p99": p(late, 99), "late_max": max(late), "generator_ok": p(late, 99) < 0.02 and max(late) < 0.1,
            "cores_used": cores, "peak_mb": peak, "wall_s": wall, "caller_talk_share": state["heard"] / wall / n,
            "agent_talk_share": state["spoke"] / wall / n, "failed": failed, "passed": not failed, "through": "SpeechPool"}
