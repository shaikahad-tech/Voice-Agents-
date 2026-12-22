"""Builds the test clips: clean, phone band, traffic noise, and both."""

import io
import json
import random
import subprocess
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pyarrow.parquet as pq
import soundfile as sf
import soxr

from bench.pins import ROOT, SRC
from bench.score import normalise
from bench.texts import stt_texts

SR = 16000
CLIPS = ROOT / "bench/audio/clips"
CONDITIONS = ("clean", "phone", "noise", "phone_noise")
SAY = ("Aman", "Tara", "Rishi (English (India))")
SNR_DB = 10


def g711(x):
    """8 kHz A-law round trip (India's phone codec), returned at 16 kHz."""
    y = np.clip(soxr.resample(x, SR, 8000), -1, 1)
    a, mu = 87.6, np.abs(y)
    comp = np.where(mu < 1 / a, a * mu, 1 + np.log(np.maximum(a * mu, 1e-9))) / (1 + np.log(a))
    q = np.round(comp * 127) / 127
    exp = np.where(q < 1 / (1 + np.log(a)), q * (1 + np.log(a)) / a, np.exp(q * (1 + np.log(a)) - 1) / a)
    out = soxr.resample((np.sign(y) * exp).astype("float32"), 8000, SR)
    return np.pad(out, (0, max(0, len(x) - len(out))))[: len(x)]


def speech_mask(x, frame=160):
    """True where the clean clip has speech: 10 ms frames within 35 dB of the loudest."""
    n = len(x) // frame
    rms = np.sqrt(np.mean(x[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    m = np.repeat(rms > rms.max() * 10 ** (-35 / 20), frame)
    return np.pad(m, (0, len(x) - len(m)))


def add_noise(x, noise, snr_db, rng):
    """SNR is set against the speech parts of the clip, not its silences."""
    start = int(rng.integers(0, len(noise) - len(x)))
    n, m = noise[start : start + len(x)], speech_mask(x)
    return x + n * np.sqrt(np.mean(x[m] ** 2) / np.mean(n[m] ** 2) / 10 ** (snr_db / 10))


def _say(job):
    path, voice, text = job
    if not path.exists():
        subprocess.run(["say", "-v", voice, "-o", path, "--file-format=WAVE", "--data-format=LEI16@16000", text], check=True)


def _embedded(cell):
    x, sr = sf.read(io.BytesIO(cell["bytes"]), dtype="float32", always_2d=True)
    return soxr.resample(x[:, 0], sr, SR)


def build():
    """Writes clips and manifest.json. The end of speech is measured on the clean clip."""
    manifest_path = CLIPS / "manifest.json"
    if manifest_path.exists():
        return json.loads(manifest_path.read_text())
    (CLIPS / "say").mkdir(parents=True, exist_ok=True)
    items, jobs = [], []
    for i, t in enumerate(stt_texts()):
        jobs.append((CLIPS / f"say/{i:03}.wav", SAY[i % 3], t["text"]))
        items.append({"id": f"say{i:03}", "source": "say", "voice": SAY[i % 3].split()[0], **t})
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(_say, jobs))
    audio = [sf.read(j[0], dtype="float32")[0] for j in jobs]

    rng = random.Random(3)
    cv = pq.read_table(SRC / "cv/part0.parquet", columns=["client_id", "sentence", "up_votes", "down_votes"]).to_pylist()
    good = [i for i, r in enumerate(cv) if r["up_votes"] >= 2 and not r["down_votes"] and not any(c.isdigit() for c in r["sentence"])]
    rng.shuffle(good)
    speakers, rows = set(), []
    for i in good:  # 80 different speakers
        if cv[i]["client_id"] not in speakers and len(rows) < 80:
            speakers.add(cv[i]["client_id"])
            rows.append(i)
    cells = pq.read_table(SRC / "cv/part0.parquet", columns=["audio"])["audio"].take(rows).to_pylist()
    for i, c in zip(rows, cells, strict=True):
        s = cv[i]["sentence"]
        items.append({"id": f"cv{i:04}", "source": "common_voice", "voice": "real", "kind": "general", "text": s, "expect": s.lower()})
        audio.append(_embedded(c))
    digits = pq.read_table(SRC / "digits/test.parquet").to_pylist()
    for i in rng.sample(range(len(digits)), 80):
        w = digits[i]["label"]
        items.append({"id": f"dg{i:03}", "source": "digits", "voice": "real", "kind": "digit", "text": w, "expect": "".join(normalise(w))})
        audio.append(_embedded(digits[i]["audio"]))

    # Plain numbers go last, so adding them left the noise on every earlier clip as it was.
    order = sorted(range(len(items)), key=lambda i: items[i]["kind"] == "plain")
    items, audio = [items[i] for i in order], [audio[i] for i in order]

    noise = sf.read(SRC / "noise/STRAFFIC/ch01.wav", dtype="float32")[0]
    nrng = np.random.default_rng(5)
    for item, x in zip(items, audio, strict=True):
        # A call has room audio around the words, so every clip gets half a second each side.
        x = np.pad(x / max(np.abs(x).max(), 1e-6) * 0.5, SR // 2)
        noisy = add_noise(x, noise, SNR_DB, nrng)
        item["eos"] = int(np.flatnonzero(speech_mask(x))[-1]) + 1
        for cond, y in zip(CONDITIONS, (x, g711(x), noisy, g711(noisy)), strict=True):
            (CLIPS / cond).mkdir(exist_ok=True)
            sf.write(CLIPS / cond / f"{item['id']}.wav", y, SR, subtype="PCM_16")
    manifest_path.write_text(json.dumps(items, indent=0))
    return items


def load(item, cond):
    return sf.read(CLIPS / cond / f"{item['id']}.wav", dtype="float32")[0]
