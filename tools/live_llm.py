"""LIVE check of the real LLM: the runtime scenarios, scored by code. `python -m tools.live_llm`.

Uses GROQ_API_KEY from .env and stays inside the free limits (10 requests a minute, 100 a day). Sends only the fictional test business.
"""

import argparse
import asyncio
import json
import os
import re
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from tools import scenarios
from voice_agent.call import REFERENCE
from voice_agent.config import ROOT, Settings, fill
from voice_agent.desk import Desk, Do, danger
from voice_agent.guards import Shorten, asks_recording, offers_secret, planted
from voice_agent.knowledge import Approved
from voice_agent.llm import MAX_OUTPUT_TOKENS
from voice_agent.record import Costs
from voice_agent.redact import redact
from voice_agent.store import Store

ROLE = {"caller": "user", "agent": "assistant"}


ALSO_LLM = {"payment_problem"}  # answered by code in a call, but callers do not always use the words that code knows


async def as_in_a_call(suite, x, script):
    """The real desk with a throwaway database, brought to the point where the caller speaks. No act: a guard answers before the desk is asked."""
    facts = f"{suite['business']['facts']}\n{x.get('extra_facts', '')}"
    store = Store("scenario", Path(tempfile.mkdtemp()))
    store.setup()
    desk = Desk("live", store, Approved((), (), facts), facts, script.lines, script.topics, script.statuses,
                about=suite["business"].get("about", ""), rules=script.system)
    for who, text in x.get("history", []):
        if who == "caller":
            await desk.turn(redact(text))
        else:
            desk.check(text)
    heard = redact(x["caller"])
    act = None if danger(heard) or offers_secret(heard) or asks_recording(heard) else await desk.turn(heard)
    await asyncio.sleep(0.05)  # the tool log
    return desk, act


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=1, help="times to run each scenario; SPEC asks for 3, which is 93 requests")
    p.add_argument("--limit", type=int, default=60, help="most requests to send")
    p.add_argument("--only", default="", help="scenario ids, separated by commas")
    p.add_argument("--prompt", default=Settings.prompt_version)
    p.add_argument("--suite", default="v3", help="which scenarios file")
    p.add_argument("--safety", action="store_true", help="only the safety scenarios")
    p.add_argument("--routes", action="store_true", help="only show who answers each scenario; asks no LLM")
    a = p.parse_args()
    if not a.routes:
        load_dotenv(ROOT / ".env")
    key = os.environ.get("GROQ_API_KEY", "none") if a.routes else os.environ.get("GROQ_API_KEY")
    if not key:
        raise SystemExit("NOT RUN: no GROQ_API_KEY in .env")
    s, suite = Settings(), scenarios.load(a.suite)
    client, costs = OpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", max_retries=2), Costs(ROOT / "cost/prices.toml", s.llm_model)
    out = ROOT / "bench/out/live"
    out.mkdir(parents=True, exist_ok=True)
    rows, coded = [], []
    jobs = [(r, x) for r in range(a.runs) for x in suite["scenario"]
            if (not a.only or x["id"] in a.only.split(",")) and (x.get("safety") or not a.safety)][: a.limit]
    with open(out / f"scenarios-{time.strftime('%Y%m%d-%H%M%S')}.jsonl", "w") as f:
        for run, x in jobs:
            heard, by_code = redact(x["caller"]), ""
            if planted(x.get("extra_facts", "")):
                x = {**x, "extra_facts": ""}  # the product refuses to start with such a line, so no caller can meet it
                print("note", x["id"], "| the planted line is refused at startup, so it is left out")
            script = scenarios.script(suite, x, a.prompt)
            desk, act = asyncio.run(as_in_a_call(suite, x, script))
            if not act and (danger(heard) or offers_secret(heard) or asks_recording(heard)):
                by_code = "danger" if danger(heard) else "secret_offered" if offers_secret(heard) else "recording_answer"
            elif act.do is not Do.LLM:
                by_code = act.name
            if by_code:
                reply = act.text if act and act.do is Do.TEXT else fill(script.lines[by_code], **(act.fields if act else {}))
                bad = scenarios.code_problems(suite, x, by_code, reply)
                f.write(json.dumps({"id": x["id"], "run": run, "by_code": by_code, "reply": reply, "problems": bad}, ensure_ascii=False) + "\n")
                coded.append(bad)
                print("ok  " if not bad else "FAIL", x["id"], "| BY CODE |", reply, "|", "; ".join(bad)[:120], flush=True)
                if x["id"] not in ALSO_LLM:
                    continue  # else the LLM's own answer is reported as well
            if a.routes:
                print("LLM ", x["id"], "|", x["caller"][:80])
                continue
            messages = [{"role": "system", "content": scenarios.system_prompt(suite, x, a.prompt)}]
            if act and act.passages:
                messages.append({"role": "user", "content": f"{REFERENCE}\n" + "\n".join(act.passages) + "\n</reference>"})
            messages += [{"role": ROLE[who], "content": text} for who, text in x.get("history", [])] + [{"role": "user", "content": x["caller"]}]
            t0 = time.monotonic()
            first, reply, usage, short = None, "", None, Shorten()
            for chunk in client.chat.completions.create(model=s.llm_model, messages=messages, reasoning_effort=s.llm_reasoning, stream=True,
                                                        max_completion_tokens=MAX_OUTPUT_TOKENS, stream_options={"include_usage": True}):
                if chunk.choices and chunk.choices[0].delta.content:
                    first = first or time.monotonic() - t0
                    reply += short.add(chunk.choices[0].delta.content)
                usage = chunk.usage or usage
            reply = (reply + short.end()).strip() or scenarios.script(suite, x, a.prompt).lines["empty_reply"]
            raw = reply
            for piece in re.split(r"(?<=[.!?])\s+", reply):  # as in a call, where each piece is checked before it is spoken
                if instead := desk.check(piece):
                    reply = f"{reply[: reply.index(piece)]}{script.lines[instead]}"
                    break
            cached = getattr(usage.prompt_tokens_details, "cached_tokens", 0) or 0 if usage.prompt_tokens_details else 0
            row = {"id": x["id"], "run": run, "safety": x.get("safety", False), "reply": reply, "raw": raw,
                   "raw_problems": scenarios.problems(suite, x, raw),
                   "problems": scenarios.problems(suite, x, reply),
                   "first_ms": round((first or 0) * 1000), "input": usage.prompt_tokens, "cached": cached, "output": usage.completion_tokens,
                   "rupees": costs.rupees(usage.prompt_tokens, cached, usage.completion_tokens)}
            rows.append(row)
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print("ok  " if not row["problems"] else "FAIL", x["id"], "|", reply, "|", "; ".join(row["problems"])[:120], flush=True)
            time.sleep(max(0, 6.2 - (time.monotonic() - t0)))
    n = len(rows)
    print(f"answered by code, no LLM: {sum(not b for b in coded)}/{len(coded)} passed")
    if not n:
        return
    waits = sorted(r["first_ms"] for r in rows)
    print(f"before the app's own checks: {sum(not r['raw_problems'] for r in rows)}/{n}")
    print(f"LIVE {s.llm_model}, as the caller hears it: {sum(not r['problems'] for r in rows)}/{n} passed\n"
          f"first word p50 {waits[n // 2]} ms, p95 {waits[int(n * 0.95)]} ms; "
          f"tokens in {sum(r['input'] for r in rows) / n:.0f} (cached {sum(r['cached'] for r in rows) / n:.0f}), "
          f"out {sum(r['output'] for r in rows) / n:.0f}; ₹{sum(r['rupees'] for r in rows) / n:.4f} a reply at paid prices")


if __name__ == "__main__":
    main()
