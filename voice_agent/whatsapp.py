"""WhatsApp calls that a customer starts, through Meta's Business Calling API: signed webhooks, then WebRTC audio.

UNVERIFIED: written from Meta's documents (docs/channels.md) and tested only against tools/fake_meta.py. Never used with a real account.
Keys pressed on WhatsApp arrive inside the audio stream (RFC 4733), which the WebRTC library here cannot read, so there is no keypad.
"""

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import time
from dataclasses import dataclass, field

import aiohttp
from fastapi import HTTPException, Request, Response
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

from voice_agent.channel import CHECKED, Host, Recent, body, logger, masked, until
from voice_agent.config import ConfigError

UNKNOWN = ["how the access token is sent with each request (assumed: a Bearer header)", "whether customers in India can start calls to a business",
           "which of 'to' and 'from' is the caller (Meta's samples disagree; only the phone number ID is relied on)"]
MAX_BODY = 3_000_000  # Meta's stated limit
STALE_S = 60  # an unanswered call is over by then
MEDIA_S = 15  # Meta drops a call after 20 s without our media


@dataclass(frozen=True)
class Account:
    app_secret: str = field(repr=False)
    verify_token: str = field(repr=False)
    access_token: str = field(repr=False)
    graph: str  # https://graph.facebook.com/<version>
    numbers: dict[str, str]  # phone number ID -> business ID

    @classmethod
    def from_env(cls, businesses, env=None):
        env = os.environ if env is None else env
        names = ("WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN", "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_GRAPH_URL")
        if missing := [n for n in names if not env.get(n)]:
            raise ConfigError(f"the WhatsApp channel is on, but {', '.join(missing)} is empty")
        if not env.get("VOICE_PUBLIC_URL"):  # the server refuses any Host it was not told, so Meta's calls would all be turned away
            raise ConfigError("the WhatsApp channel is on, but VOICE_PUBLIC_URL is empty")
        if env.get(CHECKED, "") != "yes":
            raise ConfigError(f"the WhatsApp channel has never met a real account. Still unknown: {'; '.join(UNKNOWN)}. Follow docs/channels.md, then set {CHECKED}=yes")
        numbers = {b.whatsapp: b.id for b in businesses.values() if b.whatsapp}
        if not numbers:
            raise ConfigError("the WhatsApp channel is on, but no business file has a WhatsApp phone number ID")
        return cls(*(env[n] for n in names), numbers)


