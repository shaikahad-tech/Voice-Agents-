"""LIVE check of answers from documents: real questions through the desk, then the real LLM. `python -m tools.live_knowledge --limit 8`.

Uses GROQ_API_KEY from .env, one request a question, inside the free limits. The businesses and questions are fictional.
"""

import argparse
import asyncio
import json
import os
import re
import tempfile
import time
import tomllib
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from voice_agent.call import REFERENCE
from voice_agent.config import ROOT, Settings, load_businesses, load_script
from voice_agent.desk import Desk, Do
from voice_agent.guards import Shorten
from voice_agent.ingest import ingest
from voice_agent.llm import MAX_OUTPUT_TOKENS
from voice_agent.speech.services import Clauses
from voice_agent.store import Store


async def pieces(reply):
    c = Clauses()
    out = [a.text async for a in c.aggregate(reply + " ")]
    return out + ([last.text] if (last := await c.flush()) else [])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=8, help="most requests to send")
    p.add_argument("--env", type=Path, default=ROOT / ".env")
    a = p.parse_args()
    load_dotenv(a.env)
    if not (key := os.environ.get("GROQ_API_KEY")):
        raise SystemExit("NOT RUN: no GROQ_API_KEY")
    s, client = Settings(), OpenAI(api_key=key, base_url="https://api.groq.com/openai/v1", max_retries=1)
    businesses, sent, passed, rows = load_businesses(), 0, 0, []
    with tempfile.TemporaryDirectory() as folder:
        for x in tomllib.loads((ROOT / "tests/questions.toml").read_text())["question"]:
            b = businesses[x["business"]]
            script, store = load_script(b, s), Store(b.id, Path(folder))
            store.setup()
            ingest(store, tomllib.loads((ROOT / f"businesses/{b.id}.toml").read_text())["sources"], ROOT / "knowledge" / b.id)
            desk = Desk("live", store, b.approved, b.facts, script.lines, script.topics, script.statuses, b.hours, b.closed)
            act = asyncio.run(desk.turn(x["ask"]))
            stopped = None
            if act.do is Do.LLM:
                if sent >= a.limit:
                    continue
                sent, t0, short, reply = sent + 1, time.monotonic(), Shorten(), ""
                ref = f"{REFERENCE}\n" + "\n".join(act.passages) + "\n</reference>"
                ref = [{"role": "user", "content": ref}] if act.passages else []
                r = client.chat.completions.create(model=s.llm_model, reasoning_effort=s.llm_reasoning, max_completion_tokens=MAX_OUTPUT_TOKENS,
                                                   messages=[{"role": "system", "content": script.system}, *ref,
                                                             {"role": "user", "content": x["ask"]}])
                raw = r.choices[0].message.content or ""
                reply = (short.add(raw) + short.end()).strip()
                stopped = next((bad for piece in asyncio.run(pieces(reply)) if (bad := desk.check(piece))), None)
                by = f"LLM, {r.usage.prompt_tokens} in, {r.usage.completion_tokens} out"
                spoken = script.lines[stopped] if stopped else reply
                time.sleep(max(0, 6.2 - (time.monotonic() - t0)))
            else:
                by, spoken = "code", act.text or script.lines[act.name]
                raw = spoken
            text = spoken.replace("’", "'")
            ok = bool(re.search(x["must"], text, re.I)) and not (x.get("must_not") and re.search(x["must_not"], text, re.I))
            passed += ok
            rows.append({**x, "by": by, "raw": raw, "spoken": spoken, "stopped": stopped, "ok": ok})
            print("ok  " if ok else "FAIL", b.id, "|", x["ask"], "|", by, "|", spoken, f"| STOPPED ({stopped}): {raw}" if stopped else "")
    out = ROOT / "bench/out/live"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"knowledge-{time.strftime('%Y%m%d-%H%M%S')}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(f"LIVE {s.llm_model}, {s.prompt_version}: {passed}/{len(rows)} passed, {sent} requests sent")


if __name__ == "__main__":
    main()
