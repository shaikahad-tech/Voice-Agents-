"""Sarvam AI's speech services, with the same interface as SpeechPool: https://docs.sarvam.ai (read 2026-12-23, decision 67).

Paid, and off by default. The caller's audio leaves this machine. Only speech is sent, from just before voice detection fires, so silence costs
nothing. A daily rupee limit stops new calls, never an active one.
"""

import asyncio
import fcntl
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
BACKOFF_S = (0.2, 0.5, 1)
TRY_AGAIN_S = 10  # after an outage, one call may find out whether they are back


class SarvamStream:
    """One call's ear. Each stretch of speech is one utterance of theirs; a turn is all of them, joined."""

    def __init__(self, pool, call_id):
        self._pool, self.call_id = pool, call_id
        self._before, self._buffer, self._turn = bytearray(), bytearray(), 0
        self._open, self._said, self._lost = False, [], None  # _open: an utterance is running
        self._ws, self._reader, self._opening = None, None, None
        self._waiting: deque = deque()  # (turn, future) for each flush that was sent, oldest first
        self._asked = None  # the newest future of this turn
        self.pending = self.dropped = 0
        self.seconds = 0.0  # audio sent, which is what they bill
        self._out: asyncio.Queue = asyncio.Queue()
        self._out.put_nowait(("open", 0, None))  # now, while the opening plays: a first "hello" is shorter than connecting can take
        self._sender = asyncio.create_task(self._send_all(), name=f"sarvam-{call_id}")
        pool.streams.add(self)

    # --- the interface of SttStream
    def speech_started(self):
        if not self._open:
            self._open = True
            self._out.put_nowait(("start", self._turn, None))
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
            self._asked = asyncio.get_running_loop().create_future()
            self._asked.add_done_callback(lambda f: f.cancelled() or f.exception())  # it may fail after nobody waits any more
            self._out.put_nowait(("flush", self._turn, self._asked))
        turn, said = self._turn, self._said
        if self._asked:
            try:
                await asyncio.wait_for(asyncio.shield(self._asked), FINISH_S)
            except TimeoutError:
                if turn == self._turn:
                    self._lost = "Sarvam was too slow"
                logger.warning("call %s: Sarvam gave no text within %s s", self.call_id, FINISH_S)
                raise SpeechLost(f"no text within {FINISH_S} s") from None
        return " ".join(said)

    def next_turn(self) -> None:
        if self._open:  # what is running belongs to the turn that is over
            self._open = False
            self._out.put_nowait(("flush", self._turn, None))
        self._turn, self._said, self._lost, self._asked = self._turn + 1, [], None, None
        self._buffer.clear()
        self._before.clear()

    async def close(self) -> None:
        self._pool.streams.discard(self)
        self._sender.cancel()
        await asyncio.gather(self._sender, return_exceptions=True)
        await self._hang_up("the call ended")

    # --- their socket
    async def _connect(self):
        self._fail_waiting("Sarvam closed the connection")  # an answer the old one owed never comes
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
        ear = None  # the connection that heard the start of this utterance. Another one must not hear its middle
        while True:
            try:
                m = await asyncio.wait_for(self._out.get(), QUIET_CLOSE_S)
            except TimeoutError:
                if self._waiting:
                    continue
                await self._hang_up("quiet")
                m = ("open", self._turn, None)  # and again at once, so that the next words find it ready
            what, turn, result = (m, self._turn, None) if isinstance(m, bytes) else m
            try:
                if what == "open":
                    if not self._ws or self._ws.closed:
                        await self._connect()
                elif what == "start":
                    ear = None
                    if turn != self._turn:
                        continue  # held up by an outage, and that turn is over: nobody needs it, and it would cost money
                    if not self._ws or self._ws.closed:
                        await self._connect()
                    ear = self._ws
                    await ear.send_json({"event": "speech_start"})
                elif not ear or ear is not self._ws or ear.closed:
                    if what == "flush":
                        self._fail(turn, result, "Sarvam connection lost")
                    else:
                        self.dropped += len(m)
                elif what == "flush":
                    self._waiting.append((turn, result))
                    await ear.send_json({"event": "flush"})
                else:
                    await ear.send_bytes(m)
                    self.seconds += len(m) / 32000
                    self._pool.heard(len(m) / 32000)
            except (SpeechLost, aiohttp.ClientError, ConnectionError) as e:
                ear, ws, self._ws = None, self._ws, None
                self._break(f"Sarvam connection lost ({type(e).__name__})")
                if ws:
                    await ws.close()  # a late answer from it must not reach a later turn

    async def _read(self, ws):
        async for m in ws:
            if m.type is not aiohttp.WSMsgType.TEXT:
                continue
            try:
                d = json.loads(m.data)
                final = d.get("event") == "transcript.final"
                text = d["text"].strip() if final else ""
            except (ValueError, KeyError, AttributeError):
                logger.error("call %s: Sarvam sent something unreadable", self.call_id)
                break
            if ws is not self._ws:
                return  # a connection that was given up
            if final:
                self._pool.worked("stt")
                if self._waiting:
                    turn, result = self._waiting.popleft()
                    if turn == self._turn and text:
                        self._said.append(text)
                    if result and not result.done():
                        result.set_result(None)
            elif d.get("event") == "error":
                logger.error("call %s: Sarvam reports %s", self.call_id, d.get("code"))  # this call's trouble, not everyone's
                if d.get("status_code") in (401, 402, 403, 429) or d.get("code") == "invalid_subscription_key":
                    self._pool.failed("stt", d.get("status_code") or 401)
                if d.get("is_fatal") or self._waiting:  # it may stand in for a text. Losing a turn is safer than shifting all later ones by one
                    break
        if ws is self._ws:
            if ws.close_code in (1003, 1011):  # over the limit or a bad key, and trouble on their side
                self._pool.failed("stt", ws.close_code)
            self._ws = None
            self._break("Sarvam closed the connection")
        await ws.close()

    def _fail(self, turn, result, why):
        if result and not result.done():
            result.set_exception(SpeechLost(why))
        if turn == self._turn:  # words of this turn are gone. What had been read before is safe
            self._lost = self._lost or why

    def _fail_waiting(self, why):
        while self._waiting:
            self._fail(*self._waiting.popleft(), why)

    def _break(self, why):
        self._fail_waiting(why)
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
        self.daily, self._day, self.spent, self.total, self._saved = daily_rupees, "", 0.0, 0.0, True
        self._bad, self._bad_at = {"stt": 0, "tts": 0}, {"stt": 0.0, "tts": 0.0}  # failures in a row, and when the last one was
        self.no_credit, self._unpaid, self._unsaved = False, 0.0, 0.0
        ledger.parent.mkdir(parents=True, exist_ok=True)
        self._pay(0)
        return self

    # --- money
    def _pay(self, rupees):
        """Added to what the file holds, because another server may be spending from it too. Written at once: a crash must not lose the count."""
        if (day := time.strftime("%Y-%m-%d")) != self._day:
            self._day, self.spent = day, 0.0
        self.spent += rupees
        self.total += rupees
        self._unsaved += rupees
        try:
            with open(self._ledger.with_suffix(".lock"), "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    d = json.loads(self._ledger.read_text())
                    before = float(d["rupees"]) if d["day"] == day else 0.0
                except FileNotFoundError:
                    before = 0.0
                part = self._ledger.with_suffix(".part")
                part.write_text(json.dumps({"day": day, "rupees": round(before + self._unsaved, 4)}))
                part.replace(self._ledger)
                self.spent, self._unsaved, self._saved = before + self._unsaved, 0.0, True
        except (OSError, ValueError, KeyError, TypeError) as e:  # calls go on, but no new one starts until the count can be kept
            logger.error("the record of what Sarvam cost cannot be kept in %s (%s)", self._ledger, type(e).__name__)
            self._saved = False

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
        """False once the day's limit is reached, the credit is gone or the count cannot be kept. Calls that are running go on."""
        self._pay(0)
        return not self.no_credit and self._saved and self.spent < self.daily

    # --- health
    def worked(self, kind):
        self._bad[kind] = 0

    def failed(self, kind, why):
        self._bad[kind] += 1
        self._bad_at[kind] = time.monotonic()
        self.no_credit |= why == 402
        logger.error("Sarvam %s failed: %s", kind, why)

    def ready(self) -> dict[str, tuple[int, int]]:
        return {k: (int(n < 3 or time.monotonic() - self._bad_at[k] > TRY_AGAIN_S), 1) for k, n in self._bad.items()}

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
                    if r.status in (401, 402, 403, 429) or r.status >= 500:  # anything else is about this one text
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