def signed(secret: str, raw: bytes, header: str) -> bool:
    return hmac.compare_digest(b"sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest().encode(), header.encode())


def add(app, host: Host, account: Account):
    started, ended, tasks = Recent(), Recent(), set()

    @app.get("/whatsapp")
    async def verify(request: Request):
        q = request.query_params
        if q.get("hub.mode") != "subscribe" or not hmac.compare_digest(q.get("hub.verify_token", "").encode(), account.verify_token.encode()):
            raise HTTPException(403, "wrong token")
        return Response(q.get("hub.challenge", ""), media_type="text/plain")

    @app.post("/whatsapp")
    async def webhook(request: Request):
        raw = await body(request, MAX_BODY)
        if not signed(account.app_secret, raw, request.headers.get("x-hub-signature-256", "")):
            raise HTTPException(403, "bad signature")
        for number_id, call in _calls(raw):
            task = asyncio.create_task(_event(number_id, call), name="whatsapp-event")  # answer Meta first, work after
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        return Response()

    async def _event(number_id, call):
        wa_id = call["id"]
        call_id = "whatsapp-" + hashlib.sha256(wa_id.encode()).hexdigest()[:32]
        if call["event"] == "terminate":
            if ended.first(wa_id) and call_id in host.calls:
                await host.calls[call_id][0].cancel()
            return
        business = account.numbers.get(number_id)
        if call["event"] != "connect" or call.get("direction") != "USER_INITIATED" or not started.first(wa_id) or ended.get(wa_id):
            return
        if abs(time.time() - call["at"]) > STALE_S:
            logger.warning("an old WhatsApp call notice was ignored")
            return
        if not business or host.draining():
            logger.warning("WhatsApp call from %s refused", masked(str(call.get("from", ""))))
            await tell(number_id, wa_id, "reject")
            return
        place = host.admission.take(business)
        if not place:
            host.metrics.alerts.once("call refused", "whatsapp")
            await tell(number_id, wa_id, "reject")
            return
        connection, launched = SmallWebRTCConnection(ice_servers=[]), False
        try:
            await connection.initialize(sdp=call["sdp"], type="offer")
            answer = {"sdp_type": "answer", "sdp": connection.get_answer()["sdp"]}
            if not await tell(number_id, wa_id, "pre_accept", session=answer):
                raise ConnectionError("pre_accept was refused")
            async with asyncio.timeout(MEDIA_S):
                while connection.pc.connectionState != "connected":
                    if connection.pc.connectionState in ("failed", "closed") or ended.get(wa_id):
                        raise ConnectionError("the audio did not connect")
                    await asyncio.sleep(0.02)
            if not await tell(number_id, wa_id, "accept", session=answer):  # must be the same answer
                raise ConnectionError("accept was refused")
            if ended.get(wa_id):
                raise ConnectionError("the caller left")

            async def after():
                await connection.disconnect()
                await end(number_id, wa_id)

            transport = SmallWebRTCTransport(webrtc_connection=connection, params=TransportParams(audio_in_enabled=True, audio_out_enabled=True))
            host.launch(business, call_id, "whatsapp", transport, place, after=after)
            launched = True
        except Exception as e:
            logger.warning("a WhatsApp call could not be set up: %s", type(e).__name__)
        finally:
            if not launched:
                place.release()
                await connection.disconnect()
                await end(number_id, wa_id)

    async def end(number_id, wa_id):
        """Meta asks for this even when the audio has already stopped."""
        if not ended.get(wa_id) and not await until(lambda: tell(number_id, wa_id, "terminate")):
            host.metrics.alerts.once("a WhatsApp call may still be open at the provider")

    async def tell(number_id, wa_id, action, **more) -> bool:
        data = {"messaging_product": "whatsapp", "call_id": wa_id, "action": action, **more}
        try:
            async with (aiohttp.ClientSession(headers={"Authorization": f"Bearer {account.access_token}"}, timeout=aiohttp.ClientTimeout(total=5)) as http,
                        http.post(f"{account.graph}/{number_id}/calls", json=data) as r):
                ok = r.status == 200 and (await r.json()).get("success") is True
                if not ok:
                    logger.warning("WhatsApp refused %s: status %d", action, r.status)
                return ok
        except (aiohttp.ClientError, TimeoutError, ValueError, AttributeError) as e:
            logger.warning("WhatsApp could not be reached for %s: %s", action, type(e).__name__)
            return False


def _calls(raw: bytes) -> list[tuple[str, dict]]:
    """(phone number ID, call) for every well-formed call event. Others are skipped one by one: a webhook may hold several calls."""
    out = []
    try:
        changes = [c for e in json.loads(raw)["entry"] for c in e["changes"] if c["field"] == "calls"]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        logger.warning("a WhatsApp webhook could not be read")
        return out
    for change in changes:
        try:
            number_id, calls = str(change["value"]["metadata"]["phone_number_id"]), list(change["value"].get("calls", []))
        except (KeyError, TypeError, AttributeError):
            continue
        for c in calls:
            try:
                sdp, at = (c.get("session") or {}).get("sdp", ""), float(c.get("timestamp") or 0)
                good = re.fullmatch(r"\S{1,300}", c["id"]) and isinstance(c["event"], str) and math.isfinite(at)
                if good and (c["event"] != "connect" or "m=audio" in sdp):
                    out.append((number_id, {**c, "sdp": sdp, "at": at}))
            except (ValueError, KeyError, TypeError, AttributeError):
                logger.warning("a WhatsApp call notice could not be read")
    return out
