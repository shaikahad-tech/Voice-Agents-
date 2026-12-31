"""HTTP: hands out session tokens, starts web calls, reports health. `python -m voice_agent`."""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from importlib.metadata import version
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from loguru import logger as pipecat_log
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from voice_agent import phone, whatsapp
from voice_agent.call import Call
from voice_agent.channel import Host
from voice_agent.config import ROOT, ConfigError, Settings, load_businesses, load_script
from voice_agent.desk import Desk
from voice_agent.flows.gate import Gate as FlowGate
from voice_agent.flows.pipeline import AgentCall
from voice_agent.limits import Admission, LlmGate, safe_calls
from voice_agent.llm import FakeLlm
from voice_agent.metrics import Metrics
from voice_agent.metrics import page as metrics_html
from voice_agent.numbers import SAY
from voice_agent.record import Costs, Recorder
from voice_agent.speech import sarvam
from voice_agent.speech.pool import OUT_RATE, SpeechConfig, SpeechLost, SpeechPool
from voice_agent.speech.sound import best_take, close_gaps, level
from voice_agent.store import Store, Unavailable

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


async def _spoken(pool, text, speech, folder) -> bytes:
    """A fixed line's sound, kept on disk. The name covers all that shapes it, so changed words or another voice never play old sound."""
    if speech.tts == "fake":
        return b"".join([pcm async for pcm in pool.speak(text)])
    checked = getattr(pool, "checks_itself", False)  # bought sound is kept as it came, so that a change here never buys it again
    made_by = f"{speech.tts}|{speech.voice}|{version('pocket-tts')}|{sys.platform}|{OUT_RATE}|{SOUND_VERSION if checked else 1}"
    even = (lambda pcm: pcm) if checked else (lambda pcm: level(close_gaps(pcm)))
    path = folder / f"{hashlib.sha256(f'{made_by}|{text}'.encode()).hexdigest()}.pcm"
    if path.exists():
        return even(await asyncio.to_thread(path.read_bytes))
    pcm = await best_take(pool, text) if checked else b"".join([pcm async for pcm in pool.speak(text)])
    folder.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(f".{os.getpid()}")
    await asyncio.to_thread(part.write_bytes, pcm)
    os.replace(part, path)
    return even(pcm)


async def _render(pool, script, business, speech, folder) -> dict[str, bytes]:
    """Every line that never changes. Holds only the business's own words, never a caller's or the LLM's.

    Lines with fields other than digits are made during the call."""
    texts = {"opening": script.opening, **{k: v for k, v in script.lines.items() if k.startswith("number_check") or "{" not in v}}
    if script.has_desk:
        texts |= {"about": business.about} if business.about else {}
        texts |= {f"answer:{a.id}": a.say for a in business.answers}
        texts |= {f"step:{g.id}:{i}": f"{s.say} {s.check}" for g in business.guides for i, s in enumerate(g.steps)}
    if script.captures_numbers:
        for name in [n for n in texts if n.startswith("number_check")]:
            before, after = texts.pop(name).split("{digits}")
            texts |= {f"{name}_before": before.strip(), f"{name}_after": after.strip(" ,")}
        # Digits are spoken as part of a counting sentence would be, so each is recorded alone with a comma's intonation.
        texts |= {f"digit_{i}": f"{w}," for i, w in enumerate(SAY)}
    turn = asyncio.Semaphore(max(1, getattr(speech, "tts_workers", 1)))

    async def one(text):
        for tries in (1, 2, 3):  # a busy machine can stall one long line at start; a call is not live yet, so try again
            async with turn:
                try:
                    return await _spoken(pool, business.said(text) if getattr(pool, "checks_itself", False) else text, speech, folder)
                except SpeechLost:
                    if tries == 3:
                        raise
                    logger.warning("a fixed line was slow to speak at start, trying again")

    different = list(dict.fromkeys(texts.values()))
    sound = dict(zip(different, await asyncio.gather(*map(one, different)), strict=True))
    return {name: sound[text] for name, text in texts.items()}


SOUND_VERSION = 2  # raise it when the voice engine is set up differently
MAX_VARIABLE = {"web": 0.10, "whatsapp": 0.10, "phone": 0.50}  # rupees a minute, SPEC 6


