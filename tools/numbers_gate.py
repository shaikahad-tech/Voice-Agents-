"""The spoken-number gate: simulated callers against the product's own voice detection, speech stream and capture logic.

`python -m tools.numbers_gate run --seed 1` holds the dialogues and saves them raw; `report` turns saved dialogues into the evidence file.
Everything is SIMULATED: the callers are macOS `say` voices, and they always notice a wrong read-back unless told otherwise.
"""

import argparse
import asyncio
import hashlib
import json
import random
import subprocess
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams, VADState
from scipy.stats import beta

from bench.audio import SAY, SNR_DB, SR, _embedded, add_noise, build, g711
from bench.audio import load as clip
from bench.pins import SRC
from bench.score import errors, exact, normalise
from bench.texts import DIGITS, speak_digits
from voice_agent.config import ROOT
from voice_agent.numbers import Capture, Format, Kind, Say, Step, find, guessed, may_hold_number, wanted
from voice_agent.redact import redact
from voice_agent.speech.pool import SpeechConfig, SpeechLost, SpeechPool, TurnText

AUDIO, OUT = ROOT / "bench/audio/numbers", ROOT / "bench/out/numbers"
REPORT = ROOT / "docs/evidence/p1.3-spoken-numbers.md"
CONDITIONS = ("phone", "phone_noise")
YES, NO = "Yes, that's right.", "No, that's wrong."
ITS_KIND = {"order": "No, it's my order number.", "phone": "No, it's my phone number."}  # when the read-back names the wrong kind
FRAME = 640  # 20 ms of 16-bit audio at 16 kHz


# --- what the callers say


def truths(seed, per_kind=200):
    rng = random.Random(seed)
    order = [(Kind.ORDER, 4 + i % 8) for i in range(per_kind)]  # equal shares of every length from 4 to 11, none declared to the product
    out = []
    for kind, n in [*order, *[(Kind.PHONE, 10)] * per_kind]:
        first = rng.choice("6789" if kind is Kind.PHONE else "123456789")
        out.append((kind, first + "".join(rng.choice("0123456789") for _ in range(n - 1))))
    return out


class Always(random.Random):
    """speak_digits() says a repeat as 'double' four times in five; the gate wants it every time."""

    def random(self):
        return 0.0


def first_words(kind, digits, i):
    lead = (["My order number is", "The order ID is", "It is order number"] if kind is Kind.ORDER else
            ["My phone number is", "You can call me on", "My mobile number is"])[i % 3]
    return f"{lead} {speak_digits(digits, Always())}"


def say_all(texts):
    """{(voice, text): 16 kHz samples}, trimmed to the words. Cached on disk."""
    AUDIO.mkdir(parents=True, exist_ok=True)

    def one(job):
        voice, text = job
        path = AUDIO / f"{hashlib.sha256(f'{voice}|{text}'.encode()).hexdigest()[:20]}.wav"
        if not path.exists():
            part = path.with_suffix(".part.wav")
            subprocess.run(["say", "-v", voice, "-o", part, "--file-format=WAVE", "--data-format=LEI16@16000", text], check=True)
            part.rename(path)
        x = sf.read(path, dtype="float32")[0]
        loud = np.flatnonzero(np.abs(x) > np.abs(x).max() * 0.02)
        x = x[loud[0] : loud[-1] + 1]
        return job, x / np.abs(x).max() * 0.5

    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(one, dict.fromkeys(texts)))


def slowly(sounds, voice, digits, rng):
    """Each digit on its own, with 0.3 to 1 s between them."""
    out = []
    for d in digits:
        out += [sounds[voice, DIGITS[int(d)]], np.zeros(int(rng.uniform(0.3, 1.0) * SR), "float32")]
    return np.concatenate(out[:-1])


