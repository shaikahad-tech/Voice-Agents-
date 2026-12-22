"""Real-time load test. Speech engines run in worker processes; this process only plays the callers."""

import heapq
import multiprocessing as mp
import queue
import random
import time

import numpy as np
import psutil

from bench.audio import SR, build, load
from bench.engines import clauses, make_stt, make_tts, trim_lead
from bench.texts import tts_texts

LIMIT = 0.5  # seconds, decision 4
CHUNK = 1280  # 80 ms
CYCLE = 60 / 3.5  # seconds per turn, decision 5
LLM_WAIT = 0.3  # stand-in for the LLM's first clause
now = time.monotonic
ctx = mp.get_context("spawn")


def stt_worker(name, threads, inbox, out):
    e, streams, busy = make_stt(name, threads), {}, 0.0
    warm = e.open()
    e.feed(warm, np.zeros(SR, "float32"))
    e.finish(warm)
    out.put(("ready",))
    while True:
        batch = [inbox.get()]
        while True:
            try:
                batch.append(inbox.get_nowait())
            except queue.Empty:
                break
        t0, ended, touched = now(), [], {}
        for msg in batch:
            if msg is None:
                out.put(("busy", busy))
                return
            call, uid, x = msg
            if call not in streams:
                streams[call] = e.open()
            s = streams[call]
            if e.batched:
                e.accept(s, x)
                touched[call] = s
                if uid is not None:
                    e.end(s)
                    ended.append((uid, s))
                    del streams[call]
            else:
                e.feed(s, x)
                if uid is not None:
                    text = e.finish(s)
                    out.put(("stt", uid, text, now()))
                    del streams[call]
        if e.batched:
            e.run([*{id(s): s for s in [*touched.values(), *(s for _, s in ended)]}.values()])
            for uid, s in ended:
                out.put(("stt", uid, e.text(s), now()))
        busy += now() - t0


def tts_worker(name, threads, inbox, out):
    e, busy = make_tts(name, threads), 0.0
    e.synth("Hello, how can I help you today?", lambda c: None)
    out.put(("ready",))
    while (msg := inbox.get()) is not None:
        uid, text = msg
        t0 = now()

        def emit(c, uid=uid):
            loud = np.flatnonzero(np.abs(c) > 0.01)
            out.put(("tts", uid, len(c) / e.sr, loud[0] / e.sr if len(loud) else None, now()))

        for part in clauses(text) if e.splits else [text]:
            e.synth(part, trim_lead(emit, e.sr))
        out.put(("done", uid, now()))
        busy += now() - t0
    out.put(("busy", busy))


def playback(t_req, chunks):
    """(seconds to first audible sample, underruns) when played as soon as it arrives."""
    first, cursor, gaps = None, None, 0
    for dur, quiet, t in chunks:
        if cursor is None:
            cursor = t
        elif t > cursor + 0.001:
            gaps += 1
            cursor = t
        if first is None and quiet is not None:
            first = cursor + quiet - t_req
        cursor += dur
    return first, gaps, cursor


def step(n, stt=None, tts=None, want=100, cap=900, seed=1):
    """n callers at once. stt/tts are (name, processes, threads). Returns raw timings and the verdict."""
    out, rng = ctx.Queue(), random.Random(seed)
    stt_in = [ctx.Queue() for _ in range(stt[1])] if stt else []
    tts_in = ctx.Queue()
    procs = [ctx.Process(target=stt_worker, args=(stt[0], stt[2], q, out), daemon=True) for q in stt_in]
    procs += [ctx.Process(target=tts_worker, args=(tts[0], tts[2], tts_in, out), daemon=True) for _ in range(tts[1] if tts else 0)]
    for p in procs:
        p.start()
    try:
        ready, deadline = 0, now() + 120
        while ready < len(procs):
            if now() > deadline or any(p.exitcode for p in procs):
                raise RuntimeError(f"a speech worker did not start: {[p.exitcode for p in procs]}")
            try:
                out.get(timeout=0.5)
                ready += 1
            except queue.Empty:
                pass
        return _drive(n, stt, tts, want, cap, rng, out, stt_in, tts_in, procs)
    finally:
        for p in procs:
            p.kill()
            p.join()


