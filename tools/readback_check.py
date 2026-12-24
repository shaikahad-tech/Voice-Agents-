"""Does a number read back in groups say the right digits, and can our own ear's check hide a wrong one?

`python -m tools.readback_check --numbers 20 --out FILE`. The voice and our own ear run on the CPU, exactly as a call does.
A second ear (Whisper, on a GPU where there is one) only measures: it is not part of the product. SIMULATED.
"""

import argparse
import json
import os
import re
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from voice_agent.numbers import SAY, Kind, groups

RATE = 24000
PAUSE_S = 0.25
WORD = re.compile(rf"\d|{'|'.join(SAY)}", re.I)
_engines: dict = {}


def digits_of(text: str) -> str:
    out = []
    for w in WORD.findall(text.lower()):
        out.append(w if w.isdigit() else str(SAY.index(w)))
    return "".join(out)


def _voice():
    if "tts" not in _engines:
        from voice_agent.speech.engines import make_tts

        _engines["tts"] = make_tts("pocket-native", int(os.environ.get("VOICE_THREADS", "2")), "marius")
    return _engines["tts"]


def _ear():
    if "stt" not in _engines:
        from voice_agent.speech.engines import make_stt

        _engines["stt"] = make_stt("nemotron-560ms", int(os.environ.get("VOICE_THREADS", "2")))
    return _engines["stt"]


def say(text) -> np.ndarray:
    out = []
    _voice().synth(text, out.append)
    x = np.concatenate(out)
    loud = np.flatnonzero(np.abs(x) > 0.01)
    return x[max(0, loud[0] - 720) : loud[-1] + 1200] if len(loud) else x


def hear(x: np.ndarray) -> str:
    import soxr

    e, s = _ear(), None
    y = soxr.resample(x, RATE, 16000).astype("float32")
    s = e.open()
    e.accept(s, np.concatenate([np.zeros(4800, "float32"), y, np.zeros(8000, "float32")]))
    e.flush_silence(s)
    e.run([s])
    return e.text(s)


def one(job):
    """The sound a caller would hear for this number, made as voice_agent.call does it."""
    kind, number = Kind(job[0]), job[1]
    pause, parts, checks = np.zeros(int(PAUSE_S * RATE), "float32"), [], []
    gs = groups(kind, number)
    singles = {d: say(f"{w},") for d, w in enumerate(SAY) if str(d) in number}
    for i, g in enumerate(gs):
        spoken = say(" ".join(SAY[int(d)] for d in g) + ("." if i == len(gs) - 1 else ","))
        passed = digits_of(hear(spoken)) == g
        checks.append(passed)
        parts.append(spoken if passed else np.concatenate([singles[int(d)] for d in g]))
    return kind.value, number, checks, np.concatenate([x for p in parts for x in (p, pause)])


def numbers_to_say(count, seed, order_digits):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(count):
        if i % 2:
            out.append((Kind.PHONE.value, rng.choice(list("6789")) + "".join(rng.choice(list("0123456789"), 9))))
        else:
            out.append((Kind.ORDER.value, "".join(rng.choice(list("0123456789"), order_digits))))
    return out


def second_ear(clips):
    """Whisper, as an independent witness. Returns a list of texts, or None if it cannot run."""
    try:
        import torch
        from transformers import pipeline
    except ImportError:
        return None
    where = "cuda:0" if torch.cuda.is_available() else "cpu"
    asr = pipeline("automatic-speech-recognition", model="openai/whisper-large-v3-turbo", device=where,
                   torch_dtype=torch.float16 if where != "cpu" else torch.float32)
    import soxr

    said = asr([{"raw": soxr.resample(x, RATE, 16000).astype("float32"), "sampling_rate": 16000} for x in clips],
               batch_size=16, generate_kwargs={"language": "en", "task": "transcribe"})
    return [s["text"] for s in said]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--numbers", type=int, default=20)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--order-digits", type=int, default=7)
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    p.add_argument("--out", type=Path)
    p.add_argument("--no-second-ear", action="store_true")
    p.add_argument("--clips", type=Path, help="write the sound of every number here and stop, for a second ear elsewhere")
    p.add_argument("--heard", type=Path, help="what a second ear made of those clips, as JSON lines in the same order")
    a = p.parse_args()
    jobs = numbers_to_say(a.numbers, a.seed, a.order_digits)
    t0 = time.time()
    with ProcessPoolExecutor(a.workers) as pool:
        made = list(pool.map(one, jobs, chunksize=1))
    spoken_s = time.time() - t0
    clips = [m[3] for m in made]
    if a.clips:
        np.savez(a.clips, **{f"{i}": x for i, x in enumerate(clips)})
        print(f"wrote {len(clips)} clips to {a.clips}")
    if a.heard:
        heard = [json.loads(line)["text"] for line in a.heard.read_text().splitlines() if line.strip()]
    elif a.clips or a.no_second_ear:
        heard = None
    else:
        heard = second_ear(clips)
    rows = []
    for (kind, number, checks, x), text in zip(made, heard or [None] * len(made), strict=True):
        rows.append({"kind": kind, "number": number, "checks": checks, "fell_back": not all(checks),
                     "seconds": round(len(x) / RATE, 2), "second_ear": text,
                     "second_ear_digits": None if text is None else digits_of(text)})
    done = [r for r in rows if r["second_ear_digits"] is not None]
    right = [r for r in done if r["second_ear_digits"] == r["number"]]
    hidden = [r for r in done if r["second_ear_digits"] != r["number"] and not r["fell_back"]]
    print(f"{len(rows)} numbers, {spoken_s / len(rows):.2f} s of voice work each, {sum(r['fell_back'] for r in rows)} fell back to single digits")
    if done:
        print(f"the second ear reads the right digits in {len(right)}/{len(done)}")
        print(f"our own check passed while the second ear disagreed: {len(hidden)}/{len(done)}")
        for r in hidden[:10]:
            print(f"  wanted {r['number']} heard {r['second_ear_digits']} | {r['second_ear']}")
    if a.out:
        a.out.write_text("".join(json.dumps(r) + "\n" for r in rows))


if __name__ == "__main__":
    main()