def on_the_line(x, cond, noise, rng):
    """Room audio before and after, then the phone line."""
    x = np.concatenate([np.zeros(SR // 2, "float32"), x, np.zeros(int(1.2 * SR), "float32")]) + rng.normal(0, 1e-4, len(x) + int(1.7 * SR)).astype("float32")
    return g711(add_noise(x, noise, SNR_DB, rng) if cond == "phone_noise" else x)


# --- the product's side


class Ear:
    """The product's voice detection and speech stream, run faster than real time. Smart Turn is left out: each clip is one turn."""

    def __init__(self, pool, name, restart=False):
        self._stream, self._restart = pool.listen(name), restart
        self._vad = SileroVADAnalyzer(sample_rate=SR, params=VADParams())
        self._vad.set_sample_rate(SR)

    async def hear(self, x, capturing=False):
        """(whole turn or None, whether part of it gave no words). Like the call, it reads a last time only when a number may be involved."""
        pcm, turn, before, joined = (np.clip(x, -1, 1) * 32767).astype("int16").tobytes(), TurnText(), VADState.QUIET, []
        for k in range(0, len(pcm), FRAME):
            piece = pcm[k : k + FRAME]
            self._stream.feed(piece)
            while self._stream.pending > SR:  # faster than real time, but never faster than the product's own limit
                await asyncio.sleep(0.002)
            state = await self._vad.analyze_audio(piece)
            if state in (VADState.QUIET, VADState.SPEAKING) and state is not before:
                if state is VADState.QUIET:
                    try:
                        text = await self._stream.so_far()
                    except SpeechLost:
                        text = None
                    if self._restart:  # how it worked before decision 31
                        joined.append(text or "")
                        self._stream.next_turn()
                    else:
                        turn.add(text)
                before = state
        if not self._restart and (capturing or may_hold_number(turn.text or "")):
            try:
                turn.add(await self._stream.so_far(), final=True)
            except SpeechLost:
                turn.add(None)  # the call treats this as a damaged turn, so the test must too
        self._stream.next_turn()
        return (" ".join(filter(None, joined)), "" in joined) if self._restart else (turn.text, turn.gap)

    async def close(self):
        await self._stream.close()
        await self._vad.cleanup()


async def dialogue(ear, kind, truth, voice, cond, sounds, noise, seed, first, misses=0.0):
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    line = lambda x: on_the_line(x, cond, noise, nrng)  # noqa: E731
    row = {"kind": kind.value, "truth": truth, "voice": voice.split()[0], "condition": cond, "first": first, "steps": [], "accepted": None, "by": "", "after": ""}

    async def turn(x, what):
        text, gap = await ear.hear(line(x), capturing=what != "first")
        heard = redact(text or "", asked=what != "first")
        row["steps"].append({"said": what, "heard": heard, "damaged": text is None or gap})
        return heard, text is None or gap

    heard, damaged = await turn(sounds[voice, first], "first")
    found = wanted(heard, damaged)
    if not found:
        return row | {"after": "not captured"}
    c = Capture(found[0][0], Format(), keypad=True, guessed=guessed(found[0][0], heard))
    say = c.start(found[0][1])
    while c.step in (Step.CONFIRM, Step.RETRY):
        named = c.kind.value if say is Say.CHECK and c.guessed else ""  # the product names a kind only when it guessed it
        row["steps"][-1]["then"] = say.value + (f" {named}".rstrip() + f" {c.number}" if say is Say.CHECK else "")
        if c.step is Step.RETRY:
            heard, damaged = await turn(slowly(sounds, voice, truth, rng), "retry")
        else:
            fine = c.number == truth or rng.random() < misses
            if fine and c.number == truth and named and named != kind.value:
                row["kind_corrections"] = row.get("kind_corrections", 0) + 1
                heard, damaged = await turn(sounds[voice, ITS_KIND[kind.value]], "wrong kind")
            else:
                heard, damaged = await turn(sounds[voice, YES if fine else NO], "yes" if fine else "no")
        say = c.turn(heard, damaged)
    row["steps"][-1]["then"] = c.step.name.lower()
    if c.step is Step.DONE:
        row.update(accepted=c.number, by="voice", after="retry" if c.misses else "first")
    elif c.step is Step.KEYPAD and c.keys(truth) and (c.step is Step.DONE or c.turn("yes") is None):  # a scripted entry is always right, so it never counts towards the gate
        row.update(accepted=c.number, by="keypad", after="keypad")
    return row | {"as": c.kind.value, "misses": c.misses, "exchanges": c.exchanges}


def git():
    head = subprocess.run(["git", "log", "-1", "--format=%h", "--", "voice_agent"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "voice_agent"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    return head + ("+changes" if dirty else "")


async def run(seed, per_kind, stt, workers, misses, name):
    pool = await SpeechPool.start(SpeechConfig(stt=stt, stt_workers=workers, stt_threads=2))
    noise = sf.read(SRC / "noise/STRAFFIC/ch01.wav", dtype="float32")[0]
    numbers = truths(seed, per_kind)
    jobs = [(kind, n, SAY[i % 3], cond, first_words(kind, n, i), seed * 100000 + i) for i, (kind, n) in enumerate(numbers) for cond in CONDITIONS]
    sounds = say_all([(j[2], j[4]) for j in jobs] + [(v, t) for v in SAY for t in [*DIGITS, YES, NO, *ITS_KIND.values()]])
    OUT.mkdir(parents=True, exist_ok=True)
    path, queue = OUT / f"{name}.jsonl", list(enumerate(jobs))
    with open(path, "w") as f:
        f.write(json.dumps({"meta": True, "seed": seed, "commit": git(), "stt": stt, "misses": misses, "per_kind": per_kind}) + "\n")

        async def caller(k):
            ear = Ear(pool, f"gate-{k}")
            while queue:
                i, (kind, n, voice, cond, first, s) = queue.pop(0)
                row = await dialogue(ear, kind, n, voice, cond, sounds, noise, s, first, misses)
                f.write(json.dumps({"i": i, **row}, ensure_ascii=False) + "\n")
            await ear.close()

        await asyncio.gather(*(caller(k) for k in range(workers * 2)))
    await pool.close()
    print("wrote", path.relative_to(ROOT))


async def pauses(seed, stt, workers, count=60):
    """Before and after decision 31, on the same audio: whole numbers said one digit at a time, and real single digits."""
    pool = await SpeechPool.start(SpeechConfig(stt=stt, stt_workers=workers, stt_threads=2))
    noise = sf.read(SRC / "noise/STRAFFIC/ch01.wav", dtype="float32")[0]
    sounds, rng = say_all([(v, d) for v in SAY for d in DIGITS]), random.Random(seed)
    real = [i for i in build() if i["kind"] == "digit"]
    by_digit = defaultdict(list)
    for i in real:
        x = clip(i, "clean")
        loud = np.flatnonzero(np.abs(x) > np.abs(x).max() * 0.05)
        if len(i["expect"]) == 1:
            by_digit[i["expect"]].append(x[loud[0] : loud[-1] + 1])
    jobs = []
    for i in range(count):
        n = "".join(rng.choice("0123456789") for _ in range(rng.choice([6, 8, 10])))
        jobs.append(("say", n, slowly(sounds, SAY[i % 3], n, rng)))
        n = "".join(rng.choice([d for d in "123456789" if by_digit[d]]) for _ in range(rng.choice([6, 8, 10])))
        parts = [p for d in n for p in (rng.choice(by_digit[d]), np.zeros(int(rng.uniform(0.3, 1.0) * SR), "float32"))]
        jobs.append(("real voices, one per digit", n, np.concatenate(parts[:-1])))
    rows, todo = [], [(k, j, c, r) for k, j in enumerate(jobs) for c in CONDITIONS for r in (True, False)]

    async def worker(w):
        while todo:
            k, (source, n, x), cond, restart = todo.pop(0)
            ear = Ear(pool, f"pause-{w}", restart)
            text, damaged = await ear.hear(on_the_line(x, cond, noise, np.random.default_rng(seed * 1000 + k)), capturing=True)
            await ear.close()
            found = max(find(text or ""), key=lambda h: len(h.digits), default=None)
            rows.append({"source": source, "condition": cond, "before": restart, "truth": n, "heard": text, "damaged": damaged,
                         "exact": bool(found and found.digits == n)})

    await asyncio.gather(*(worker(w) for w in range(workers * 2)))
    await pool.close()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pauses.jsonl").write_text(json.dumps({"meta": True, "seed": seed, "commit": git()}) + "\n" + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    for source in dict.fromkeys(r["source"] for r in rows):
        for cond in CONDITIONS:
            for before in (True, False):
                v = [r for r in rows if (r["source"], r["condition"], r["before"]) == (source, cond, before)]
                wrong_and_sure = sum(not r["exact"] and not r["damaged"] for r in v)
                print(f"{source:28}{cond:12}{'restart at pause' if before else 'one stream':18} exact {100 * np.mean([r['exact'] for r in v]):3.0f}%  "
                      f"wrong but not flagged {wrong_and_sure}/{len(v)}")


async def digits(stt, workers):
    """Every real single digit in the CC0 test set."""
    pool = await SpeechPool.start(SpeechConfig(stt=stt, stt_workers=workers, stt_threads=2))
    noise = sf.read(SRC / "noise/STRAFFIC/ch01.wav", dtype="float32")[0]
    todo = [(i, r["label"], cond) for i, r in enumerate(pq.read_table(SRC / "digits/test.parquet", columns=["label"]).to_pylist()) for cond in CONDITIONS]
    cells = pq.read_table(SRC / "digits/test.parquet", columns=["audio"])["audio"].to_pylist()
    rows = [{"meta": True, "commit": git()}]

    async def worker(w):
        while todo:
            i, label, cond = todo.pop(0)
            x = _embedded(cells[i])
            loud = np.flatnonzero(np.abs(x) > np.abs(x).max() * 0.05)
            x = x[loud[0] : loud[-1] + 1] / np.abs(x).max() * 0.5
            ear = Ear(pool, f"digit-{w}")
            text, _ = await ear.hear(on_the_line(x, cond, noise, np.random.default_rng(i)), capturing=True)
            await ear.close()
            heard = " ".join(h.digits for h in find(text or ""))
            rows.append({"clip": i, "condition": cond, "said": label, "heard": text or "", "right": heard == "".join(normalise(label))})

    await asyncio.gather(*(worker(w) for w in range(workers * 2)))
    await pool.close()
    (OUT / "digits.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def engine(stt, threads=2):
    """Decision 31 changed how the last words are pushed out of the recogniser. The same clips both ways, one at a time."""
    from voice_agent.speech.engines import make_stt

    e, rows = make_stt(stt, threads), [{"meta": True, "commit": git()}]
    clips = [i for i in build() if i["source"] == "say"][::2]
    for n, i in enumerate(clips):
        for cond in CONDITIONS:
            for keep in ((False, True) if n % 2 else (True, False)):
                x, s = clip(i, cond)[: i["eos"] + SR // 5], e.open()  # voice detection reacts 0.2 s after the last word
                for k in range(0, len(x), 1280):
                    e.feed(s, x[k : k + 1280])
                t0 = time.perf_counter()
                e.flush_silence(s)
                if not keep:
                    s.input_finished()
                e.run([s])
                text = e.text(s)
                ms = (time.perf_counter() - t0) * 1000
                wrong, words = errors(i["text"], text)
                rows.append({"clip": i["id"], "condition": cond, "open": keep, "heard": text, "wrong": wrong, "words": words,
                             "exact": exact(i["kind"], i["expect"], text), "ms": round(ms, 1)})
    (OUT / "engine.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


# --- the report


def lower(k, n):
    """One-sided 95% lower bound (Clopper-Pearson)."""
    return float(beta.ppf(0.05, k, n - k + 1)) if k else 0.0


def load_rows(name):
    lines = [json.loads(line) for line in (OUT / f"{name}.jsonl").read_text().splitlines()]
    return lines[0], sorted(lines[1:], key=lambda r: r["i"])


def passed(r):
    return r["by"] == "voice" and r["accepted"] == r["truth"] and r.get("as", r["kind"]) == r["kind"]  # older rows have no "as"


def gate_table(rows):
    body = []
    for kind in ("order", "phone"):
        for cond in CONDITIONS:
            v = [r for r in rows if r["kind"] == kind and r["condition"] == cond]
            k, n = sum(map(passed, v)), len(v)
            first = sum(passed(r) and r["after"] == "first" for r in v)
            wrong = sum(r["by"] == "voice" and not passed(r) for r in v)
            end = sum(r["accepted"] == r["truth"] for r in v)
            body.append([kind, cond.replace("_", " + "), f"{k}/{n}", f"{100 * k / n:.1f}%", f"{100 * lower(k, n):.1f}%", "**PASS**" if k / n >= 0.95 else "**FAIL**",
                         f"{100 * first / n:.1f}%", wrong, sum(r["after"] == "not captured" for r in v), f"{np.mean([r.get('exchanges', 0) for r in v]):.1f}",
                         f"{100 * end / n:.1f}%"])
    head = ["Number", "Line", "Right by voice", "Share", "95% lower bound", "Gate (95%)", "Right on first try", "Wrong but confirmed", "Never captured", "Exchanges",
            "Right in the end, with keypad"]
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(str, b)) + " |" for b in body)])


def styles(rows):
    """Right by voice, with and without a repeated digit (said as double or triple on the first try)."""
    out = []
    for label, want in (("has double or triple", True), ("no repeated digit", False)):
        v = [r for r in rows if bool("double" in r["first"] or "triple" in r["first"]) is want]
        out.append(f"{label}: first try {100 * np.mean([passed(r) and r['after'] == 'first' for r in v]):.0f}%, after the retry {100 * np.mean([passed(r) for r in v]):.1f}% of {len(v)}")
    return "; ".join(out)


def causes(rows):
    """What happened to the numbers that failed."""
    count = defaultdict(int)
    for r in rows:
        if not passed(r):
            count["a wrong number was confirmed" if r["by"] == "voice" else "went to the keypad after two misses" if r["after"] == "keypad" else
                  "capture never started" if r["after"] == "not captured" else "gave up"] += 1
    told = sum("kind_corrections" in r for r in rows)
    return (", ".join(f"{k}: {n}" for k, n in sorted(count.items(), key=lambda x: -x[1])) or "none") + f". Callers who had to correct the kind: {told}"


WHY = {
    "gate-260412": "It showed that a number misheard as too long was redacted and never asked for again.",
    "gate-780113": "Before the Acceptor's review, which found by reading that a doubtful reply such as \"I don't think that's right\" confirmed a number, "
                   "and that dates could start capture. These callers only give clear answers, so the gate could not have shown it.",
}


def earlier(names):
    out = ["## Earlier runs", "", "Each led to a fix, and every fix needed a new seed. All are kept here.", ""]
    for name in names:
        m, rows = load_rows(name)
        out += [f"Seed {m['seed']}, commit {m['commit']}: {sum(map(passed, rows))} of {len(rows)} right by voice. {WHY.get(name, '')}", "", gate_table(rows), ""]
    return out


def live():
    """The same dialogues as real WebRTC calls, from tools/numbers_live.py."""
    path = OUT / "live.jsonl"
    if not path.exists():
        return ["## Real WebRTC calls", "", "NOT RUN yet.", ""]
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    waits = [s["wait_s"] for r in rows for s in r["steps"]]
    bad = [r for r in rows if not passed(r)]
    return ["## Real WebRTC calls", "",
            f"{len(rows)} dialogues over real calls, with Smart Turn and real timing. Order numbers have the length each business states, which the gate does not assume.", "",
            f"- Right by voice: {len(rows) - len(bad)} of {len(rows)}. " + ("; ".join(f"{r['kind']} {r['truth']} ({r['condition']}): {r['by']}" for r in bad) or "None ended differently") + ".",
            f"- Time to a finished number: median {np.median([r['seconds'] for r in rows]):.0f} s, longest {max(r['seconds'] for r in rows):.0f} s.",
            f"- Wait for each answer: p50 {np.percentile(waits, 50):.2f} s, p95 {np.percentile(waits, 95):.2f} s.", ""]


def report(gate, misses, first=()):
    meta, rows = load_rows(gate)
    extra = [*live(), *(earlier(first) if first else [])]
    L = ["# Spoken numbers", "",
         f"SIMULATED. Seed {meta['seed']}, capture code at commit {meta['commit']}, speech to text {meta['stt']}. 200 order and 200 phone numbers, each on a clean 8 kHz phone "
         f"line and with traffic noise at {SNR_DB} dB. The callers are macOS `say` voices (Aman, Tara, Rishi).", "",
         "The dialogues use the product's voice detection, speech stream, redaction and capture logic, but not the live call's waiting and turn-ending (decisions 34, 43 to 45). "
         "Only the real calls below cover that, and they are few.", "", "**A pass here does not close the SPEC 12 gate.** NOT RUN: real callers' voices, people noticing a wrong read-back, people using the keypad, and phone keys.", "",
         "## The gate", "", "Right by voice: the number accepted after the read-back and at most one spoken retry is exactly the true one. Keypad entries never count.", "", gate_table(rows), "",
         f"- {styles(rows)}.", f"- Failures: {causes(rows)}.", ""]
    if misses and (OUT / f"{misses}.jsonl").exists():
        m, r2 = load_rows(misses)
        L += [f"## If the caller misses {100 * m['misses']:.0f}% of wrong read-backs", "", f"Seed {m['seed']}, commit {m['commit']}.", "", gate_table(r2), ""]
    if (OUT / "pauses.jsonl").exists():
        L += ["## One recogniser stream per turn, before and after (decision 31)", "",
              "60 numbers a row, every digit said alone with 0.3 to 1 s between. 'Real voices' joins single digits from different real Indian speakers, so no real caller sounds like it; it is a stress test.",
              "'Before' restarts the recogniser at every pause. 'After' keeps one stream and reads it a last time at the end.", "",
              "| Voices | Line | Before: exact | After: exact | After: wrong, and not noticed as damaged |", "|---|---|---|---|---|"]
        m, *p = [json.loads(line) for line in (OUT / "pauses.jsonl").read_text().splitlines()]
        L.insert(-3, f"Seed {m['seed']}, commit {m['commit']}.")
        for source in dict.fromkeys(r["source"] for r in p):
            for cond in CONDITIONS:
                pick = [[r["exact"] for r in p if (r["source"], r["condition"], r["before"]) == (source, cond, b)] for b in (True, False)]
                missed = sum(not r["exact"] and not r["damaged"] for r in p if (r["source"], r["condition"], r["before"]) == (source, cond, False))
                L.append(f"| {source} | {cond.replace('_', ' + ')} | {100 * np.mean(pick[0]):.0f}% | {100 * np.mean(pick[1]):.0f}% | {missed} of {len(pick[1])} |")
        L += ["", "A number that is wrong but not noticed as damaged gets read back, so only the caller's 'no' stops it.", ""]
    if (OUT / "engine.jsonl").exists():
        m, *r = [json.loads(line) for line in (OUT / "engine.jsonl").read_text().splitlines()]
        L += ["## What reading without closing the stream costs (P1.3 item 22)", "", f"Commit {m['commit']}. The P0.2 number and sentence clips, 8 kHz. One clip at a time for the timing.", "",
              "| Line | Stream closed: words wrong | Stream kept open: words wrong | Closed: exact | Open: exact | Closed: p50 / p95 ms | Open: p50 / p95 ms |", "|---|---|---|---|---|---|---|"]
        for c in CONDITIONS:
            side = [[x for x in r if x["condition"] == c and x["open"] is o] for o in (False, True)]
            L.append(f"| {c.replace('_', ' + ')} | " + " | ".join(
                [f"{100 * sum(x['wrong'] for x in v) / sum(x['words'] for x in v):.1f}%" for v in side] + [f"{100 * np.mean([x['exact'] for x in v]):.0f}%" for v in side]
                + [f"{np.percentile([x['ms'] for x in v], 50):.0f} / {np.percentile([x['ms'] for x in v], 95):.0f}" for v in side]) + " |")
        L.append("")
    if (OUT / "digits.jsonl").exists():
        m, *r = [json.loads(line) for line in (OUT / "digits.jsonl").read_text().splitlines()]
        L += ["## Real single digits, one word per clip", "", f"Every clip of the CC0 test set, real Indian speakers, through the product's voice detection and stream. Commit {m['commit']}.", "",
              "| Line | Clips | Right | Nothing heard | Wrong |", "|---|---|---|---|---|"]
        for c in CONDITIONS:
            v = [x for x in r if x["condition"] == c]
            empty, right = sum(not x["heard"] for x in v), sum(x["right"] for x in v)
            L.append(f"| {c.replace('_', ' + ')} | {len(v)} | {right} | {empty} | {len(v) - right - empty} |")
    L += ["", *extra, "## Raw files", "", *(f"- `{f.relative_to(ROOT)}` {hashlib.sha256(f.read_bytes()).hexdigest()}" for f in sorted(OUT.glob("*.jsonl"))
                                            if f.stem in (gate, misses, *first, "pauses", "live", "engine", "digits")), ""]
    REPORT.write_text("\n".join(L))
    print("wrote", REPORT.relative_to(ROOT))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["run", "pauses", "digits", "engine", "report"])
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--gate", help="report: name of the gate run")
    p.add_argument("--first", nargs="*", default=[], help="report: names of earlier gate runs to keep on record")
    p.add_argument("--gate-misses", help="report: name of the run with an inattentive caller")
    p.add_argument("--count", type=int, default=200, help="numbers of each kind")
    p.add_argument("--stt", default="nemotron-560ms")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--misses", type=float, default=0.0, help="share of wrong read-backs the caller fails to notice")
    p.add_argument("--name", help="file name under bench/out/numbers")
    a = p.parse_args()
    if a.what == "report":
        report(a.gate, a.gate_misses, a.first)
        return
    if a.what == "digits":
        asyncio.run(digits(a.stt, a.workers))
        return
    if a.what == "engine":
        engine(a.stt)
        return
    if a.what == "pauses":
        asyncio.run(pauses(a.seed, a.stt, a.workers))
        return
    name = a.name or f"gate-{a.seed}{'-misses' if a.misses else ''}"
    asyncio.run(run(a.seed, a.count, a.stt, a.workers, a.misses, name))
    meta, rows = load_rows(name)
    print(meta)
    print(gate_table(rows))


if __name__ == "__main__":
    main()
