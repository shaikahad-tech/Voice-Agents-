"""Speech benchmark. `python -m bench.run full|quick|linux`. Raw rows go to bench/out/<mode>/*.jsonl."""

import argparse
import json
import multiprocessing as mp
import os
import platform
import resource
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import soundfile as sf

from bench import load, pool_load, report
from bench.audio import CONDITIONS, SR, build
from bench.audio import load as clip
from bench.engines import EXPECTED_FAILURES, STT, TTS, clauses, make_stt, make_tts, native_log, trim_lead
from bench.pins import ROOT, fetch, versions
from bench.score import dropped, errors, exact
from bench.texts import tts_texts

ctx = mp.get_context("spawn")
clock = time.perf_counter
CLIP_TIMEOUT = 60


class Remote:
    """One engine in its own process: clean memory figures, and a crash cannot take the run down."""

    def __init__(self, *args):
        self.pipe, child = ctx.Pipe()
        self.p = ctx.Process(target=_serve, args=(child, args), daemon=True)
        self.p.start()
        child.close()
        self.load_s = self._reply()

    def _reply(self, timeout=300):
        if not self.pipe.poll(timeout):
            self.close()
            raise RuntimeError(f"no answer in {timeout} s")
        try:
            ok, value = self.pipe.recv()
        except EOFError:
            self.p.join()
            raise RuntimeError(f"engine process died, exit code {self.p.exitcode}") from None
        if not ok:
            raise RuntimeError(value)
        return value

    def __call__(self, job, *args, timeout=CLIP_TIMEOUT):
        self.pipe.send((job, args))
        return self._reply(timeout)

    def close(self):
        self.p.kill()
        self.p.join()


def _serve(pipe, args):
    kind, name, threads = args
    try:
        t0 = clock()
        engine = make_stt(name, threads) if kind == "stt" else make_tts(name, threads)
        pipe.send((True, clock() - t0))
        while True:
            job, a = pipe.recv()
            pipe.send((True, JOBS[job](engine, *a)))
    except EOFError:
        pass
    except Exception as e:  # reported as a FAILED row by the parent
        pipe.send((False, f"{type(e).__name__}: {e}"))


def transcribe(e, x, pace):
    """pace: 'fast', 'virtual' (measured compute, simulated arrival) or 'real'. Returns (text, latency after the last sample, compute)."""
    s, done, busy, start = e.open(), 0.0, 0.0, clock()
    for k in range(0, len(x), load.CHUNK):
        piece = x[k : k + load.CHUNK]
        arrival = (k + len(piece)) / SR
        if pace == "real":
            time.sleep(max(0, start + arrival - clock()))
        t0 = clock()
        e.feed(s, piece)
        dt = clock() - t0
        busy += dt
        done = max(done, arrival) + dt
    t0 = clock()
    text = e.finish(s)
    end = clock()
    eos = len(x) / SR
    return text, (end - start - eos if pace == "real" else max(done, eos) + end - t0 - eos), busy + end - t0


def speak(e, text, path=None):
    chunks, audio, t0 = [], [], clock()

    def emit(c):
        loud = np.flatnonzero(np.abs(c) > 0.01)
        chunks.append((len(c) / e.sr, loud[0] / e.sr if len(loud) else None, clock()))
        audio.append(c)

    parts, first_part_done = clauses(text) if e.splits else [text], None
    with native_log() as log:
        for p in parts:
            e.synth(p, trim_lead(emit, e.sr))
            first_part_done = first_part_done or clock()
    total = clock() - t0
    if not chunks:
        raise RuntimeError("no audible audio")
    first, gaps, _ = load.playback(t0, chunks)
    x = np.concatenate(audio)
    if path:
        sf.write(path, x, e.sr)
    return {"first_s": first, "total_s": total, "audio_s": len(x) / e.sr, "underruns": gaps,
            "callbacks_s": [round(c[2] - t0, 4) for c in chunks], "streams": chunks[0][2] < first_part_done - 0.005,
            "skipped": [ln.split("skipped:")[1].strip(" '") for ln in log if "skipped:" in ln]}


def peak_mb(_e):
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1e6 if sys.platform == "darwin" else 1e3)


JOBS = {"transcribe": transcribe, "speak": speak, "peak": peak_mb}


