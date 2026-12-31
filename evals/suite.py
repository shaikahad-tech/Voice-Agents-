"""Run a Pipecat Evals manifest through the library (EvalManifest + EvalSuite), not the `pipecat eval` CLI.

The CLI (`python -m pipecat.evals`) imports pipecat.cli, which needs the `questionary` package from the
`pipecat-ai[cli]` extra; this project's .venv does not have it. EvalSuite.run is the same engine the CLI drives
(pipecat/evals/suite.py): one bot process per run, the harness in a subprocess, results.jsonl and per-run logs.

    python evals/suite.py MANIFEST --name NAME [--repeat N] [--concurrency N] [--scenario NAME] [--timeout S]

Run it through evals/run.sh, which decides whether a model may be called.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from pipecat.evals.session import EvalSessionParams
from pipecat.evals.suite import EvalManifest, EvalSuite


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("manifest", type=Path)
    p.add_argument("--name", required=True)
    p.add_argument("--repeat", type=int)
    p.add_argument("--concurrency", type=int)
    p.add_argument("--scenario")
    p.add_argument("--timeout", type=int, default=60, help="seconds for an expectation without its own within_ms")
    a = p.parse_args()

    manifest = EvalManifest.load(a.manifest, repeat=a.repeat, concurrency=a.concurrency)
    suite = EvalSuite(manifest)
    runs = suite.filter(scenario=a.scenario)
    if not runs:
        print("no runs match", file=sys.stderr)
        return 1
    run_dir = (manifest.runs_dir or Path("eval-runs")) / a.name

    @suite.event_handler("on_update")
    def on_update(suite, run):  # noqa: ARG001
        if run.status == "done":
            verdict = "error" if run.error else ("pass" if run.result is not None and run.result.passed else "fail")
            print(f"{verdict:5} {run.scenario} #{run.attempt} ({(run.duration_ms or 0) / 1000:.1f} s)"
                  + (f": {run.error}" if run.error else ""), flush=True)

    print(f"{len(runs)} runs, concurrency {manifest.concurrency}, into {run_dir}", flush=True)
    asyncio.run(suite.run(run_dir / "logs", results_path=run_dir / "results.jsonl",
                          params=EvalSessionParams(default_timeout_ms=a.timeout * 1000)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
