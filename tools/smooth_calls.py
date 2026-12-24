"""How smooth a call sounds from the caller's side. `python -m tools.smooth_calls --work FOLDER`: real WebRTC, real local speech, stand-in LLM.

Each synthetic caller asks a price, reports a fault, takes a ticket and gives a phone number. What they hear is saved as FOLDER/<voice>.wav.
Measured per reply: the wait before it, the longest silence inside it, and its loudness. SIMULATED.
"""

import argparse
import asyncio
import json
import re
import subprocess
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf
import uvicorn

from tools.caller import RATE, Caller, now
from voice_agent.config import Settings
from voice_agent.server import create_app, quiet_logs

VOICES = ("Aman", "Tara", "Rishi (English (India))")
SAYS = ["Hello, how much do you charge for a visit?", "My washing machine is not draining the water.", "No, it is still not working.",
        "No, please raise a ticket for me.", "Yes please, raise a ticket.", "I stay in Adyar, in Chennai.",
        "My phone number is nine eight four zero five, two one seven six three.", "Yes, that's right.",
        "When will somebody come to my house?", "Can you tell me something about old fridge doors?", "Okay, thank you, bye."]
END_S = 1.3  # quiet for this long: the reply is over


class Listener(Caller):
    """Keeps everything it hears, on one clock."""

    async def _listen(self, track):
        self.heard, self.began = [], now()
        try:
            while True:
                f = await track.recv()
                x = f.to_ndarray().astype("float32").reshape(-1, len(f.layout.channels)).mean(axis=1) / 32768
                self.heard.append((now(), x))
                loud = np.flatnonzero(np.abs(x) > 0.01)
                if len(loud):
                    self.sounds.append((now() + loud[0] / f.sample_rate, (loud[-1] - loud[0] + 1) / f.sample_rate))
        except Exception:
            self.closed.set()

    def between(self, start, end):
        return np.concatenate([np.zeros(0, "float32"), *(x for t, x in self.heard if start <= t <= end)])


def shape(x):
    """(longest silence inside, loudness of the voiced parts in dBFS)."""
    e = np.sqrt((x[: len(x) // 960 * 960].reshape(-1, 960) ** 2).mean(1))
    on = np.flatnonzero(e > 0.006)
    if len(on) < 2:
        return 0.0, -99.0
    return float((np.diff(on).max() - 1) * 0.02), float(20 * np.log10(np.sqrt((e[on] ** 2).mean())))


def voice(name, text, folder):
    path = folder / f"{name.split()[0]}-{re.sub('[^a-z]', '', text.lower())[:40]}.wav"
    if not path.exists():
        subprocess.run(["say", "-v", name, "-o", str(path), "--data-format=LEI16@48000", text], check=True)
    x, sr = sf.read(path, dtype="float32")
    assert sr == RATE
    loud = np.flatnonzero(np.abs(x) > 0.02)
    return x[loud[0] : loud[-1] + 1]


async def main(work: Path, port, voices):
    work.mkdir(parents=True, exist_ok=True)
    records = work / "turns.jsonl"
    records.unlink(missing_ok=True)
    settings = Settings(port=port, records=records, data=work / "business", keep_rejected_numbers=True)
    server = uvicorn.Server(uvicorn.Config(create_app(settings), port=port, log_level="error"))
    server.install_signal_handlers = lambda: None
    running, base, rows = asyncio.create_task(server.serve()), f"http://127.0.0.1:{port}", []
    try:
        async with httpx.AsyncClient(base_url=base) as http:
            while not server.started or not (await http.get("/health")).json()["ready"]:
                if running.done():
                    running.result()
                await asyncio.sleep(0.2)
        for v in voices:
            async with Listener(base, "kaveriya") as c:
                await c.hear(0)
                await c.quiet(END_S)
                rows.append((v, "opening", None, *shape(c.between(0, now()))))
                for text in SAYS:
                    if c.closed.is_set():
                        break
                    wait = await c.ask(voice(v, text, work))
                    start = c.voice.spoke_until
                    await c.quiet(END_S)
                    rows.append((v, text, wait, *shape(c.between(start + (wait or 0) - 0.03, now()))))
                sf.write(work / f"{v.split()[0]}.wav", c.between(0, now()), RATE)
            await asyncio.sleep(1)
    finally:
        server.should_exit = True
        await running
    for r in map(json.loads, records.read_text().splitlines()):
        if r["kind"] in ("opening", "fixed_line", "reply"):
            print(f"  {r['call_id'][:4]} C: {r['caller']} | A: {r['agent']} | {r['errors'] or ''}")
    for v, text, wait, gap, loud in rows:
        print(f"{v.split()[0]:6} wait {'-' if wait is None else f'{wait:.2f}':>5}  silence inside {gap:.2f}  {loud:6.1f} dB  {text[:50]}")
    waits = [float(r[2]) for r in rows if r[2] is not None]
    loud = [r[4] for r in rows if r[4] > -90]
    print(f"\n{len(waits)} answers. Wait p50 {np.median(waits):.2f} s, p95 {np.percentile(waits, 95):.2f} s, longest {max(waits):.2f} s. "
          f"Longest silence inside a reply {max(r[3] for r in rows):.2f} s. "
          f"Loudness {np.mean(loud):.1f} dB, spread {np.std(loud):.1f}, from {min(loud):.1f} to {max(loud):.1f}.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--port", type=int, default=8741)
    p.add_argument("--voices", nargs="+", default=VOICES)
    a = p.parse_args()
    quiet_logs()
    asyncio.run(main(a.work, a.port, a.voices))