def commit():
    """(commit, whether the benchmark had uncommitted changes). The Linux container has no git, so it is told."""
    if told := os.environ.get("BENCH_COMMIT"):
        return told, False
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, cwd=ROOT).stdout.strip()  # noqa: E731
    return git("rev-parse", "HEAD"), bool(git("status", "--porcelain", "bench", "voice_agent", "DECISIONS.md"))


class Run:
    def __init__(self, mode):
        self.quick, self.out = mode == "quick", ROOT / "bench/out" / mode
        self.out.mkdir(parents=True, exist_ok=True)
        for f in self.out.glob("*.jsonl"):
            f.unlink()
        self.failed, self.threads = {}, {}
        git, dirty = commit()
        self.row("meta", git=git, dirty=dirty, mode=mode, platform=platform.platform(), machine=platform.machine(),
                 versions=versions(), provider="cpu", date=time.strftime("%Y-%m-%d"))
        self.clips = build()

    def row(self, file, **data):
        with open(self.out / f"{file}.jsonl", "a") as f:
            f.write(json.dumps(data) + "\n")

    def fail(self, name, stage, error):
        self.failed[name] = str(error)
        self.row("failed", model=name, stage=stage, error=str(error), expected=name in EXPECTED_FAILURES)
        print(f"FAILED {name} in {stage}: {error}", flush=True)

    def stage(self, fn, *a):
        t0 = time.time()
        result = fn(*a)
        self.row("stages", stage=fn.__name__.strip("<>"), seconds=round(time.time() - t0, 1))
        print(f"{fn.__name__}: {time.time() - t0:.0f} s", flush=True)
        return result

    def alive(self, names):
        return [n for n in names if n not in self.failed]

    # --- speech to text
    def tune(self):
        sample = [c for c in self.clips if c["source"] == "say"][::24]
        for kind, names in (("stt", STT), ("tts", TTS)):
            for name in self.alive(names):
                best = {}
                try:
                    for th in (1, 2, 4):
                        r = Remote(kind, name, th)
                        if kind == "stt":
                            got = [r("transcribe", clip(c, "phone")[: c["eos"]], "virtual")[1] for c in [sample[0], *sample]][1:]
                        else:
                            got = [r("speak", t)["first_s"] for t in tts_texts()[:4]][1:]
                        best[th] = float(np.median(got))
                        r.close()
                    # Fewest threads within 10% of the fastest: spare cores carry other calls.
                    self.threads[name] = min(t for t, v in best.items() if v <= min(best.values()) * 1.1)
                    self.row("tune", model=name, median_s=best, chosen=self.threads[name])
                except Exception as e:
                    self.fail(name, "tune", e)

    def accuracy(self):
        """Not a timing test, so models run side by side."""
        clips = self.clips[::70] if self.quick else self.clips

        def job(a):
            name, cond = a
            try:
                r = Remote("stt", name, 2 if name.startswith("moonshine") else 1)  # one thread wastes least when many run at once
                for c in clips:
                    text = r("transcribe", clip(c, cond), "fast")[0]
                    wrong, words = errors(c["text"], text)
                    self.row(f"accuracy-{name}-{cond}", model=name, condition=cond, clip=c["id"], source=c["source"], kind=c["kind"],
                             reference=c["text"], heard=text, wrong=wrong, words=words, exact=exact(c["kind"], c["expect"], text))
                r.close()
            except Exception as e:
                self.fail(name, f"accuracy-{cond}", e)

        with ThreadPoolExecutor(5) as pool:
            list(pool.map(job, [(n, c) for c in CONDITIONS for n in self.alive(STT)]))

    def odd_inputs(self):
        raw = (ROOT / "bench/audio/clips/phone/say000.wav").read_bytes()
        cut = self.out / "truncated.wav"
        cut.write_bytes(raw[: len(raw) // 2 + 1])
        rng = np.random.default_rng(4)
        odd = {"digital_silence": np.zeros(SR * 5, "float32"), "room_noise": rng.normal(0, 0.003, SR * 5).astype("float32"),
               "truncated_file": sf.read(cut, dtype="float32")[0]}
        for name in self.alive(STT):
            try:
                r = Remote("stt", name, 2)
                for what, x in odd.items():
                    self.row("odd", model=name, input=what, heard=r("transcribe", x, "fast")[0])
                r.close()
            except Exception as e:
                self.fail(name, "odd_inputs", e)

    def latency(self, names=None):
        say = [c for c in self.clips if c["source"] == "say"]
        subset = [c for i in range(4) for c in say[i * 30 : i * 30 + (1 if self.quick else 10)]]
        engines = {}
        for n in self.alive(names or STT):
            try:
                engines[n] = Remote("stt", n, self.threads.get(n, 2))
                engines[n]("transcribe", clip(subset[0], "phone"), "fast")
            except Exception as e:
                self.fail(n, "latency", e)
        for rnd in range(1 if self.quick else 5):
            for pace, clips in (("virtual", subset), ("real", subset[:: 2 if self.quick else 5] if rnd == 0 else [])):
                for c in clips:
                    x = clip(c, "phone")[: c["eos"]]
                    for n in self.alive(engines):  # alternates between models on every clip
                        try:
                            text, lag, busy = engines[n]("transcribe", x, pace)
                            self.row("latency", model=n, round=rnd, pace=pace, clip=c["id"], kind=c["kind"], latency_s=lag, compute_s=busy,
                                     audio_s=len(x) / SR, heard=text, exact=exact(c["kind"], c["expect"], text))
                        except Exception as e:
                            self.fail(n, "latency", e)
        for n, r in engines.items():
            if n not in self.failed:
                self.row("memory", model=n, peak_mb=r("peak"), load_s=r.load_s, threads=self.threads.get(n, 2))
            r.close()

    # --- text to speech
    def speech(self, names=None):
        texts = tts_texts()[:: 10 if self.quick else 1]
        engines, wavs = {}, self.out / "tts"
        wavs.mkdir(exist_ok=True)
        for n in self.alive(names or TTS):
            try:
                engines[n] = Remote("tts", n, self.threads.get(n, 2))
                self.row("tts", model=n, round=-1, cold=True, text=texts[0], **engines[n]("speak", texts[0]))
            except Exception as e:
                self.fail(n, "speech", e)
        for rnd in range(1 if self.quick else 5):
            for i, t in enumerate(texts):
                for n in self.alive(engines):
                    try:
                        path = str(wavs / f"{n}-{i:02}.wav") if rnd == 0 else None
                        self.row("tts", model=n, round=rnd, cold=False, index=i, text=t, **engines[n]("speak", t, path))
                    except Exception as e:
                        self.fail(n, "speech", e)
        for n, r in engines.items():
            if n not in self.failed:
                self.row("memory", model=n, peak_mb=r("peak"), load_s=r.load_s, threads=self.threads.get(n, 2))
            r.close()

    def check_words(self, stt, names=TTS):
        import soxr

        r = Remote("stt", stt, 2)
        for n in self.alive(names):
            for i, t in enumerate(tts_texts()[:: 10 if self.quick else 1]):
                x, sr = sf.read(self.out / "tts" / f"{n}-{i:02}.wav", dtype="float32")
                heard = r("transcribe", np.pad(soxr.resample(x, sr, SR), SR // 2), "fast")[0]
                wrong, words = errors(t, heard)
                self.row("words", model=n, text=t, heard=heard, wrong=wrong, words=words, missing=dropped(t, heard), judge=stt)
        r.close()

    # --- capacity
    def capacity(self, label, start, exact_step, stt=None, tts=None, layouts=((1, 4),)):
        """Highest n that passes twice with the next step failing. Generator faults are retried, never counted."""

        def once(n, layout, want=100):
            side = {"stt": (stt, *layout) if stt and not tts else stt, "tts": (tts, *layout) if tts and not stt else tts}
            for attempt in range(3):
                r = (pool_load if stt and tts else load).step(n, **side, want=want, seed=attempt + 1)  # whole calls use the product's pool
                self.row("capacity", label=label, **r)
                print(f"  {label} n={n} {layout} stt95={r['stt_p95']} tts95={r['tts_p95']} gaps={r['underruns']} cores={r['cores_used']:.1f} "
                      f"{'PASS' if r['passed'] else r['failed']}{'' if r['generator_ok'] else ' (generator late, retry)'}", flush=True)
                if r["generator_ok"]:
                    return r
            raise RuntimeError("load generator never kept time")

        if self.quick:
            return once(2, layouts[0], want=2)
        layout = layouts[0]
        if len(layouts) > 1:  # tune processes x threads at the predicted load
            trial = {la: once(start, la, want=40) for la in layouts}
            layout = min(trial, key=lambda la: (trial[la]["stt_p95"] or 0) + (trial[la]["tts_p95"] or 0))
        grow = lambda n: max(1, 1 if exact_step else round(n * 0.12))  # noqa: E731
        n, seen = max(1, start), {}
        while n > 0:
            seen[n] = once(n, layout)["passed"]
            if seen[n]:
                up = n + grow(n)
                if up not in seen:
                    seen[up] = once(up, layout)["passed"]
                if seen[up]:
                    n = up
                    continue
                if once(n, layout)["passed"]:
                    break
                seen[n] = False
            n = max((k for k, v in seen.items() if v and k < n), default=n - grow(n))
        up = n + grow(n)
        self.row("safe", label=label, stt=stt, tts=tts, layout=layout, safe=max(n, 0), first_failing=up if up in seen else None)
        return {"safe": max(n, 0), "layout": layout}


def main():
    a = argparse.ArgumentParser()
    a.add_argument("mode", choices=["full", "quick", "linux"])
    args = a.parse_args()
    fetch() if args.mode != "linux" else None
    run = Run(args.mode)
    if args.mode == "linux":
        return linux(run)
    if run.quick:  # proves the stages work; its timings are never used, so they may overlap
        with ThreadPoolExecutor(4) as pool:
            for f in [pool.submit(run.stage, fn) for fn in (run.accuracy, run.odd_inputs, run.latency, run.speech)]:
                f.result()
    else:
        for fn in (run.tune, run.accuracy, run.odd_inputs, run.latency, run.speech):
            run.stage(fn)
    pick = report.choose_stt(run.out, set())
    run.stage(run.check_words, pick["best"] or "nemotron-560ms")

    def alone():
        safe = {}
        if run.quick:

            def one(job):
                side, n = job
                try:
                    run.capacity(f"{side}:{n}", 2, False, layouts=((1, 2),), **{side: n})
                except Exception as e:
                    run.fail(n, "capacity", e)

            with ThreadPoolExecutor(4) as pool:
                list(pool.map(one, [("stt", n) for n in run.alive(STT)] + [("tts", n) for n in run.alive(TTS)]))
            return safe
        for n in report.eligible_stt(run.out):
            cost = report.compute_per_second(run.out, "latency", n)
            try:
                safe[n] = run.capacity(f"stt:{n}", max(1, round(3 / cost)), False, stt=n, layouts=((1, 4), (2, 2), (4, 1)))
            except Exception as e:
                run.fail(n, "capacity", e)
        for n in report.eligible_tts(run.out):
            cost = report.compute_per_second(run.out, "tts", n)
            try:
                safe[n] = run.capacity(f"tts:{n}", max(1, round(2 / cost)), False, tts=n, layouts=((2, 2), (3, 1), (4, 1)))
            except Exception as e:
                run.fail(n, "capacity", e)
        return safe

    safe = run.stage(alone)
    if not run.quick:
        stt = report.choose_stt(run.out, safe)["chosen"]
        tts = report.choose_tts(run.out, safe)["chosen"]
        if stt and tts:
            run.row("chosen", stt=stt, tts=tts, stt_layout=safe[stt]["layout"], tts_layout=safe[tts]["layout"], threads=run.threads)

            def pair():
                start = max(1, round(0.4 * min(safe[stt]["safe"] / 0.35, safe[tts]["safe"] / 0.35)))
                run.capacity("pair", start, True, stt=(stt, *safe[stt]["layout"]), tts=(tts, *safe[tts]["layout"]))

            run.stage(pair)
    report.write(run.out)
    unexpected = set(run.failed) - EXPECTED_FAILURES
    print("done", "FAILED: " + ", ".join(unexpected) if unexpected else "")
    sys.exit(bool(unexpected))


def linux(run):
    """The chosen pair only, inside python:3.12-slim."""
    full = ROOT / "bench/out/full"
    chosen = report.rows(full, "chosen")[-1]
    run.threads = chosen["threads"]
    run.stage(lambda: run.latency([chosen["stt"]]))
    run.stage(lambda: run.speech([chosen["tts"]]))
    run.stage(lambda: run.check_words(chosen["stt"], [chosen["tts"]]))
    mac = next(r for r in report.rows(full, "safe") if r["label"] == "pair")["safe"]
    run.capacity("pair", max(1, mac), True, stt=(chosen["stt"], *chosen["stt_layout"]), tts=(chosen["tts"], *chosen["tts_layout"]))
    report.write(full)


if __name__ == "__main__":
    main()
