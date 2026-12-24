"""What a caller means, as one of the business's own intents. A small model trained on synthetic sentences (tools/train_intents.py).

It only chooses among approved answers, guides and requests, or says that it does not know. It never writes a word that is spoken, and it
decides nothing about danger, secrets, numbers or agreement: fixed rules look at those first (decision 80).
"""

import re
import zlib
from pathlib import Path

import numpy as np

SIZE = 1 << 15
DANGER, LIKELY, SPOKEN = 0.25, 0.15, 0.6
FILLER = re.compile(r"\b(?:uh|um|umm|er|ah|hmm|sir|madam|ma'am|please|actually|basically|like|only|na|no\s*$)\b", re.I)


def features(text: str) -> dict[int, float]:
    """Words, pairs of words, and pieces of 3 to 5 letters, so that a misheard or misspelt word still counts for something."""
    words = re.findall(r"[a-z0-9']+", FILLER.sub(" ", text.lower().replace("’", "'")))
    found = [f"w {w}" for w in words] + [f"p {a} {b}" for a, b in zip(words, words[1:], strict=False)]
    for w in words:
        w = f"<{w}>"
        found += [f"c {w[i : i + n]}" for n in (3, 4, 5) for i in range(len(w) - n + 1)]
    counts: dict[int, float] = {}
    for f in found:
        k = zlib.crc32(f.encode()) % SIZE
        counts[k] = counts.get(k, 0.0) + (1.0 if f[0] != "c" else 0.35)
    return counts


def vector(text: str, idf: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    counts = features(text)
    at = np.fromiter(counts, "int64", len(counts))
    x = (1 + np.log1p(np.fromiter(counts.values(), "float32", len(counts)))) * idf[at] if len(at) else np.zeros(0, "float32")
    return at, x / (np.linalg.norm(x) or 1)


class Intents:
    def __init__(self, path: Path):
        d = np.load(path, allow_pickle=False)
        self.names, self._w, self._b, self._idf = [str(n) for n in d["names"]], d["w"].astype("float32"), d["b"], d["idf"].astype("float32")
        self.sure, self.lead = float(d["sure"]), float(d["lead"])

    def scores(self, text: str) -> list[tuple[float, str]]:
        at, x = vector(text, self._idf)
        z = x @ self._w[at] + self._b if len(at) else self._b.copy()
        p = np.exp(z - z.max())
        p /= p.sum()
        return [(float(p[i]), self.names[i]) for i in np.argsort(-p)[:3]]

    def danger(self, text: str, least=0.0) -> bool:
        """Heard much sooner than anything else: a needless warning costs a sentence, and a missed one may cost a life."""
        return any(name == "danger" and p >= max(DANGER, least) for p, name in self.scores(text))

    def surely(self, text: str) -> bool:
        return self.scores(text)[0][0] >= SPOKEN

    def likely(self, text: str) -> list[str]:
        """What it may be, best first, when it is not sure: only for the LLM to choose from."""
        return [name for p, name in self.scores(text)[:2] if p >= LIKELY and name not in ("none", "danger")]

    def __call__(self, text: str) -> str | None:
        """The intent, or None when it is not sure enough, or when the best one is "none"."""
        (first, name), (second, _), *_ = self.scores(text)
        return None if name == "none" or first < self.sure or first - second < self.lead else name
