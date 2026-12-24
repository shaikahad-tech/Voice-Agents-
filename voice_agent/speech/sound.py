"""Makes the voice even: one loudness, pauses of a human length, and the clearest of several takes. Sound is 24 kHz mono 16-bit PCM."""

import asyncio
import difflib
import re

import numpy as np
import soxr

from voice_agent.speech.pool import OUT_RATE, SpeechLost

LOUD = 0.089  # -21 dBFS over the voiced parts. The local voice alone lies between -35 and -23
USUAL = 0.045  # what the local voice mostly gives, and so the first guess
PEAK, MOST = 0.95, 5.0  # nothing is clipped, and a whisper or noise is not blown up without end
FRAME = OUT_RATE // 50
VOICED = 0.01
GAP_S = 0.45  # the longest silence inside a line. The local voice leaves up to 1.9 s between sentences, and callers take that for their turn
PAUSE = b"\0\0" * int(OUT_RATE * 0.15)  # between two sentences made apart; each brings about 0.25 s of its own
TAKES, CLEAR = 4, 0.97  # takes of a fixed line, and how much of it our own ear must get right to stop early


def _voiced(x):
    """The energy of each 20 ms that holds a voice."""
    e = (x[: len(x) // FRAME * FRAME].reshape(-1, FRAME) ** 2).mean(1)
    return e[e > VOICED**2]


def level(pcm: bytes) -> bytes:
    """A whole line, at the usual loudness."""
    x = np.frombuffer(pcm, "int16").astype("float32") / 32768
    e = _voiced(x)
    if not len(e):
        return pcm
    return (x * min(LOUD / np.sqrt(e.mean()), PEAK / np.abs(x).max(), MOST) * 32767).astype("int16").tobytes()


class Level:
    """The same for speech that is still being made. What it learned about the voice stays for the rest of the call."""

    def __init__(self):
        self._energy, self._frames, self._gain = USUAL**2 * 25, 25.0, LOUD / USUAL

    def add(self, pcm: bytes) -> bytes:
        x = np.frombuffer(pcm, "int16").astype("float32") / 32768
        if not len(x):
            return pcm
        e = _voiced(x)
        keep = 0.98 ** len(e)  # about the last second counts
        self._energy, self._frames = self._energy * keep + e.sum(), self._frames * keep + len(e)
        want = min(LOUD / np.sqrt(self._energy / self._frames), MOST)
        gain = float(np.clip(want, self._gain / 1.2, self._gain * 1.2))
        gain = min(gain, PEAK / max(np.abs(x).max(), 1e-6))
        ramp = np.linspace(min(self._gain, PEAK / max(np.abs(x).max(), 1e-6)), gain, len(x), dtype="float32")
        self._gain = gain
        return (x * ramp * 32767).astype("int16").tobytes()


def close_gaps(pcm: bytes) -> bytes:
    x = np.frombuffer(pcm, "int16")
    loud, most = np.flatnonzero(np.abs(x.astype("int32")) > 327), int(GAP_S * OUT_RATE)
    keep = np.ones(len(x), bool)
    for i in np.flatnonzero(np.diff(loud) > most):
        keep[loud[i] + 1 + most // 2 : loud[i + 1] - (most - most // 2)] = False  # from the middle, so no word is touched
    return x[keep].tobytes()


def sentences(text: str, least=20) -> list[str]:
    """Pieces that can be voiced one after another, each with the tone of a whole sentence. A short one goes with the next."""
    out = [""]
    for s in re.split(r"(?<=[.!?])\s+", text.strip()):
        if len(out[-1]) >= least:
            out.append(s)
        else:
            out[-1] = f"{out[-1]} {s}".strip()
    return out


async def hear(pool, pcm: bytes) -> str:
    """What our own speech recognition makes of a line."""
    x = np.concatenate([np.zeros(4800, "float32"), np.frombuffer(pcm, "int16").astype("float32") / 32768, np.zeros(4800, "float32")])
    data = (soxr.resample(x, OUT_RATE, 16000) * 32767).clip(-32768, 32767).astype("int16").tobytes()
    ear = pool.listen("own-voice")
    try:
        for i in range(0, len(data), 16000):
            while ear.pending > 32000:  # it drops what waits for more than 2 s
                await asyncio.sleep(0.005)
            ear.feed(data[i : i + 16000])
        return await ear.so_far()
    except SpeechLost:
        return ""
    finally:
        await ear.close()


NUMBERS = r"\d[\d,]*|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirty|hundred|thousand|and)\b"


def digits_heard(text: str) -> str:
    """The digits in what was heard, whole words only: "ninety eight four" is 84, not 984, which is the mistake read-backs make."""
    from voice_agent.numbers import SAY

    found = re.findall(rf"\b(?:\d|{'|'.join(SAY)})\b", text.lower())
    return "".join(d if d.isdigit() else str(SAY.index(d)) for d in found)


def likeness(text: str, heard: str) -> float:
    """By letters, so that a name nobody can spell still counts for how close it came. Figures are written in too many ways to compare."""
    a, b = (re.sub(rf"{NUMBERS}|[^a-z]", "", t.lower()) for t in (text, heard))
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a else 1.0


async def best_take(pool, text: str) -> bytes:
    """No two takes of the local voice are the same, and some slur a word. Costs nothing but time, before the first call."""
    best = -1.0, b""
    for _ in range(TAKES):
        pcm = level(close_gaps(b"".join([p async for p in pool.speak(text)])))
        best = max(best, (likeness(text, await hear(pool, pcm)), pcm), key=lambda t: t[0])
        if best[0] >= CLEAR:
            break
    return best[1]