def create_app(settings: Settings, speech: SpeechConfig | None = None) -> FastAPI:
    businesses = load_businesses()
    scripts = {b.id: load_script(b, settings) for b in businesses.values()}
    stores = {b: Store(b, settings.data) for b in businesses}
    approved = {b.id: b.approved for b in businesses.values()}
    costs = Costs(ROOT / "cost/prices.toml", settings.llm_model)
    paid = settings.speech == "sarvam"
    if paid:
        speech = SpeechConfig(stt="sarvam", tts=f"sarvam {sarvam.TTS_MODEL}", voice=sarvam.VOICE)
    elif settings.speech == "fake":
        speech = speech or SpeechConfig()
    else:
        speech = SpeechConfig.from_capacity(ROOT / "bench/results/capacity.json")
    tokens = Tokens(settings.session_secret, settings.token_seconds, settings.tokens_per_minute)
    safe, why = (settings.safe_calls or 100, "") if settings.speech == "fake" else safe_calls(ROOT / "bench/results/capacity.json")
    admission = Admission(settings.safe_calls or safe)
    limits = [int(n) for n in settings.llm_limits.split(",")] if settings.llm == "groq" else []
    gate, metrics = LlmGate(*limits), Metrics(MAX_VARIABLE)
    calls: dict[str, tuple[Call, asyncio.Task]] = {}
    state = {"draining": False}

    async def watch(app):
        tidied = 0.0
        while True:
            if time.time() - tidied > 86400:
                tidied = time.time()
                for b, s in stores.items():
                    try:
                        await asyncio.to_thread(s.delete_expired, businesses[b].keep_days)
                    except Unavailable:
                        metrics.alerts.once("old data could not be deleted")
            up = app.state.pool.ready()
            for kind in up.values():
                if kind[0] < kind[1]:
                    admission.workers(*min(up.values(), key=lambda k: k[0] / k[1]))
                    break
            else:
                admission.workers(1, 1)
            free = shutil.disk_usage(ROOT).free / 1e9
            metrics.watch(admission, gate, (sum(k[0] for k in up.values()), sum(k[1] for k in up.values())), free, app.state.recorder.dropped)
            await asyncio.sleep(1)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        fake, cfg = None, settings
        if settings.llm == "fake":
            fake = await asyncio.to_thread(FakeLlm)
            cfg = replace(settings, llm_url=fake.url)
        pool = (await sarvam.SarvamPool.start(settings.speech_key, settings.speech_daily_rupees, ROOT / "cost/prices.toml",
                                               settings.data.parent / "sarvam-spend.json") if paid
                else await SpeechPool.start(speech))
        recorder = Recorder(settings.records, metrics.turn, settings.keep_days)
        for s in stores.values():
            await asyncio.to_thread(s.setup)
        audio = {b: await _render(pool, s, businesses[b], speech, settings.data.parent / "spoken") for b, s in scripts.items()}
        for name, value in {"pool": pool, "recorder": recorder, "audio": audio, "cfg": cfg, "fake": fake, "calls": calls,
                            "admission": admission, "gate": gate, "metrics": metrics}.items():
            setattr(app.state, name, value)
        if why:
            metrics.alerts.once("capacity unknown", f"{why}; only {admission.limit} call at a time is admitted")
        watching = asyncio.create_task(watch(app), name="metrics-watch")
        if fake:  # said at warning level, as that is all the log shows: a stand-in answers with echoes, and nobody should take it for Groq
            logger.warning("LLM: STAND-IN, replies are echoes of the caller. Set VOICE_LLM=groq in .env for the real one")
        else:
            logger.warning("LLM: %s (%s)", settings.llm, settings.llm_model)
        if settings.flow == "agent":  # calls go to Claude; busy calls still play the desk path's recorded lines
            logger.warning("FLOW: agent (Pipecat Flows), model %s", settings.agent_model)
        else:
            logger.warning("FLOW: desk")
        logger.warning("ready on http://%s:%d", settings.host, settings.port)
        try:
            yield
        finally:
            state["draining"] = True
            watching.cancel()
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
    # With a phone or WhatsApp channel, a proxy passes on requests from the internet, and they look local. So "local" proves nothing.
    channels = settings.phone or settings.whatsapp
    trusted = settings.loopback and not channels
    if settings.loopback:  # otherwise another site could point its own name at this machine and pass the origin check
        public = [urlsplit(os.environ["VOICE_PUBLIC_URL"]).hostname] if channels and os.environ.get("VOICE_PUBLIC_URL") else []
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", *public])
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
        return JSONResponse({"alive": True, "ready": ok, "full": admission.calls >= admission.limit, "active_calls": len(calls),
                             "records_dropped": app.state.recorder.dropped}, 200 if ok else 503)

    @app.get("/metrics")
    async def metrics_page(request: Request):
        given = request.headers.get("authorization", "").removeprefix("Bearer ")
        by_key = settings.operator_key and hmac.compare_digest(given.encode(), settings.operator_key.encode())
        here = trusted and request.client and request.client.host in ("127.0.0.1", "::1")
        if not by_key and not here:
            raise HTTPException(403, "metrics are only for the operator")
        waiting = app.state.recorder._queue.qsize()
        return HTMLResponse(metrics_html({
            "Now": {"active calls": admission.calls, "limit": admission.limit, "safe calls measured": admission.safe, "busy calls": admission.busy,
                    "refused since start": admission.refused, "LLM breaker": gate.state, "LLM breaker opened": gate.trips,
                    "turns answered without the LLM because of limits or failure": gate.turned_away,
                    "speech workers": {k: f"{up} of {of}" for k, (up, of) in app.state.pool.ready().items()}, "records waiting": waiting,
                    **({"rupees spent on Sarvam today, estimate": f"{app.state.pool.spent:.2f} of {settings.speech_daily_rupees:.0f}"}
                       if paid else {}),
                    "records dropped": app.state.recorder.dropped, "disk free": f"{shutil.disk_usage(ROOT).free / 1e9:.1f} GB",
                    "figures are": "SIMULATED: stand-in LLM" if settings.llm == "fake" else "from the real LLM"},
            "Alerts now": metrics.alerts.active, "Time to the reply, last 15 minutes": metrics.latency(),
            "LLM cost at paid prices, last 15 minutes": metrics.llm_cost(),
            "Recent alerts": [{**r, "at": time.strftime("%d %b %H:%M:%S", time.localtime(r["at"]))} for r in reversed(metrics.alerts.recent)]}))

    @app.get("/api/businesses")
    async def list_businesses():
        return [{"id": b.id, "name": b.name} for b in businesses.values()]

    @app.post("/api/session")
    async def session(body: NewSession, request: Request):
        # A real business's own server will ask for tokens with its own credentials. This open route is for development only.
        if not trusted and not settings.open_sessions:
            raise HTTPException(403, "sessions are only handed out on a local server")
        if request.headers.get("origin", f"http://{request.headers.get('host')}") != f"http://{request.headers.get('host')}":
            raise HTTPException(403, "wrong origin")
        if body.business not in businesses:
            raise HTTPException(404, "unknown business")
        return {"token": tokens.issue(body.business)}

    def out_of_budget() -> bool:
        if getattr(app.state.pool, "may_start", True):  # only a paid service has a limit
            return False
        metrics.alerts.once("speech budget", "the daily limit is reached, the credit is gone, or the count cannot be kept")
        return True

    @app.post("/api/offer")
    async def offer(body: Offer):
        business_id, call_id = tokens.check(body.token)
        if state["draining"]:
            raise HTTPException(503, "not ready for calls")
        tokens.use(call_id)
        if out_of_budget():
            raise HTTPException(503, "all our lines are busy, please try again later")
        place = admission.take(business_id)
        if place and place.busy and not scripts[business_id].takes_keys:
            place.release()
            place = None
        if not place:
            metrics.alerts.once("call refused", f"{admission.calls} calls, {admission.busy} busy calls")
            raise HTTPException(503, "all our lines are busy, please try again in a few minutes")
        try:
            return await connect(body, business_id, call_id, place)
        except BaseException:
            if call_id not in calls:
                place.release()
            raise

    async def connect(body, business_id, call_id, place):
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
        call = launch(business_id, call_id, "web", transport, place, show=show, after=connection.disconnect)
        call.connection = connection
        return {"sdp": answer["sdp"], "type": answer["type"]}

    def launch(business_id, call_id, channel, transport, place, show=None, keys=False, after=None) -> Call:
        """Start a call that has a place, on any channel. after() runs once it is over. The place is given back however it ends."""
        b, script = businesses[business_id], scripts[business_id]
        if settings.flow == "agent" and not place.busy:  # a busy call only plays lines and takes keys, so it keeps the desk path's Call
            call = AgentCall(call_id, channel, b, script, app.state.audio[business_id], app.state.cfg, app.state.pool, app.state.recorder,
                             FlowGate(call_id, stores[b.id]))
            return start(call, call_id, transport, place, after)
        desk = script.has_desk and Desk(call_id, stores[b.id], approved[b.id], b.facts, script.lines, script.topics, script.statuses,
                                        b.hours, b.closed, b.about, b.asks_area, b.checks_orders, rules=script.system)
        call = Call(call_id, channel, b, script, app.state.audio[business_id], app.state.cfg, app.state.pool,
                    app.state.recorder, costs, show=show, desk=desk or None, gate=gate, busy=place.busy, keys=keys)
        return start(call, call_id, transport, place, after)

    def start(call, call_id, transport, place, after):
        async def run():
            try:
                await call.run(transport)
            except Exception:
                logger.exception("call %s failed", call_id)
            finally:
                calls.pop(call_id, None)
                place.release()
                if after:
                    await after()  # a call hung up before it began never reaches Pipecat's own clean-up

        calls[call_id] = call, asyncio.create_task(run(), name=f"call-{call_id}")
        return call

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

    server = Host(launch, admission, businesses, calls, lambda: state["draining"] or out_of_budget(), metrics, app.state)
    if settings.phone:
        phone.add(app, server, phone.Account.from_env(businesses))
    if settings.whatsapp:
        whatsapp.add(app, server, whatsapp.Account.from_env(businesses))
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

