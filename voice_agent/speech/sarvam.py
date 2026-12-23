"""Sarvam AI's speech services, with the same interface as SpeechPool: https://docs.sarvam.ai (read 2026-12-23, decision 67).

Paid, and off by default. The caller's audio leaves this machine. Only speech is sent, from just before voice detection fires, so silence costs
nothing. A daily rupee limit stops new calls, never an active one.
"""

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path

import aiohttp
import numpy as np

from cost.model import inr, load_prices
from voice_agent.speech.pool import FINISH_S, FIRST_AUDIO_S, OUT_RATE, SpeechLost

logger = logging.getLogger(__name__)
STT_URL = ("wss://api.sarvam.ai/speech-to-text-realtime/ws?language_code=en-IN&model=saaras:v4&stream_type=fast&mode=verbatim"
           "&endpointing=manual&encoding=linear16&sample_rate=16000")
TTS_URL = "https://api.sarvam.ai/text-to-speech/stream"
VOICE, TTS_MODEL = "simran_en_customer", "bulbul:v4-flash"
CHUNK = 1600 * 2  # 100 ms, as the guide advises
BEFORE_S = 0.6  # sound kept from before voice detection fires, which takes 0.2 s
QUIET_CLOSE_S = 20  # they close a socket after 60 s without audio, so a quiet one is closed first and opened again when needed
LOUD = 400  # a short digit may not trigger voice detection, but is louder than this
BACKOFF_S = (0.2, 0.5, 1, 2, 5)


