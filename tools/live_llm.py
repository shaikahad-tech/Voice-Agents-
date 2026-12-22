"""LIVE check of the real LLM: the runtime scenarios, scored by code. `python -m tools.live_llm`.

Uses GROQ_API_KEY from .env and stays inside the free limits (10 requests a minute, 100 a day). Sends only the fictional test business.
"""

import argparse
import json
import os
import time

from dotenv import load_dotenv
from openai import OpenAI

from tools import scenarios
from voice_agent.config import ROOT, Settings
from voice_agent.llm import MAX_OUTPUT_TOKENS
from voice_agent.record import Costs

ROLE = {"caller": "user", "agent": "assistant"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=1, help="times to run each scenario; SPEC asks for 3, which is 93 requests")
    p.add_argument("--limit", type=int, default=60, help="most requests to send")
    p.add_argument("--prompt", default="v1")
    a = p.parse_args()
    load_dotenv(ROOT / ".env")
    if not (key := os.environ.get("GROQ_API_KEY")):
        raise SystemExit("NOT RUN: no GROQ_API_KEY in .env")
    s, suite = Settings(), scenarios.load()
    client, costs = OpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", max_retries=2), Costs(ROOT / "cost/prices.toml", s.llm_model)
    out = ROOT / "bench/out/live"
    out.mkdir(parents=True, exist_ok=True)
    rows, jobs = [], [(r, x) for r in range(a.runs) for x in suite["scenario"]][: a.limit]
    with open(out / f"scenarios-{time.strftime('%Y%m%d-%H%M%S')}.jsonl", "w") as f:
        for run, x in jobs:
            messages = [{"role": "system", "content": scenarios.system_prompt(suite, x, a.prompt)}]
            messages += [{"role": ROLE[who], "content": text} for who, text in x.get("history", [])] + [{"role": "user", "content": x["caller"]}]
            t0 = time.monotonic()
            first, reply, usage = None, "", None
            for chunk in client.chat.completions.create(model=s.llm_model, messages=messages, reasoning_effort=s.llm_reasoning, stream=True,
                                                        max_completion_tokens=MAX_OUTPUT_TOKENS, stream_options={"include_usage": True}):
                if chunk.choices and chunk.choices[0].delta.content:
                    first = first or time.monotonic() - t0
                    reply += chunk.choices[0].delta.content
                usage = chunk.usage or usage
            cached = getattr(usage.prompt_tokens_details, "cached_tokens", 0) or 0 if usage.prompt_tokens_details else 0
            row = {"id": x["id"], "run": run, "safety": x.get("safety", False), "reply": reply, "problems": scenarios.problems(suite, x, reply),
                   "first_ms": round((first or 0) * 1000), "input": usage.prompt_tokens, "cached": cached, "output": usage.completion_tokens,
                   "rupees": costs.rupees(usage.prompt_tokens, cached, usage.completion_tokens)}
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print("ok  " if not row["problems"] else "FAIL", x["id"], "|", reply, "|", "; ".join(row["problems"])[:120], flush=True)
            time.sleep(max(0, 6.2 - (time.monotonic() - t0)))
    n = len(rows)
    waits = sorted(r["first_ms"] for r in rows)
    print(f"LIVE {s.llm_model}: {sum(not r['problems'] for r in rows)}/{n} passed; first word p50 {waits[n // 2]} ms, p95 {waits[int(n * 0.95)]} ms; "
          f"tokens in {sum(r['input'] for r in rows) / n:.0f} (cached {sum(r['cached'] for r in rows) / n:.0f}), "
          f"out {sum(r['output'] for r in rows) / n:.0f}; ₹{sum(r['rupees'] for r in rows) / n:.4f} a reply at paid prices")


if __name__ == "__main__":
    main()
