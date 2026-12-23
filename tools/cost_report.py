"""What calls really cost, from the turn records: `python -m tools.cost_report --days 30 [--rent 2240]`.

By business, channel and component, in rupees before tax. The LLM is priced at paid rates even while a free tier is used.
Compare it with the providers' own usage pages before relying on it (SPEC 14 asks for a match within 5 percent).
"""

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

from cost.model import inr, load_prices
from voice_agent.config import ROOT


def report(rows, prices, rent=0.0, since=0.0) -> dict:
    minutes, llm, unknown, billed, simulated = defaultdict(float), defaultdict(float), 0, defaultdict(float), False
    for r in rows:
        if r["at"] < since:
            continue
        key = r["business"], r["channel"]
        if r["kind"] == "call_end":
            minutes[key] += r["ms"].get("length", 0) / 60000
        elif r["kind"] == "billing":
            billed[key] += r["ms"].get("billed", 0) / 60000
        elif r["model"]:
            simulated |= r["simulated"]
            if r["rupees"] is None:
                unknown += 1
            llm[key] += r["rupees"] or 0
    rate, every = inr(prices, "phone", "plivo_india_inbound"), sum(minutes.values())
    out = {}
    for key, m in sorted(minutes.items()):
        line = {"minutes": m, "LLM": llm[key], "telephony": billed[key] * rate if key[1] == "phone" else 0.0, "server share": rent * m / every if every else 0.0}
        line["total"] = sum(v for k, v in line.items() if k != "minutes")
        line["a minute"] = line["total"] / m if m else 0.0
        out[key] = line
    return {"lines": out, "replies with unknown cost": unknown, "simulated": simulated}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--days", type=float, default=30)
    p.add_argument("--rent", type=float, default=0.0, help="rupees paid for the server over these days; 0 while this Mac is the server")
    p.add_argument("--records", type=Path, default=ROOT / "data/turns.jsonl")
    a = p.parse_args()
    if not a.records.exists():
        raise SystemExit("no calls have been recorded")
    r = report((json.loads(x) for x in open(a.records, encoding="utf-8")), load_prices(ROOT / "cost/prices.toml"), a.rent, time.time() - a.days * 86400)
    names = ["minutes", "LLM", "telephony", "server share", "total", "a minute"]
    print(f"{'business':14}{'channel':10}" + "".join(f"{n:>14}" for n in names))
    for (b, c), line in r["lines"].items():
        print(f"{b:14}{c:10}" + "".join(f"{line[n]:14.3f}" for n in names))
    if r["simulated"]:
        print("SIMULATED: some replies came from the stand-in LLM, whose token counts are estimates")
    if r["replies with unknown cost"]:
        print(f"{r['replies with unknown cost']} replies have no token count, so the LLM figure is too low")
    print("Not included: number rental, tax, electricity and internet")


if __name__ == "__main__":
    main()
