"""Finishes a full run: picks the pair, load-tests it as whole calls, writes the report. `python -m bench.pair`.

Separate from bench.run so that decision 26 could change the pick without repeating an hour of finished stages.
"""

import sys
import time

from bench import report
from bench.audio import build
from bench.pins import ROOT
from bench.run import Run


def main():
    run = Run.__new__(Run)  # keeps the finished run's rows; Run() would clear them
    run.quick, run.out, run.failed = False, ROOT / "bench/out/full", {}
    run.clips = build()
    run.threads = {r["model"]: r["chosen"] for r in report.rows(run.out, "tune")}
    safe = {r["label"][4:]: r for r in report.rows(run.out, "safe") if r["label"][:4] in ("stt:", "tts:")}
    stt, tts = report.choose_stt(run.out, safe)["chosen"], report.choose_tts(run.out, safe)["chosen"]
    if not stt or not tts:
        report.write(run.out)
        sys.exit(f"no eligible pair: {stt=} {tts=}")
    print("pair:", stt, tts, flush=True)
    run.row("chosen", stt=stt, tts=tts, stt_layout=safe[stt]["layout"], tts_layout=safe[tts]["layout"], threads=run.threads)

    def pair():
        # Each caller talks for about a third of a call, so start near what the slower side holds.
        start = max(1, round(0.7 * min(safe[stt]["safe"], safe[tts]["safe"])))
        run.capacity("pair", start, True, stt=(stt, *safe[stt]["layout"]), tts=(tts, *safe[tts]["layout"]))

    t0 = time.time()
    run.stage(pair)
    print(f"{time.time() - t0:.0f} s")
    report.write(run.out)


if __name__ == "__main__":
    main()