class SarvamStream:
    """One call's ear. Each stretch of speech is one utterance of theirs; a turn is all of them, joined."""

    def __init__(self, pool, call_id):
        self._pool, self.call_id = pool, call_id
        self._before, self._buffer, self._turn = bytearray(), bytearray(), 0
        self._open, self._said, self._lost = False, [], None  # _open: an utterance is running
        self._ws, self._reader, self._opening = None, None, None
        self._waiting: deque = deque()  # (turn, future) for each flush, oldest first
        self.pending = self.dropped = 0
        self.seconds = 0.0  # audio sent, which is what they bill
        self._out: asyncio.Queue = asyncio.Queue()
        self._used = time.monotonic()
        self._sender = asyncio.create_task(self._send_all(), name=f"sarvam-{call_id}")
        pool.streams.add(self)

    # --- the interface of SttStream
    def speech_started(self):
        if not self._open:
            self._open = True
            self._out.put_nowait({"event": "speech_start"})
            self._buffer[:0] = self._before
            self._before.clear()

    def feed(self, pcm16k: bytes) -> None:
        if not self._open:
            self._before += pcm16k
            del self._before[: max(0, len(self._before) - int(BEFORE_S * 32000))]
            return
        self._buffer += pcm16k
        self._send_buffer()

    def _send_buffer(self, rest=False):
        """In pieces of 100 ms. They end the session if one piece is longer than 500 ms."""
        while len(self._buffer) >= (1 if rest else CHUNK):
            self._out.put_nowait(bytes(self._buffer[:CHUNK]))
            del self._buffer[:CHUNK]

    async def so_far(self) -> str:
        if self._lost:
            raise SpeechLost(self._lost)
        if not self._open and self._before and np.abs(np.frombuffer(bytes(self._before[: len(self._before) // 2 * 2]), "int16")).max() > LOUD:
            self.speech_started()  # something short that voice detection missed
        if self._open:
            self._send_buffer(rest=True)
            self._open = False
            turn, result = self._turn, asyncio.get_running_loop().create_future()
            result.add_done_callback(lambda f: f.cancelled() or f.exception())  # it may fail after nobody waits any more
            self._waiting.append((turn, result))
            self._out.put_nowait({"event": "flush"})
            try:
                text = await asyncio.wait_for(asyncio.shield(result), FINISH_S)
            except TimeoutError:
                if turn == self._turn:
                    self._lost = "Sarvam was too slow"
                raise SpeechLost(f"no text within {FINISH_S} s") from None
            if turn == self._turn and text:
                self._said.append(text)
        return " ".join(self._said)

    def next_turn(self) -> None:
        if self._open:  # what is running belongs to the turn that is over
            self._open = False
            self._waiting.append((self._turn, None))
            self._out.put_nowait({"event": "flush"})
        self._turn, self._said, self._lost = self._turn + 1, [], None
        self._buffer.clear()
        self._before.clear()

    async def close(self) -> None:
        self._pool.streams.discard(self)
        self._sender.cancel()
        await asyncio.gather(self._sender, return_exceptions=True)
        await self._hang_up("the call ended")

    # --- their socket
    async def _connect(self):
        for n in range(3):
            try:
                self._ws = await self._pool.http.ws_connect(STT_URL, headers=self._pool.headers, timeout=aiohttp.ClientWSTimeout(ws_close=1))
                self._reader = asyncio.create_task(self._read(self._ws))
                self._pool.worked("stt")
                return
            except (aiohttp.ClientError, TimeoutError) as e:
                self._pool.failed("stt", getattr(e, "status", None) or type(e).__name__)
                await asyncio.sleep(BACKOFF_S[n])
        raise SpeechLost("Sarvam cannot be reached")

    async def _send_all(self):
        while True:
            try:
                m = await asyncio.wait_for(self._out.get(), QUIET_CLOSE_S)
            except TimeoutError:
                if self._ws and not self._waiting:
                    await self._hang_up("quiet")
                continue
            try:
                if not self._ws or self._ws.closed:
                    await self._connect()
                if isinstance(m, bytes):
                    if m:
                        await self._ws.send_bytes(m)
                        self.seconds += len(m) / 32000
                        self._pool.heard(len(m) / 32000)
                else:
                    await self._ws.send_json(m)
            except (SpeechLost, aiohttp.ClientError, ConnectionError) as e:
                self.dropped += len(m) if isinstance(m, bytes) else 0
                self._break(f"Sarvam connection lost ({type(e).__name__})")

    async def _read(self, ws):
        async for m in ws:
            if m.type is not aiohttp.WSMsgType.TEXT:
                continue
            d = json.loads(m.data)
            if d.get("event") == "transcript.final":
                self._pool.worked("stt")
                if self._waiting:
                    _, result = self._waiting.popleft()
                    if result and not result.done():
                        result.set_result(d.get("text", "").strip())
            elif d.get("event") == "error":
                logger.error("call %s: Sarvam reports %s", self.call_id, d.get("code"))  # this call's trouble, not everyone's
                if d.get("status_code") in (401, 402, 403, 429) or d.get("code") == "invalid_subscription_key":
                    self._pool.failed("stt", d.get("status_code") or 401)
                if d.get("is_fatal"):
                    break
        if ws is self._ws:
            if ws.close_code in (1003, 1011):  # over the limit or a bad key, and trouble on their side
                self._pool.failed("stt", ws.close_code)
            self._break("Sarvam closed the connection")

    def _break(self, why):
        while self._waiting:
            turn, result = self._waiting.popleft()
            if result and not result.done():
                result.set_exception(SpeechLost(why))
            if turn == self._turn:  # words of this turn are gone. What had been read before is safe
                self._lost = self._lost or why
        if self._open:
            self._lost = self._lost or why

    async def _hang_up(self, why):
        ws, self._ws = self._ws, None
        if ws:
            await ws.close()
        if self._reader:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)
        self._break(why)


class SarvamPool:
    """Create with `await SarvamPool.start(key, daily_rupees)`; always `await close()`."""

    @classmethod
    async def start(cls, key: str, daily_rupees: float, prices: Path, ledger: Path):
        """ledger: a file that remembers what was spent today, so that a restart does not start the count again."""
        self = cls()
        self._ledger = ledger
        self.headers, self.streams = {"api-subscription-key": key}, set()
        self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30, connect=2))
        p = load_prices(prices)
        self._minute, self._thousand = inr(p, "speech", "sarvam_stt"), inr(p, "speech", "sarvam_bulbul_v4_flash")
        self.daily, self._day, self.spent, self.total = daily_rupees, "", 0.0, 0.0
        try:
            d = json.loads(ledger.read_text())
            self._day, self.spent = str(d["day"]), float(d["rupees"])
        except FileNotFoundError:
            pass
        self._bad = {"stt": 0, "tts": 0}  # failures in a row
        self.no_credit, self._unpaid = False, 0.0
        ledger.parent.mkdir(parents=True, exist_ok=True)
        return self

    # --- money
    def _pay(self, rupees):
        if (day := time.strftime("%Y-%m-%d")) != self._day:
            self._day, self.spent = day, 0.0
        self.spent += rupees
        self.total += rupees
        part = self._ledger.with_suffix(".part")  # a few bytes, so it is written at once: a crash must not lose the count
        part.write_text(json.dumps({"day": self._day, "rupees": round(self.spent, 4)}))
        part.replace(self._ledger)

    def heard(self, seconds):
        self._unpaid += seconds
        if self._unpaid >= 1:  # not a file write for every 100 ms
            self._settle()

    def _settle(self):
        seconds, self._unpaid = self._unpaid, 0.0
        if seconds:
            self._pay(seconds / 60 * self._minute)

    @property
    def may_start(self) -> bool:
        """False once the day's limit is reached or the credit is gone. Calls that are running go on."""
        return not self.no_credit and (time.strftime("%Y-%m-%d") != self._day or self.spent < self.daily)

    # --- health
    def worked(self, kind):
        self._bad[kind] = 0

    def failed(self, kind, why):
        self._bad[kind] += 1
        self.no_credit |= why == 402
        logger.error("Sarvam %s failed: %s", kind, why)

    def ready(self) -> dict[str, tuple[int, int]]:
        return {k: (int(n < 3), 1) for k, n in self._bad.items()}

    def healthy(self) -> bool:
        return all(up for up, _ in self.ready().values())

    def listen(self, call_id: str) -> SarvamStream:
        return SarvamStream(self, call_id)

    async def speak(self, text: str, timing: dict | None = None) -> AsyncIterator[bytes]:
        """24 kHz mono 16-bit PCM. Closing the iterator stops the request."""
        if timing is not None:
            timing["wait_s"] = 0.0
        body = {"text": text, "language_code": "en-IN", "speaker": VOICE, "model": TTS_MODEL, "speech_sample_rate": OUT_RATE,
                "output_audio_codec": "linear16"}
        odd = b""
        try:
            async with self.http.post(TTS_URL, headers=self.headers, json=body) as r:
                if r.status != 200:
                    self.failed("tts", r.status)
                    raise SpeechLost(f"Sarvam answered {r.status}")
                self._pay(len(text) / 1000 * self._thousand)
                pieces = r.content.iter_any().__aiter__()
                while True:
                    try:
                        data = odd + await asyncio.wait_for(anext(pieces), FIRST_AUDIO_S)
                    except StopAsyncIteration:
                        self.worked("tts")
                        return
                    odd = data[len(data) // 2 * 2 :]
                    if data := data[: len(data) // 2 * 2]:
                        yield data
        except (aiohttp.ClientError, TimeoutError) as e:
            self.failed("tts", type(e).__name__)
            raise SpeechLost(f"Sarvam voice: {type(e).__name__}") from None

    async def close(self):
        await asyncio.gather(*(s.close() for s in list(self.streams)), return_exceptions=True)
        self._settle()
        await self.http.close()
