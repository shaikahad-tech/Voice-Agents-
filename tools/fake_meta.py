"""A stand-in for WhatsApp Business Calling, written from docs/channels.md and not from voice_agent/whatsapp.py.

Not like the real one: it is not ICE-lite, it is on the same machine, and it sends no key tones.
"""

import asyncio
import hashlib
import hmac
import json
import secrets
import time

import httpx
from aiohttp import web
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from tools.caller import Caller, Voice


class FakeMeta:
    """The Graph API. `log` lists (call ID, action). refuse: actions to answer with an error."""

    def __init__(self, secret="app-secret", access="access-token"):
        self.secret, self.access, self.log, self.refuse, self.answers, self.problems = secret, access, [], set(), {}, []

    async def __aenter__(self):
        app = web.Application()
        app.router.add_post("/v1/{number}/calls", self._calls)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        self.url = f"http://127.0.0.1:{self._runner.addresses[0][1]}/v1"
        return self

    async def __aexit__(self, *_):
        await self._runner.cleanup()

    async def _calls(self, request):
        m = await request.json()
        error = lambda text: web.json_response({"error": {"message": text, "type": "OAuthException", "code": 100, "fbtrace_id": "x"}}, status=400)  # noqa: E731
        if request.headers.get("Authorization") != f"Bearer {self.access}":
            return web.json_response({"error": {"message": "bad token", "code": 190}}, status=401)
        call, action = m["call_id"], m["action"]
        self.log.append((call, action))
        done = [a for c, a in self.log[:-1] if c == call]
        if m.get("messaging_product") != "whatsapp" or action in self.refuse:
            return error("refused")
        if action in ("pre_accept", "accept"):
            sdp = m["session"]["sdp"]
            if m["session"]["sdp_type"] != "answer" or "\r\n" not in sdp or "a=fingerprint" not in sdp:
                self.problems.append("bad SDP answer")
            if action == "accept" and self.answers.get(call, sdp) != sdp:
                self.problems.append("accept does not match pre_accept")
            if action == "accept" and "pre_accept" not in done:
                self.problems.append("accept before pre_accept")
            if action not in done and call not in self.answers:
                self.answers[call] = sdp
        return web.json_response({"messaging_product": "whatsapp", "success": True})

    def actions(self, call):
        return [a for c, a in self.log if c == call]


class WhatsAppCaller(Caller):
    def __init__(self, meta, base, number_id, connect_media=True):
        self.meta, self.base, self.number_id, self._media = meta, base, number_id, connect_media
        self.voice, self.sounds, self.closed, self.id = Voice(), [], asyncio.Event(), f"wacid.{secrets.token_hex(12)}"
        self.messages = []

    async def webhook(self, event, secret=None, at=None, change=b"", **more):
        call = {"id": self.id, "to": "918000000001", "from": "919800000001", "event": event, "timestamp": str(int(at or time.time())),
                "direction": "USER_INITIATED", **more}
        value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": self.number_id, "display_phone_number": "918000000001"},
                 "contacts": [{"profile": {"name": "Test"}, "wa_id": "919800000001"}], "calls": [call]}
        raw = json.dumps({"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "calls", "value": value}]}]}).encode()
        mac = hmac.new((secret or self.meta.secret).encode(), raw, hashlib.sha256).hexdigest()
        async with httpx.AsyncClient() as http:
            return await http.post(f"{self.base}/whatsapp", content=raw + change, headers={"X-Hub-Signature-256": f"sha256={mac}"})

    async def offer(self):
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.pc.addTrack(self.voice)

        @self.pc.on("track")
        def on_track(track):
            self._listener = asyncio.create_task(self._listen(track))

        @self.pc.on("connectionstatechange")
        def on_state():
            if self.pc.connectionState in ("closed", "failed", "disconnected"):
                self.closed.set()

        await self.pc.setLocalDescription(await self.pc.createOffer())
        return {"sdp_type": "offer", "sdp": self.pc.localDescription.sdp}

    async def __aenter__(self):
        session = await self.offer()
        (await self.webhook("connect", session=session)).raise_for_status()
        for _ in range(200):
            if self.id in self.meta.answers or "reject" in self.meta.actions(self.id):
                break
            await asyncio.sleep(0.02)
        if self._media and self.id in self.meta.answers:
            await self.pc.setRemoteDescription(RTCSessionDescription(self.meta.answers[self.id], "answer"))
        return self

    async def __aexit__(self, *_):
        await self.pc.close()
        if task := getattr(self, "_listener", None):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
