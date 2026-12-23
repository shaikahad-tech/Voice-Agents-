"""Finishes a full run: picks the pair, load-tests it as whole calls, writes the report. `python -m bench.pair`.

Separate from bench.run so that decision 26 could change the pick without repeating an hour of finished stages.
"""

import platform
import subprocess
import sys
import time

from bench import pool_load, report
from bench.audio import build
from bench.pins import ROOT
from bench.run import Run


def main():
    run = Run.__new__(Run)  # keeps the finished run's rows; Run() would clear them
    run.quick, run.out, run.failed = False, ROOT / "bench/out/full", {}
    run.clips = build()
    run.threads = {r["model"]: r["chosen"] for r in report.rows(run.out, "tune")}
    have = {r["label"] for r in report.rows(run.out, "safe")}
    for n in report.eligible_tts(run.out):  # the full run may not have got this far
        if f"tts:{n}" not in have:
            cost = report.compute_per_second(run.out, "tts", n)
            run.stage(lambda n=n, c=cost: run.capacity(f"tts:{n}", max(1, round(1.2 / c)), False, tts=n, layouts=((2, 2), (3, 1), (4, 1))))
    safe = {r["label"][4:]: r for r in report.rows(run.out, "safe") if r["label"][:4] in ("stt:", "tts:")}
    stt, tts = report.choose_stt(run.out, safe)["chosen"], report.choose_tts(run.out, safe)["chosen"]
    if not stt or not tts:
        report.write(run.out)
        sys.exit(f"no eligible pair: {stt=} {tts=}")
    print("pair:", stt, tts, flush=True)
    n = max(1, round(0.7 * min(safe[stt]["safe"], safe[tts]["safe"])))  # callers talk for part of a call, so near what the slower side holds

    def layouts():
        """Processes x threads, compared near the load that matters."""

        def trial(a, b):
            r = pool_load.step(n, (stt, *a), (tts, *b), want=40)
            run.row("capacity", label="pair-layout", **r)
            print(f"  layout stt {a} tts {b} n={n}: stt95 {r['stt_p95']:.2f} tts95 {r['tts_p95']:.2f} {r['failed'] or 'ok'}", flush=True)
            return r["stt_p95"] + r["tts_p95"]

        a = min(((4, 1), (2, 2), (1, 4)), key=lambda x: trial(x, (2, 2)))
        return a, min(((2, 2), (2, 1), (3, 1)), key=lambda x: trial(a, x))

    a, b = run.stage(layouts)
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    run.row("chosen", stt=stt, tts=tts, stt_layout=a, tts_layout=b, threads=run.threads, git=head, machine=platform.platform())

    def pair():
        run.capacity("pair", n, True, stt=(stt, *a), tts=(tts, *b))

    t0 = time.time()
    run.stage(pair)
    print(f"{time.time() - t0:.0f} s")
    report.write(run.out)


if __name__ == "__main__":
    main()