def _drive(n, stt, tts, want, cap, rng, out, stt_in, tts_in, procs):
    clips = [(load(i, "phone")[: i["eos"]]) for i in build() if i["source"] == "say"]
    replies = tts_texts()
    silence = np.random.default_rng(2).normal(0, 1e-4, CHUNK).astype("float32")
    events, seq, uid = [], 0, 0
    stt_ms, tts_first, gaps, late, heard, spoke = [], [], 0, [], 0.0, 0.0
    eos_at, req_at, chunks, owner, turns = {}, {}, {}, {}, [0] * n
    handles = [psutil.Process(p.pid) for p in procs]
    peak_mb, t_mem = 0.0, 0.0

    def at(t, kind, *data):
        nonlocal seq
        seq += 1
        heapq.heappush(events, (t, seq, kind, data))

    def talk(call, t):
        """Queue one caller utterance; returns when it ends."""
        nonlocal uid, heard
        x = rng.choice(clips)
        uid += 1
        owner[uid] = call
        for k in range(0, len(x), CHUNK):
            piece = x[k : k + CHUNK]
            end = t + (k + len(piece)) / SR
            at(end, "audio", call, uid if k + CHUNK >= len(x) else None, piece)
        eos_at[uid] = t + len(x) / SR
        heard += len(x) / SR
        return eos_at[uid]

    start = now() + 0.5
    for c in range(n):
        at(start + rng.random() * (CYCLE if stt and tts else 3), "turn", c)
    done = lambda: (not stt or len(stt_ms) >= want) and (not tts or len(tts_first) >= want)  # noqa: E731
    while not done() and now() - start < cap:
        wait = events[0][0] - now() if events else 0.5  # empty when every caller is waiting on a slow engine
        try:
            msg = out.get(timeout=max(wait, 0)) if wait > 0.001 else out.get_nowait()
        except queue.Empty:
            msg = None
            if any(p.exitcode for p in procs):
                raise RuntimeError("a speech worker died") from None
        if msg and msg[0] == "stt":
            _, u, _text, t = msg
            c = owner[u]
            if turns[c] > 1:  # each caller's first turn is warm-up
                stt_ms.append(t - eos_at[u])
            if tts:
                at(t + LLM_WAIT, "reply", c)
        elif msg and msg[0] == "tts":
            chunks[msg[1]].append(msg[2:])
        elif msg and msg[0] == "done":
            u = msg[1]
            first, g, end = playback(req_at[u], chunks.pop(u))
            spoke += end - req_at[u]
            c = owner[u]
            if turns[c] > 1 or not stt:
                tts_first.append(first if first is not None else 99.0)
                gaps += g
            if not stt:
                at(max(end, now()) + 0.5, "turn", c)
        while events and events[0][0] <= now():
            due, _, kind, data = heapq.heappop(events)
            late.append(now() - due)
            if kind == "turn":
                c = data[0]
                turns[c] += 1
                if not stt:
                    at(due, "reply", c)
                    continue
                end = talk(c, due)
                if tts:  # the line stays open, so silence is transcribed until the next turn
                    t = end + CHUNK / SR
                    while t < due + CYCLE:
                        at(t, "audio", c, None, silence)
                        t += CHUNK / SR
                    at(max(due + CYCLE, end + 0.1), "turn", c)
                else:
                    at(end + 0.5, "turn", c)
            elif kind == "audio":
                stt_in[data[0] % len(stt_in)].put(data)
            else:
                uid += 1
                owner[uid], req_at[uid], chunks[uid] = data[0], now(), []
                tts_in.put((uid, rng.choice(replies)))
        if now() - t_mem > 2:
            t_mem = now()
            peak_mb = max(peak_mb, sum(h.memory_info().rss for h in handles) / 1e6)
    wall = now() - start
    cpu = sum(sum(h.cpu_times()[:2]) for h in handles) / wall
    p = lambda v, q: float(np.percentile(v, q)) if v else None  # noqa: E731
    late_p99, late_max = p(late, 99), max(late)
    failed = []
    if stt and (len(stt_ms) < want or p(stt_ms, 95) > LIMIT):
        failed.append("stt_final_p95")
    if tts and (len(tts_first) < want or p(tts_first, 95) > LIMIT):
        failed.append("tts_first_audio_p95")
    if gaps:
        failed.append("underruns")
    return {"n": n, "stt": stt, "tts": tts, "stt_s": [round(v, 4) for v in stt_ms], "tts_s": [round(v, 4) for v in tts_first],
            "stt_p50": p(stt_ms, 50), "stt_p95": p(stt_ms, 95), "tts_p50": p(tts_first, 50), "tts_p95": p(tts_first, 95),
            "underruns": gaps, "late_p99": late_p99, "late_max": late_max, "generator_ok": late_p99 < 0.02 and late_max < 0.1,
            "cores_used": cpu, "peak_mb": peak_mb, "wall_s": wall,
            "caller_talk_share": heard / wall / n, "agent_talk_share": spoke / wall / n, "failed": failed, "passed": not failed}
