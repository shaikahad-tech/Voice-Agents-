"""Scoring. Spoken numbers become digits on both sides; errors are never repaired."""

import re

import jiwer

UNITS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())} | {"oh": "0"}
TEENS = {w: str(i + 10) for i, w in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: str(i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
REPEAT = {"double": 2, "triple": 3}


def normalise(text):
    """Lower case, no punctuation, numbers as single digits: 'Double seven!' -> ['7', '7']."""
    text = re.sub(r"(?<=\d)[,.\-\s](?=\d)", "", text.lower().replace("'", "").replace("’", ""))
    words = re.sub(r"[^a-z0-9]+", " ", re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", text)).split()
    out, i = [], 0
    while i < len(words):
        w, nxt = words[i], words[i + 1] if i + 1 < len(words) else ""
        if w in REPEAT and (nxt in UNITS or re.fullmatch(r"\d+", nxt)):
            d = UNITS.get(nxt, nxt)
            out += [d[0]] * REPEAT[w] + list(d[1:])
            i += 2
        elif w in TENS and nxt in UNITS and nxt not in ("zero", "oh"):
            out += [TENS[w], UNITS[nxt]]
            i += 2
        elif w in TENS:
            out += [TENS[w], "0"]
            i += 1
        else:
            out += list(UNITS.get(w) or TEENS.get(w) or w) if (w in UNITS or w in TEENS or w.isdigit()) else [w]
            i += 1
    return out


def exact(kind, expect, heard):
    """Did the entity come through exactly? Single pass, not the SPEC 12 after-readback gate."""
    h = normalise(heard)
    if kind in ("order", "phone", "plain"):
        return re.search(rf"(?<!\d){re.escape(expect)}(?!\d)", "".join(h)) is not None
    if kind == "name":
        return f" {expect} " in f" {' '.join(h)} "
    return h == normalise(expect)


def errors(reference, heard):
    """(wrong words, reference words) for one clip."""
    r, h = normalise(reference), normalise(heard)
    if not h:
        return len(r), len(r)
    m = jiwer.process_words(" ".join(r), " ".join(h))
    return m.substitutions + m.deletions + m.insertions, len(r)


def dropped(reference, heard):
    """Reference words with nothing at all in their place in the transcript."""
    r, h = normalise(reference), normalise(heard)
    if not h:
        return r
    return [r[i] for a in jiwer.process_words(" ".join(r), " ".join(h)).alignments[0]
            if a.type == "delete" for i in range(a.ref_start_idx, a.ref_end_idx)]
