"""Phone calls through Plivo: a signed webhook announces a call, then its audio comes over a signed WebSocket.

UNVERIFIED: written from Plivo's documents (docs/channels.md) and tested only against tools/fake_plivo.py. Never used with a real account.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.sax.saxutils import escape

import aiohttp
from fastapi import HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pipecat.frames.frames import Frame
from pipecat.serializers.plivo import PlivoFrameSerializer
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport

from voice_agent.channel import CHECKED, Host, Recent, body, logger, masked, until
from voice_agent.config import ConfigError
from voice_agent.record import Turn

UNKNOWN = ["whether two-way streaming works on Indian numbers", "the order of parameters in a real V3 signature (the documents' own example is inconsistent)",
           "the full list of parameters sent when a call comes in"]
FORMAT = "audio/x-mulaw;rate=8000"  # always stated: Plivo's pages disagree on the default
STREAM_S = 60  # an announced call must open its audio within this time
START_S = 5
PULSE_S = 30
MAX_BODY = 20_000
KNOWN = {"media", "dtmf", "playedStream", "clearedAudio", "start", "stop"}


@dataclass(frozen=True)
class Account:
    auth_id: str
    token: str = field(repr=False)
    public_url: str  # https://host, as Plivo sees it
    numbers: dict[str, str]  # number called -> business ID
    api: str = "https://api.plivo.com"

    @classmethod
    def from_env(cls, businesses, env=None):
        env = os.environ if env is None else env
        got = {k: env.get(k, "") for k in ("PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN", "VOICE_PUBLIC_URL")}
        if missing := [k for k, v in got.items() if not v]:
            raise ConfigError(f"the phone channel is on, but {', '.join(missing)} is empty")
        if env.get(CHECKED, "") != "yes":
            raise ConfigError(f"the phone channel has never met a real account. Still unknown: {'; '.join(UNKNOWN)}. Follow docs/channels.md, then set {CHECKED}=yes")
        if not re.fullmatch(r"https://[\w.-]+(?::\d+)?", got["VOICE_PUBLIC_URL"]):
            raise ConfigError("VOICE_PUBLIC_URL must look like https://calls.example.com, with no path")
        numbers = {b.phone: b.id for b in businesses.values() if b.phone}
        if not numbers:
            raise ConfigError("the phone channel is on, but no business file has a phone number")
        return cls(got["PLIVO_AUTH_ID"], got["PLIVO_AUTH_TOKEN"], got["VOICE_PUBLIC_URL"], numbers)


def sign(token: str, url: str, nonce: str, params: list[tuple[str, str]] = ()) -> str:
    """Plivo's V3 signature: the URL, each parameter's name and value in order of name, a dot and the nonce."""
    text = url + "".join(k + v for k, v in sorted(params)) + "." + nonce
    return base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha256).digest()).decode()


def signed(account, headers, url, params=()) -> bool:
    nonce, given = headers.get("x-plivo-signature-v3-nonce", ""), headers.get("x-plivo-signature-v3", "")
    right = sign(account.token, url, nonce, params).encode()
    return bool(nonce) and any([hmac.compare_digest(right, g.strip().encode()) for g in given.split(",")])


def socket_url(url: str) -> str:
    """How Plivo writes a stream's address before signing it: the path decoded, the query decoded and sorted, first value only."""
    u = urlsplit(url)
    first = {}
    for k, v in parse_qsl(u.query, keep_blank_values=True):
        first.setdefault(k, v)
    query = "&".join(f"{k}={v}" for k, v in sorted(first.items()))
    return f"{u.scheme}://{u.netloc}{unquote(u.path)}" + (f"?{query}" if query else "")


class Serializer(PlivoFrameSerializer):
    """The library's, except that a message it does not know is dropped without being logged: it may hold what a caller typed."""

    async def deserialize(self, data: str | bytes) -> list[Frame]:
        try:
            m = json.loads(data)
            if m.get("event") not in KNOWN or m["event"] == "dtmf" and m["dtmf"]["digit"] not in set("0123456789*#"):
                return []
            return await super().deserialize(data)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return []


