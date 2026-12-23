"""How often search finds the right passage. `python -m tools.search_score` prints both halves; only the held-out half is a result."""

import tempfile
import tomllib
from pathlib import Path

from voice_agent.config import ROOT, load_businesses
from voice_agent.desk import find_passages
from voice_agent.ingest import ingest
from voice_agent.knowledge import Weights, terms
from voice_agent.store import Store


def score():
    rows, businesses = [], load_businesses()
    questions = tomllib.loads((ROOT / "tests/search_questions.toml").read_text())
    with tempfile.TemporaryDirectory() as folder:
        for b, sections in questions.items():
            store = Store(b, Path(folder))
            store.setup()
            ingest(store, ["help.txt"], ROOT / "knowledge" / b)
            facts = businesses[b].facts.splitlines()
            weights = Weights([*store.all_text(), *facts])
            n = 0
            for section, asks in sections.items():
                for ask in asks:
                    good, known = find_passages(weights, ask, store.candidates(terms(ask)), facts)
                    refused = not good and not known
                    ok = refused if not section else section in [p.section for p in good]
                    rows.append({"business": b, "ask": ask, "section": section, "found": [p.section for p in good], "refused": refused, "ok": ok, "held": n % 2 == 1})
                    n += 1
    return rows


def main():
    rows = score()
    for held in (False, True):
        for name, answerable in (("answerable, right passage in the top two", True), ("unanswerable, refused without the LLM", False)):
            part = [r for r in rows if r["held"] is held and bool(r["section"]) is answerable]
            print(f"{'HELD OUT' if held else 'tuning  '} {name}: {sum(r['ok'] for r in part)}/{len(part)} = {sum(r['ok'] for r in part) / len(part):.0%}")
        if not held:
            for r in rows:
                if not r["ok"] and not r["held"]:
                    print("   miss:", r["business"], "|", r["ask"], "| wanted", r["section"] or "nothing", "| got", r["found"] or ("refused" if r["refused"] else "facts"))


if __name__ == "__main__":
    main()
