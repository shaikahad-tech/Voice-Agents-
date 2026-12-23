"""A stand-in for Plivo, written from docs/channels.md and not from voice_agent/phone.py. It signs, delays and loses things.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import random
import re
import secrets
import time
import uuid
from urllib.parse import urlencode

import httpx
import numpy as np
import websockets
from aiohttp import web
from pipecat.audio import g711

RATE, PIECE = 8000, 160  # 20 ms


class FakePlivo:
    """The provider's API. `ended` lists the calls that were hung up through it."""

    def __init__(self, token="plivo-test-token", auth_id="MATEST"):
        self.token, self.auth_id, self.ended, self.fail = token, auth_id, [], 0

    async def __aenter__(self):
        app = web.Application()
        app.router.add_delete("/v1/Account/{account}/Call/{call}/", self._delete)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{self._runner.addresses[0][1]}"
        return self

    async def __aexit__(self, *_):
        await self._runner.cleanup()

    async def _delete(self, request):
        if self.fail:
            self.fail -= 1
            return web.Response(status=500)
        want = "Basic " + base64.b64encode(f"{self.auth_id}:{self.token}".encode()).decode()
        if request.headers.get("Authorization") != want or request.match_info["account"] != self.auth_id:
            return web.Response(status=401)
        self.ended.append(request.match_info["call"])
        return web.Response(status=204)

    def headers(self, text, token=None):
        nonce = secrets.token_hex(10)
        mac = hmac.new((token or self.token).encode(), f"{text}.{nonce}".encode(), hashlib.sha256).digest()
        return {"X-Plivo-Signature-V3": base64.b64encode(mac).decode(), "X-Plivo-Signature-V3-Nonce": nonce}


class PhoneCaller:
    """One caller on a phone line: 8 kHz mu-law, with delay variation and lost pieces if asked."""

    def __init__(self, plivo, server, public, to, sender="919800000001", jitter=0.0, loss=0.0, seed=1):
        self.plivo, self.server, self.public, self.to, self.sender = plivo, server, public, to, sender
        self.call, self.stream = str(uuid.uuid4()), str(uuid.uuid4())
        self._jitter, self._loss, self._rng = jitter, loss, random.Random(seed)
        self.heard, self.sent_events, self.spoke_until, self.problems = [], [], 0.0, []
        self._pcm, self.closed = np.zeros(0, "int16"), asyncio.Event()

    async def webhook(self, path, token=None, change=None, **more):
        params = {"CallUUID": self.call, "From": self.sender, "To": self.to, "Direction": "inbound", **more}
        text = self.public + path + "".join(f"{k}{params[k]}" for k in sorted(params))
        headers = {**self.plivo.headers(text, token), "Content-Type": "application/x-www-form-urlencoded"}
        async with httpx.AsyncClient() as http:
            return await http.post(self.server + path, content=urlencode({**params, **(change or {})}), headers=headers)

    async def dial(self):
        r = await self.webhook("/phone/answer", Event="StartApp", CallStatus="ringing")
        r.raise_for_status()
        m = re.search(r"<Stream ([^>]*)>([^<]+)</Stream>", r.text)
        if not m:
            return False
        assert 'bidirectional="true"' in m[1] and 'contentType="audio/x-mulaw;rate=8000"' in m[1]
        self.address = m[2]
        await self.open(self.address)
        return True

    async def open(self, address, call=None, token=None):
        local = address.replace(self.public.replace("https", "wss"), self.server.replace("http", "ws"))
        self.ws = await websockets.connect(local, additional_headers=self.plivo.headers(address, token))
        await self._send({"event": "start", "start": {"callId": call or self.call, "streamId": self.stream, "accountId": self.plivo.auth_id,
                                                       "tracks": ["inbound"], "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000}}})
        self._tasks = [asyncio.create_task(self._talk()), asyncio.create_task(self._listen())]

    async def _send(self, m):
        self._n = getattr(self, "_n", 0) + 1
        await self.ws.send(json.dumps({"sequenceNumber": self._n, "streamId": self.stream, "extra_headers": "{}", **m}))

    def say(self, pcm8k):
        self._pcm = np.concatenate([self._pcm, pcm8k])

    async def press(self, keys, gap=0.1):
        for k in keys:
            await self._send({"event": "dtmf", "dtmf": {"track": "inbound", "digit": k, "timestamp": str(int(time.time() * 1000))}})
            await asyncio.sleep(gap)

    async def _talk(self):
        t0, n = time.monotonic(), 0
        noise = np.random.default_rng(1).integers(-6, 7, RATE).astype("int16")
        try:
            while True:
                await asyncio.sleep(max(0, t0 + n * 0.02 - time.monotonic()) + self._rng.random() * self._jitter)
                k = n * PIECE % (RATE - PIECE)
                x, n = noise[k : k + PIECE].copy(), n + 1
                if m := min(len(self._pcm), PIECE):
                    x[:m] += self._pcm[:m]
                    self._pcm, self.spoke_until = self._pcm[m:], time.monotonic()
                if self._rng.random() >= self._loss:
                    await self._send({"event": "media", "media": {"track": "inbound", "timestamp": str(int(time.time() * 1000)), "chunk": n,
                                                                   "payload": base64.b64encode(g711.pcm_to_ulaw(x.tobytes())).decode()}})
        except websockets.ConnectionClosed:
            self.closed.set()

    async def _listen(self):
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                self.sent_events.append(m["event"])
                if m["event"] == "playAudio":
                    if len(raw) > 64_000 or m["media"]["contentType"] != "audio/x-mulaw" or int(m["media"]["sampleRate"]) != 8000:
                        self.problems.append("bad playAudio")
                    x = np.abs(np.frombuffer(g711.ulaw_to_pcm(base64.b64decode(m["media"]["payload"])), "int16"))
                    if x.max(initial=0) > 300:
                        self.heard.append(time.monotonic())
                elif m["event"] not in ("clearAudio", "checkpoint") or m.get("streamId") != self.stream:
                    self.problems.append(f"undocumented message {m['event']}")
        except websockets.ConnectionClosed:
            pass
        self.closed.set()

    async def hear(self, since, timeout=10.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end and not self.closed.is_set():
            if first := next((t for t in self.heard if t >= since), None):
                return first
            await asyncio.sleep(0.01)
        return None

    async def quiet(self, gap=0.7):
        while not self.closed.is_set() and (not self.heard or time.monotonic() - self.heard[-1] < gap):
            await asyncio.sleep(0.02)

    async def ask(self, pcm8k, timeout=10.0):
        self.say(pcm8k)
        while len(self._pcm):
            await asyncio.sleep(0.005)
        t = await self.hear(self.spoke_until, timeout)
        return t and t - self.spoke_until

    async def leave(self, webhook=True):
        for t in self._tasks:
            t.cancel()
        await self.ws.close()
        if webhook:
            await self.webhook("/phone/hangup", Event="Hangup", CallStatus="completed",
                               AnswerTime="2026-12-23 10:00:00", EndTime="2026-12-23 10:00:41")
