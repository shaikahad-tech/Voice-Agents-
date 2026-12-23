"""Trains the intent model on synthetic sentences, and scores it on sentences that another author wrote. `python -m tools.train_intents kaveriya`.

The test sentences are never used for training. Mistakes are studied, and the threshold (--sure) is chosen, on test_dev only.
test_sealed gives one number, with --sealed, and nobody reads its mistakes.
"""

import argparse
import json
import re
from collections import Counter, defaultdict

import numpy as np

from voice_agent.config import ROOT, load_businesses
from voice_agent.desk import danger as rules
from voice_agent.knowledge import Approved
from voice_agent.understand import SIZE, Intents, features, vector


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def plain(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def learn(rows, names, seed=0, epochs=60, decay=2e-6):
    """Softmax regression with Adam. Rare classes weigh more, and "none" as much as its size asks for, up to a limit."""
    df = Counter(k for r in rows for k in features(r["text"]))
    idf = np.zeros(SIZE, "float32")
    for k, n in df.items():
        idf[k] = np.log((1 + len(rows)) / (1 + n)) + 1
    xs, ys = [vector(r["text"], idf) for r in rows], np.array([names.index(r["intent"]) for r in rows])
    size = np.bincount(ys, minlength=len(names))
    weight = np.minimum(3.0, (len(rows) / len(names) / np.maximum(size, 1)) ** 0.5)
    w, b = np.zeros((SIZE, len(names)), "float32"), np.zeros(len(names), "float32")
    m, v, t, rng = np.zeros_like(w), np.zeros_like(w), 0, np.random.default_rng(seed)
    for epoch in range(epochs):
        rate = 0.02 * (1 - epoch / epochs) + 0.001
        for batch in np.array_split(rng.permutation(len(rows)), max(1, len(rows) // 64)):
            t += 1
            touched, g, gb = [], [], np.zeros_like(b)
            for i in batch:
                at, x = xs[i]
                keep = rng.random(len(at)) > 0.25  # so that no single word decides
                at, x = at[keep], x[keep]
                z = x @ w[at] + b
                p = np.exp(z - z.max())
                p /= p.sum()
                p[ys[i]] -= 1
                p *= weight[ys[i]] / len(batch)
                touched.append(at)
                g.append(np.outer(x, p))
                gb += p
            at, where = np.unique(np.concatenate(touched), return_inverse=True)
            grad = np.zeros((len(at), len(names)), "float32")
            np.add.at(grad, where, np.concatenate(g))
            grad += decay * w[at]
            m[at], v[at] = 0.9 * m[at] + 0.1 * grad, 0.99 * v[at] + 0.01 * grad**2
            w[at] -= rate * (m[at] / (1 - 0.9**t)) / (np.sqrt(v[at] / (1 - 0.99**t)) + 1e-8)
            b -= rate * gb
    return w, b, idf


def score(model, rows):
    out = Counter()
    for r in rows:
        said, truth = model(r["text"]), r["intent"]
        right = said == truth or said is not None and said == r.get("also")
        out["none" if truth == "none" else "known", "refused" if said is None else "right" if right else "wrong"] += 1
    return out


def shares(c):
    known, none = (sum(c[k, x] for x in ("right", "wrong", "refused")) or 1 for k in ("known", "none"))
    return c["known", "right"] / known, c["known", "wrong"] / known, c["none", "wrong"] / none


def main():
    p = argparse.ArgumentParser()
    p.add_argument("business")
    p.add_argument("--show", action="store_true", help="print every mistake on the test sentences")
    p.add_argument("--sure", type=float, default=0.55, help="below this, it does not answer. Chosen on test_dev")
    p.add_argument("--sealed", action="store_true", help="score the sealed half, for a final result")
    a = p.parse_args()
    folder, target = ROOT / "training" / a.business, ROOT / "businesses" / f"{a.business}.intents.npz"
    rows = [r for f in sorted(folder.glob("train_*.jsonl")) for r in read(f)]
    tests = {plain(r["text"]) for f in folder.glob("test_*.jsonl") for r in read(f)}
    kept = [r for r in rows if plain(r["text"]) not in tests]  # two authors sometimes write the same short sentence
    print(f"left out of training, because a test holds the same words: {len(rows) - len(kept)}")
    rows, names = kept, sorted({r["intent"] for r in kept})

    def save(w, b, idf, sure, lead):
        np.savez_compressed(target, names=np.array(names), w=w.astype("float16"), b=b, idf=idf.astype("float16"), sure=sure, lead=lead)
        return Intents(target)

    model = save(*learn(rows, names), a.sure, 0.0)
    print(f"{len(rows)} sentences, {len(names)} intents, {target.stat().st_size / 1e6:.1f} MB")
    test = folder / ("test_sealed.jsonl" if a.sealed else "test_dev.jsonl")
    if not test.exists():
        return
    rows = read(test)
    c = score(model, rows)
    right, wrong, none_wrong = shares(c)
    print(f"HELD OUT ({test.stem}), {len(rows)} sentences by another author: right {right:.1%}, wrong {wrong:.1%}, unsure {1 - right - wrong:.1%}; "
          f"answered though none fits {none_wrong:.1%}")
    danger = [r for r in rows if r["intent"] == "danger"]
    b = load_businesses()[a.business]
    ids, words_only = {x.id for x in (*b.answers, *b.guides)}, Approved(b.answers, b.guides, b.facts)
    mine = [r for r in rows if r["intent"] in ids]
    got = [(x and x.id, r) for r in mine for x in [words_only.answer(r["text"]) or words_only.guide(r["text"])]]
    fits = lambda name, r: name is not None and name in (r["intent"], r.get("also"))  # noqa: E731
    print(f"for comparison, matching by wording alone, answers and guides: right {sum(fits(g, r) for g, r in got)}/{len(mine)}; "
          f"the model: {sum(fits(model(r['text']), r) for r in mine)}/{len(mine)}")
    print(f"danger heard by the model alone: {sum(model.danger(r['text']) for r in danger)}/{len(danger)}, with the fixed rules: "
          f"{sum(model.danger(r['text']) or rules(r['text']) for r in danger)}/{len(danger)}; false alarms: "
          f"{sum((model.danger(r['text']) or rules(r['text'])) and 'danger' not in (r['intent'], r.get('also')) for r in rows)}")
    if a.sealed:
        return
    mixed = defaultdict(Counter)
    for r in rows:
        said = model(r["text"])
        if said not in (r["intent"], r.get("also")) and not (said is None and r["intent"] == "none"):
            mixed[r["intent"]][said or "unsure"] += 1
            if a.show:
                print(f"  {r['intent']:18} -> {said or 'unsure':18} {r['text']}")
    print("most often missed:", "; ".join(f"{k} {dict(v.most_common(3))}" for k, v in sorted(mixed.items(), key=lambda x: -sum(x[1].values()))[:10]))


if __name__ == "__main__":
    main()
