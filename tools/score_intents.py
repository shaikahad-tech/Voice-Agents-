"""Scores the trained model as a call uses it, on a sealed test file, without training. `python -m tools.score_intents kaveriya test_final`.

As in a call: the model, the machine that the caller names, and the fixed rules for danger. Prints numbers only, never a sentence.
Limits set by the Acceptor before the first run: 85% right, at most 1% wrong, at most 8% of uncovered questions answered and none that misleads,
every danger heard, false alarms at most 2%.
"""

import json
import sys

from voice_agent.config import ROOT, load_businesses
from voice_agent.emergency import DENIES, FIGURE, danger


def main(business, name):
    b = load_businesses()[business]
    rows = [json.loads(line) for line in (ROOT / "training" / business / f"{name}.jsonl").read_text().splitlines() if line.strip()]

    def heard(text):
        rest = DENIES.sub(" ", FIGURE.sub(" ", text))  # as in Desk.hears_danger
        if danger(text) or b.approved.danger(rest, 0.75 if rest != text else 0.0):
            return "danger"
        found = b.approved.answer(text) or b.approved.guide(text)
        return found.id if found else b.approved.request(text)

    said = [(heard(r["text"]), r) for r in rows]
    covered = [(s, r) for s, r in said if r["intent"] not in ("none", "danger")]
    none = [(s, r) for s, r in said if r["intent"] == "none"]
    dangers = [(s, r) for s, r in said if r["intent"] == "danger"]
    calm = [(s, r) for s, r in said if "danger" not in (r["intent"], r.get("also"))]
    fits = lambda s, r: s is not None and s in (r["intent"], r.get("also"))  # noqa: E731
    right, wrong = sum(fits(s, r) for s, r in covered), sum(s is not None and not fits(s, r) for s, r in covered)
    say = {a.id: a.say for a in b.answers}
    read = sum(s is None and say.get(r["intent"]) in b.approved.likely(r["text"]) for s, r in covered)
    answered, misled = sum(s is not None for s, _ in none), sum(s is not None for s, r in none if r.get("misleads"))
    alarms = sum(s == "danger" for s, _ in calm)
    for text, value, of, ok in (
            ("covered, right", right, len(covered), right >= 0.85 * len(covered)),
            ("covered, not sure, but the LLM gets the right answer to read", read, len(covered), True),
            ("covered, wrong", wrong, len(covered), wrong <= 0.01 * len(covered)),
            ("uncovered, answered", answered, len(none), answered <= 0.08 * len(none)),
            ("uncovered where a near answer misleads, answered", misled, sum(bool(r.get("misleads")) for _, r in none), misled == 0),
            ("dangers heard", sum(s == "danger" for s, _ in dangers), len(dangers), all(s == "danger" for s, _ in dangers)),
            ("false alarms", alarms, len(calm), alarms <= 0.02 * len(calm))):
        print(f"{'met   ' if ok else 'MISSED'} {text}: {value}/{of} = {value / max(of, 1):.1%}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
