"""A test caller: places a real WebRTC call, speaks clips, and times the replies from outside.

`python -m tools.caller --turns 100` calls a running server. Times run from the last speech sample sent to the first
audible sample received. A browser adds its own playback buffer on top, which this does not include.
"""

import argparse
import asyncio
import fractions
import json
import time
from pathlib import Path

import av
import httpx
import numpy as np
import soundfile as sf
import soxr
from aiortc import MediaStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription

RATE, FRAME = 48000, 960
AUDIBLE = 0.01
now = time.monotonic


class Voice(MediaStreamTrack):
    """The caller's microphone: always sending, quiet room noise when not speaking."""

    kind = "audio"

    def __init__(self, silent_gaps=False):
        super().__init__()
        self._silent_gaps = silent_gaps  # like a phone: send nothing at all while quiet
        self._pcm, self._n, self._start = np.zeros(0, "float32"), 0, None
        self._noise = np.random.default_rng(1).normal(0, 2e-4, RATE).astype("float32")
        self.spoke_until = 0.0  # when the last speech sample went out

    def say(self, pcm):
        self._pcm = np.concatenate([self._pcm, pcm])

    @property
    def talking(self):
        return len(self._pcm) > 0

    async def recv(self):
        self._start = self._start or now()
        await asyncio.sleep(max(0, self._start + self._n * FRAME / RATE - now()))
        while self._silent_gaps and not self.talking and self._n > 10:
            await asyncio.sleep(FRAME / RATE)
            self._n += 1
        k = (self._n * FRAME) % (RATE - FRAME)
        x = self._noise[k : k + FRAME].copy()
        if n := min(len(self._pcm), FRAME):
            x[:n] = self._pcm[:n]
            self._pcm = self._pcm[n:]
            self.spoke_until = now() + n / RATE
        f = av.AudioFrame.from_ndarray((np.clip(x, -1, 1) * 32767).astype("int16")[None], format="s16", layout="mono")
        f.sample_rate, f.pts, f.time_base = RATE, self._n * FRAME, fractions.Fraction(1, RATE)
        self._n += 1
        return f


class Caller:
    def __init__(self, base, business, silent_gaps=False, screen=True):
        self.base, self.business, self._screen = base, business, screen
        self.messages = []  # what the server sent to the screen
        self.voice, self.sounds = Voice(silent_gaps), []  # (time, seconds) of every audible stretch received
        self.closed = asyncio.Event()

    async def __aenter__(self):
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.pc.addTrack(self.voice)
        if self._screen:
            self.pc.createDataChannel("screen").on("message", lambda m: self.messages.append(json.loads(m)))

        @self.pc.on("track")
        def on_track(track):
            self._listener = asyncio.create_task(self._listen(track))

        @self.pc.on("connectionstatechange")
        def on_state():
            if self.pc.connectionState in ("closed", "failed", "disconnected"):
                self.closed.set()

        await self.pc.setLocalDescription(await self.pc.createOffer())
        async with httpx.AsyncClient(base_url=self.base, timeout=30) as http:
            r = await http.post("/api/session", json={"business": self.business})
            r.raise_for_status()
            self.token = r.json()["token"]
            r = await http.post("/api/offer", json={"token": self.token, "sdp": self.pc.localDescription.sdp})
            r.raise_for_status()
        await self.pc.setRemoteDescription(RTCSessionDescription(**r.json()))
        return self

    async def __aexit__(self, *_):
        await self.pc.close()
        self._listener.cancel()
        await asyncio.gather(self._listener, return_exceptions=True)

    async def keypad(self, timeout=10.0):
        """Wait for the server to open the keypad, and return its ID."""
        end = now() + timeout
        while now() < end:
            if self.messages and self.messages[-1].get("open"):
                return self.messages[-1]["id"]
            await asyncio.sleep(0.02)
        return None

    async def press(self, opening, digits=None, token=None):
        async with httpx.AsyncClient(base_url=self.base) as http:
            body = {"token": token or self.token, "id": opening} | ({} if digits is None else {"digits": digits})
            return await http.post("/api/keypad", json=body)

    async def _listen(self, track):
        try:
            while True:
                f = await track.recv()
                t = now()
                x = np.abs(f.to_ndarray().astype("float32").reshape(-1, len(f.layout.channels)).max(axis=1)) / 32768
                loud = np.flatnonzero(x > AUDIBLE)
                if len(loud):
                    self.sounds.append((t + loud[0] / f.sample_rate, (loud[-1] - loud[0] + 1) / f.sample_rate))
        except Exception:
            self.closed.set()

    async def hear(self, since, timeout=10.0):
        """When the agent was first heard after `since`, or None."""
        end = now() + timeout
        while now() < end and not self.closed.is_set():
            for t, _ in reversed(self.sounds):
                if t < since:
                    break
                first = t
            else:
                t = since - 1
            if self.sounds and self.sounds[-1][0] >= since:
                return first
            await asyncio.sleep(0.01)
        return None

    async def quiet(self, seconds=0.7, timeout=30.0):
        """Wait until the agent has been silent for a while."""
        end = now() + timeout
        while now() < end and not self.closed.is_set():
            if self.sounds and now() - self.sounds[-1][0] > seconds:
                return
            await asyncio.sleep(0.02)

    async def ask(self, pcm):
        """Say something and return the seconds until the reply was heard, or None."""
        self.voice.say(pcm)
        while self.voice.talking:
            await asyncio.sleep(0.005)
        spoke = self.voice.spoke_until
        first = await self.hear(spoke)
        return None if first is None else first - spoke


def clip(path):
    """A clip at 48 kHz, cut at its last speech sample."""
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    x = soxr.resample(x[:, 0], sr, RATE)
    loud = np.flatnonzero(np.abs(x) > np.abs(x).max() * 0.05)
    return x[loud[0] : loud[-1] + 1]


async def measure(base, clips, turns, callers, businesses):
    waits, missed, left = [], 0, turns

    async def one(i):
        nonlocal missed, left
        async with Caller(base, businesses[i % len(businesses)]) as c:
            await c.hear(0)
            await c.quiet()
            while left > 0 and not c.closed.is_set():
                left -= 1
                wait = await c.ask(clips[(left * 7) % len(clips)])
                waits.append(wait)
                await c.quiet()

    await asyncio.gather(*(one(i) for i in range(callers)))
    return waits


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base", default="http://127.0.0.1:8700")
    p.add_argument("--clips", default="bench/audio/clips/say", help="folder of recordings to speak")
    p.add_argument("--turns", type=int, default=10)
    p.add_argument("--callers", type=int, default=1)
    p.add_argument("--businesses", nargs="+", default=["tarangini", "mithila", "kaveriya"])
    p.add_argument("--out", help="write every wait as JSON")
    a = p.parse_args()
    clips = [clip(f) for f in sorted(Path(a.clips).glob("*.wav"))]
    waits = asyncio.run(measure(a.base, clips, a.turns, a.callers, a.businesses))
    heard = [w for w in waits if w is not None]
    if a.out:
        Path(a.out).write_text(json.dumps(waits))
    if heard:
        print(f"{len(heard)} replies heard, {len(waits) - len(heard)} missed; wait p50 {np.percentile(heard, 50) * 1000:.0f} ms, "
              f"p95 {np.percentile(heard, 95) * 1000:.0f} ms, longest {max(heard) * 1000:.0f} ms")


if __name__ == "__main__":
    main()
