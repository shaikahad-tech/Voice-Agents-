"""Plays number dialogues as real WebRTC calls to a running server (`make serve`). `python -m tools.numbers_live --seed 5`.

Unlike the gate, this includes Smart Turn, real timing and the page's keypad messages. Order numbers have the length each business states.
It reads what the agent read back from the server's records, so start the server with VOICE_KEEP_REJECTED_NUMBERS=on.
"""

import argparse
import asyncio
import json
import os
import random
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

from bench.audio import SAY, SR, g711
from bench.pins import SRC
from bench.texts import DIGITS
from tools.caller import RATE, Caller, now
from tools.numbers_gate import NO, OUT, YES, first_words, say_all, slowly
from voice_agent.config import load_businesses
from voice_agent.numbers import Kind, find


def up(x):
    return soxr.resample(g711(x), SR, RATE)


async def said_next(records, call_id, seen):
    """The next thing the server says it said in this call."""
    for _ in range(200):
        rows = [r for r in map(json.loads, records.read_text().splitlines()) if r["call_id"] == call_id and r["kind"] in ("fixed_line", "reply")]
        if len(rows) > seen:
            return rows[seen]
        await asyncio.sleep(0.05)
    return None


async def dialogue(base, records, business, kind, truth, voice, cond, sounds, background, seed, spoken):
    rng, steps, seen, value = random.Random(seed), [], 0, ""
    row = {"kind": kind.value, "truth": truth, "condition": cond, "business": business, "by": "", "accepted": None, "steps": steps}
    async with Caller(base, business, background=background if cond == "phone_noise" else None) as c:
        await c.hear(0)
        await c.quiet(1.2)
        start, x, what = now(), sounds[voice, first_words(kind, spoken, seed)], "first"
        for _ in range(8):
            wait = await c.ask(up(x))
            await c.quiet(1.2)
            r = await said_next(records, c.call_id, seen)
            if wait is None or r is None:
                row["by"] = "nothing heard"
                break
            seen += 1
            agent = r["agent"]
            steps.append({"said": what, "heard": r["caller"], "agent": agent, "wait_s": round(float(wait), 2)})
            rows = [q for q in map(json.loads, records.read_text().splitlines()) if q["call_id"] == c.call_id]
            captures = [q["capture"] for q in rows if q["kind"] == "capture"]
            if captures:  # the server says how it ended; the number is the last one read back
                row["heard"] = captures[0].get("heard")
                confirmed = captures[0]["result"] == "confirmed" and captures[0]["by"] == "voice"
                row["by"], row["accepted"] = ("voice", value) if confirmed else (agent, None)
                break
            if r["kind"] == "reply":
                row["by"] = "not captured"
                break
            if "is that right?" in agent:
                value = find(agent.split("I heard")[1].split("is that right")[0])[0].digits
                what = "yes" if value == truth else "no"
                x = sounds[voice, YES if what == "yes" else NO]
            elif "Is the number right?" in agent:
                pass  # say the same thing again
            elif "each digit separately" in agent or "each one separately" in agent:
                what, x = "retry", slowly(sounds, voice, truth, rng)
            else:
                row["by"] = "keypad" if "keypad" in agent else agent
                break
            await asyncio.sleep(0.2)
        row["seconds"] = round(now() - start, 1)
    return row


async def run(base, records, seed, per_cell, callers, retry=False, count=None):
    rng, places = random.Random(seed), load_businesses()
    jobs = []
    for i in range(per_cell):
        for kind in Kind:
            for cond in ("phone", "phone_noise"):
                b = places[sorted(places)[i % len(places)]]
                n = b.order_digits[0] if kind is Kind.ORDER else 10
                truth = rng.choice("6789" if kind is Kind.PHONE else "123456789") + "".join(rng.choice("0123456789") for _ in range(n - 1))
                jobs.append((b.id, kind, truth, SAY[len(jobs) % 3], cond, seed * 100 + len(jobs)))
    sounds = say_all([(j[3], first_words(j[1], j[2][:-1] if retry else j[2], j[5])) for j in jobs] + [(v, t) for v in SAY for t in [*DIGITS, YES, NO]])
    speech = np.concatenate([sounds[v, YES] for v in SAY])
    noise = sf.read(SRC / "noise/STRAFFIC/ch01.wav", dtype="float32")[0][: SR * 60]
    background = up(noise * np.sqrt(np.mean(speech**2) / np.mean(noise**2) / 10))  # 10 dB below the callers' speech
    rows, todo = [], jobs[:count]

    async def caller():
        while todo:
            b, kind, truth, voice, cond, s = todo.pop(0)
            rows.append(await dialogue(base, records, b, kind, truth, voice, cond, sounds, background, s, truth[:-1] if retry else truth))
            r = rows[-1]
            ok = r["by"] == "voice" and r["accepted"] == truth
            print("ok  " if ok else "FAIL", r["kind"], cond, truth, r["by"], r["seconds"], "s", len(r["steps"]), "turns", flush=True)

    await asyncio.gather(*(caller() for _ in range(callers)))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / ("live-retry.jsonl" if retry else "live.jsonl")).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    good = sum(r["by"] == "voice" and r["accepted"] == r["truth"] for r in rows)
    waits = [s["wait_s"] for r in rows for s in r["steps"]]
    print(f"{good}/{len(rows)} right by voice; time to a confirmed number p50 {np.median([r['seconds'] for r in rows]):.0f} s; "
          f"wait for each answer p50 {np.percentile(waits, 50):.2f} s, p95 {np.percentile(waits, 95):.2f} s")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--base", default="http://127.0.0.1:8700")
    p.add_argument("--records", type=Path, default=Path(os.environ.get("VOICE_RECORDS", "data/turns.jsonl")))
    p.add_argument("--per-cell", type=int, default=10)
    p.add_argument("--callers", type=int, default=4)
    p.add_argument("--count", type=int, help="most calls to place")
    p.add_argument("--retry", action="store_true", help="leave a digit out of the first attempt, so that every call needs the spoken retry")
    a = p.parse_args()
    asyncio.run(run(a.base, a.records, a.seed, a.per_cell, a.callers, a.retry, a.count))


if __name__ == "__main__":
    main()
