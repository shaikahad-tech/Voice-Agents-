"""HTTP: hands out session tokens, starts web calls, reports health. `python -m voice_agent`."""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from loguru import logger as pipecat_log
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from voice_agent.call import Call
from voice_agent.config import ROOT, ConfigError, Settings, load_businesses, load_script
from voice_agent.desk import Desk
from voice_agent.llm import FakeLlm
from voice_agent.numbers import SAY
from voice_agent.record import Costs, Recorder
from voice_agent.speech.pool import SpeechConfig, SpeechPool
from voice_agent.store import Store

logger = logging.getLogger(__name__)


class Tokens:
    """Signed, short-lived, single-use. The business ID comes only from here, never from the caller."""

    def __init__(self, secret: bytes, seconds: int, per_minute: int):
        self._secret, self._seconds, self._per_minute = secret, seconds, per_minute
        self._issued: deque[float] = deque()
        self._used: dict[str, float] = {}

    def _sign(self, body: str) -> str:
        return base64.urlsafe_b64encode(hmac.digest(self._secret, body.encode(), hashlib.sha256)).decode().rstrip("=")

    def issue(self, business: str) -> str:
        t = time.time()
        while self._issued and self._issued[0] < t - 60:
            self._issued.popleft()
        if len(self._issued) >= self._per_minute:
            raise HTTPException(429, "too many new sessions, try again in a minute")
        self._issued.append(t)
        body = base64.urlsafe_b64encode(json.dumps({"b": business, "c": secrets.token_hex(8), "e": t + self._seconds}).encode()).decode().rstrip("=")
        return f"{body}.{self._sign(body)}"

    def check(self, token: str, expired_ok=False) -> tuple[str, str]:
        """(business ID, call ID), or 401."""
        body, _, sign = token.partition(".")
        if not hmac.compare_digest(sign.encode(), self._sign(body).encode()):
            raise HTTPException(401, "invalid session")
        d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if d["e"] < time.time() and not expired_ok:
            raise HTTPException(401, "session expired")
        return d["b"], d["c"]

    def use(self, call_id: str):
        t = time.time()
        self._used = {c: e for c, e in self._used.items() if e > t}
        if call_id in self._used:
            raise HTTPException(401, "session already used")
        self._used[call_id] = t + self._seconds


class NewSession(BaseModel):
    business: str = Field(max_length=40)


class Offer(BaseModel):
    """Exactly these fields: there is no way to renegotiate a call or pass anything into the conversation."""

    model_config = {"extra": "forbid"}
    token: str = Field(max_length=1000)
    sdp: str = Field(max_length=20000)


class HangUp(BaseModel):
    token: str = Field(max_length=1000)


class KeypadInput(BaseModel):
    """Sent when the page has shown the keypad (no digits), and when the caller presses Done."""

    model_config = {"extra": "forbid"}
    token: str = Field(max_length=1000)
    id: str = Field(max_length=32)
    digits: str | None = Field(default=None, max_length=20)


async def _render(pool, script, business) -> dict[str, bytes]:
    """Every line that never changes, made once at startup. Lines with fields other than digits are made during the call."""
    texts = {"opening": script.opening, **{k: v for k, v in script.lines.items() if k == "number_check" or "{" not in v}}
    if script.has_desk:
        texts |= {f"answer:{a.id}": a.say for a in business.answers}
        texts |= {f"step:{g.id}:{i}": f"{s.say} {s.check}" for g in business.guides for i, s in enumerate(g.steps)}
    if script.captures_numbers:
        before, after = texts.pop("number_check").split("{digits}")
        # Digits are spoken as part of a counting sentence would be, so each is recorded alone with a comma's intonation.
        texts |= {"number_check_before": before.strip(), "number_check_after": after.strip(" ,")} | {f"digit_{i}": f"{w}," for i, w in enumerate(SAY)}
    return {name: b"".join([pcm async for pcm in pool.speak(text)]) for name, text in texts.items()}