def xml(*parts: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{"".join(parts)}</Response>', media_type="application/xml")


def add(app, host: Host, account: Account):
    announced: Recent = Recent(STREAM_S)  # one-time key -> (provider's call ID, business ID)
    keys, ended, nonces = Recent(), Recent(), Recent()
    socket_base = account.public_url.replace("https://", "wss://", 1)

    async def webhook(request: Request, path: str) -> dict[str, str]:
        raw = await body(request, MAX_BODY)
        try:
            params = parse_qsl(raw.decode(), keep_blank_values=True)
        except UnicodeDecodeError:
            raise HTTPException(400, "bad request") from None
        if not signed(account, request.headers, account.public_url + path, params):
            raise HTTPException(403, "bad signature")
        return dict(params)

    @app.post("/phone/answer")
    async def answer(request: Request):
        p = await webhook(request, "/phone/answer")
        call_uuid, business = p.get("CallUUID", ""), account.numbers.get(re.sub(r"\D", "", p.get("To", "")))
        if not re.fullmatch(r"[\w-]{8,64}", call_uuid):
            raise HTTPException(400, "bad request")
        if not business or host.draining() or ended.get(call_uuid):
            logger.warning("phone call from %s refused", masked(p.get("From", "")))
            return xml('<Hangup reason="rejected"/>')
        # The same webhook sent again gets the same one-time address, so it cannot start a second call.
        if keys.first(call_uuid, secrets.token_urlsafe(24)):
            announced.first(keys.get(call_uuid), (call_uuid, business))
        address = f"{socket_base}/phone/stream/{keys.get(call_uuid)}"
        # keepCallAlive makes Plivo wait for the stream to end, then run Hangup.
        return xml(f'<Stream bidirectional="true" audioTrack="inbound" keepCallAlive="true" contentType="{FORMAT}">{escape(address)}</Stream>', "<Hangup/>")

    @app.post("/phone/hangup")
    async def hangup(request: Request):
        p = await webhook(request, "/phone/hangup")
        call_uuid = p.get("CallUUID", "")
        if not ended.first(call_uuid):
            return Response()
        if key := keys.get(call_uuid):
            announced.pop(key)
        if (call_id := f"phone-{call_uuid}") in host.calls:
            await host.calls[call_id][0].cancel()
        if (length := _seconds(p.get("AnswerTime"), p.get("EndTime"))) is not None:
            business = account.numbers.get(re.sub(r"\D", "", p.get("To", "")), "")
            host.state.recorder.add(Turn(call_id, business, "phone", 0, "billing", ms={"length": length * 1000, "billed": math.ceil(length / PULSE_S) * PULSE_S * 1000}))
        return Response()

    @app.websocket("/phone/stream/{key}")
    async def stream(ws: WebSocket, key: str):
        found = announced.get(key)
        nonce = ws.headers.get("x-plivo-signature-v3-nonce", "")
        if not found or not signed(account, ws.headers, socket_url(f"{socket_base}/phone/stream/{key}")) or not nonces.first(nonce):
            await ws.close(1008)  # before accepting, so the provider sees a refusal
            return
        announced.pop(key)
        call_uuid, business = found
        await ws.accept()
        end = lambda: until(lambda: hang_up(account, call_uuid))  # noqa: E731
        try:
            async with asyncio.timeout(START_S):
                while (first := json.loads(await ws.receive_text())).get("event") != "start":
                    pass
            stream_id = first["start"]["streamId"]
            if first["start"]["callId"] != call_uuid:
                raise ValueError("another call's stream")
        except (TimeoutError, ValueError, KeyError, TypeError, AttributeError, RecursionError, RuntimeError, WebSocketDisconnect):
            await _close(ws)
            await end()
            return
        call_id = f"phone-{call_uuid}"
        place = None if ended.get(call_uuid) or host.draining() else host.admission.take(business)
        if not place:
            host.metrics.alerts.once("call refused", "phone")
            await _close(ws)
            await end()
            return
        over = asyncio.Event()

        async def after():
            if not ended.get(call_uuid) and not await end():
                host.metrics.alerts.once("a phone call may still be open at the provider", call_uuid)
            over.set()

        serializer = Serializer(stream_id, call_uuid, params=PlivoFrameSerializer.InputParams(auto_hang_up=False))
        transport = FastAPIWebsocketTransport(ws, FastAPIWebsocketParams(audio_in_enabled=True, audio_out_enabled=True, serializer=serializer, allowed_origins=[]))
        try:
            host.launch(business, call_id, "phone", transport, place, keys=True, after=after)
        except BaseException:
            place.release()
            raise
        await over.wait()  # returning would close the socket


async def _close(ws):
    try:
        await ws.close()
    except RuntimeError:
        pass  # the provider closed it first


async def hang_up(account: Account, call_uuid: str) -> bool:
    """Without a call ID this request would end every call in the account, so the ID is checked here too."""
    if not re.fullmatch(r"[\w-]{8,64}", call_uuid):
        raise ValueError("no call ID")
    async with (aiohttp.ClientSession(auth=aiohttp.BasicAuth(account.auth_id, account.token), timeout=aiohttp.ClientTimeout(total=5)) as http,
                http.delete(f"{account.api}/v1/Account/{account.auth_id}/Call/{call_uuid}/") as r):
        return r.status in (204, 404)  # ended now, or already over


def _seconds(start, end) -> float | None:
    def read(t):
        return time.mktime(time.strptime(t[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S"))

    try:
        return max(0.0, read(end) - read(start))
    except (TypeError, ValueError):
        return None