def create_app(settings: Settings, speech: SpeechConfig | None = None) -> FastAPI:
    businesses = load_businesses()
    scripts = {b.id: load_script(b, settings) for b in businesses.values()}
    stores = {b: Store(b, settings.data) for b in businesses}
    approved = {b.id: b.approved for b in businesses.values()}
    costs = Costs(ROOT / "cost/prices.toml", settings.llm_model)
    speech = speech or SpeechConfig() if settings.speech == "fake" else SpeechConfig.from_capacity(ROOT / "bench/results/capacity.json")
    tokens = Tokens(settings.session_secret, settings.token_seconds, settings.tokens_per_minute)
    calls: dict[str, tuple[Call, asyncio.Task]] = {}
    state = {"draining": False}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        fake, cfg = None, settings
        if settings.llm == "fake":
            fake = await asyncio.to_thread(FakeLlm)
            cfg = replace(settings, llm_url=fake.url)
        pool = await SpeechPool.start(speech)
        recorder = Recorder(settings.records)
        for s in stores.values():
            await asyncio.to_thread(s.setup)
        audio = {b: await _render(pool, s, businesses[b]) for b, s in scripts.items()}
        for name, value in {"pool": pool, "recorder": recorder, "audio": audio, "cfg": cfg, "fake": fake, "calls": calls}.items():
            setattr(app.state, name, value)
        logger.warning("ready on http://%s:%d", settings.host, settings.port)
        try:
            yield
        finally:
            state["draining"] = True
            if calls:
                logger.warning("waiting up to %d s for %d active calls", settings.drain_s, len(calls))
                await asyncio.wait([t for _, t in calls.values()], timeout=settings.drain_s)
            for call, _ in list(calls.values()):
                await call.cancel()
            await asyncio.gather(*(t for _, t in list(calls.values())), return_exceptions=True)
            await recorder.close()
            await pool.close()
            if fake:
                fake.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    if settings.loopback:  # otherwise another site could point its own name at this machine and pass the origin check
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
    app.state.settings = settings

    @app.exception_handler(Exception)
    async def oops(_request, exc):
        logger.error("unexpected error: %s", type(exc).__name__)
        return JSONResponse({"detail": "internal error"}, 500)

    @app.get("/")
    async def page():
        return FileResponse(ROOT / "voice_agent/web/index.html")

    @app.get("/health")
    async def health():
        ok = app.state.pool.healthy() and not state["draining"]
        return JSONResponse({"ready": ok, "active_calls": len(calls), "records_dropped": app.state.recorder.dropped}, 200 if ok else 503)

    @app.get("/api/businesses")
    async def list_businesses():
        return [{"id": b.id, "name": b.name} for b in businesses.values()]

    @app.post("/api/session")
    async def session(body: NewSession, request: Request):
        # A real business's own server will ask for tokens with its own credentials. This open route is for development only.
        if not settings.loopback:
            raise HTTPException(403, "sessions are only handed out on a local server")
        if request.headers.get("origin", f"http://{request.headers.get('host')}") != f"http://{request.headers.get('host')}":
            raise HTTPException(403, "wrong origin")
        if body.business not in businesses:
            raise HTTPException(404, "unknown business")
        return {"token": tokens.issue(body.business)}

    @app.post("/api/offer")
    async def offer(body: Offer):
        business_id, call_id = tokens.check(body.token)
        if state["draining"] or not app.state.pool.healthy():
            raise HTTPException(503, "not ready for calls")
        tokens.use(call_id)
        audio = re.search(r"^m=audio [1-9].*?(?=^m=|\Z)", body.sdp, re.M | re.S)
        # The WebRTC library accepts anything. A call that cannot carry sound both ways could never play the opening.
        if not audio or re.search(r"^a=(?:sendonly|recvonly|inactive)", audio[0], re.M):
            raise HTTPException(400, "the call could not be set up")
        connection = SmallWebRTCConnection(ice_servers=[])
        connection._pending_app_messages = deque(maxlen=0)  # Pipecat would keep every message a page sends, without limit
        try:
            await connection.initialize(sdp=body.sdp, type="offer")
            answer = connection.get_answer()
            if not answer:
                raise ValueError("no answer")
        except Exception as e:
            logger.warning("call %s could not be set up: %s", call_id, type(e).__name__)
            await connection.disconnect()
            raise HTTPException(400, "the call could not be set up") from None

        def show(message) -> bool:
            channel = connection._data_channel  # Pipecat drops messages silently when this is not open
            if not channel or channel.readyState != "open":
                return False
            connection.send_app_message(message)
            return True

        transport = SmallWebRTCTransport(webrtc_connection=connection, params=TransportParams(audio_in_enabled=True, audio_out_enabled=True))
        b, script = businesses[business_id], scripts[business_id]
        desk = script.has_desk and Desk(call_id, stores[b.id], approved[b.id], b.facts, script.lines, script.topics, script.statuses,
                                        b.hours, b.closed)
        call = Call(call_id, "web", b, script, app.state.audio[business_id], app.state.cfg, app.state.pool,
                    app.state.recorder, costs, show=show, desk=desk or None)

        async def run():
            try:
                await call.run(transport)
            except Exception:
                logger.exception("call %s failed", call_id)
            finally:
                calls.pop(call_id, None)
                await connection.disconnect()  # a call hung up before it began never reaches Pipecat's own clean-up

        call.connection = connection
        calls[call_id] = call, asyncio.create_task(run(), name=f"call-{call_id}")
        return {"sdp": answer["sdp"], "type": answer["type"]}

    @app.post("/api/keypad")
    async def keypad(body: KeypadInput):
        _, call_id = tokens.check(body.token, expired_ok=True)  # the token starts one call; the keypad may open minutes later
        if call_id not in calls:
            raise HTTPException(409, "the keypad is closed")
        call = calls[call_id][0]
        if body.digits is None:
            result = "shown" if call.keypad_shown(body.id) else "closed"
        else:
            result = call.keypad_digits(body.id, body.digits)
        if result == "closed":
            raise HTTPException(409, "the keypad is closed")
        return {"result": result}

    @app.post("/api/hangup")
    async def hangup(body: HangUp):
        _, call_id = tokens.check(body.token, expired_ok=True)  # an old token may still end its own call
        if call_id in calls:
            await calls[call_id][0].cancel()
        return {}

    return app


def quiet_logs():
    """Pipecat writes what callers and the agent say to its debug log, so only its warnings are kept.

    It also logs any message a page sends that it cannot read, in full. on_message is dropped: that text is the caller's to choose.
    """
    pipecat_log.remove()
    pipecat_log.add(sys.stderr, level="WARNING", format="{time:HH:mm:ss} {level} {name}: {message}", filter=lambda r: r["function"] != "on_message")


def main():
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    quiet_logs()
    load_dotenv(ROOT / ".env")
    try:
        settings = Settings.from_env()
        app = create_app(settings)
    except (ConfigError, FileNotFoundError, ValueError) as e:
        raise SystemExit(f"cannot start: {e}") from None
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning", access_log=False)

