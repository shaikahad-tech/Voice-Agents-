"""Speech models in worker processes, shared by every call.

Each worker has its own pipe: a killed worker breaks only its own channel, and both sides see the other die at once.
The parent never waits on a pipe in the event loop: a writer and a reader thread per worker do that.
"""

import asyncio
import json
import logging
import multiprocessing as mp
import os
import queue
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

OUT_RATE = 24000
CHUNK = 1280 * 2  # bytes sent to the STT worker at a time: 80 ms at 16 kHz

# Limits. The caller must hear something within 2 s of going quiet (SPEC 8). Voice detection uses 0.2 s of that.
MAX_PENDING_S = 2.0  # audio one call may have waiting at the STT worker before it is dropped
FINISH_S = 1.2  # final text: more than twice the 0.5 s p95 limit, and leaves time to say "please repeat"
FIRST_AUDIO_S = 1.2  # same reasoning for a reply's next audio
WORKER_WAIT_S = 1.0  # a reply waiting for a free TTS worker
STUCK_S = 3.0  # a worker with work and no output for this long is killed
START_S = 120.0  # loading and warming a model
RESTART_S = (0.2, 0.5, 1, 2, 5, 15, 30)  # delay before each restart in a row
STABLE_S = 60.0  # a worker that lived this long starts again from the shortest delay

ctx = mp.get_context("spawn")


class SpeechLost(Exception):
    """The turn or reply is damaged: audio was dropped, or its worker died, stalled or was not free in time."""


class WorkerDied(SpeechLost):
    pass


class State(Enum):
    STARTING = "starting"
    WARM = "warm"
    BUSY = "busy"
    DEAD = "dead"


@dataclass
class SpeechConfig:
    stt: str = "fake"
    stt_workers: int = 1
    stt_threads: int = 1
    tts: str = "fake"
    tts_workers: int = 1
    tts_threads: int = 1
    voice: str = ""
    stt_options: dict = field(default_factory=dict)
    tts_options: dict = field(default_factory=dict)

    @classmethod
    def from_capacity(cls, path: Path):
        """The models and layout that were measured in P0.2."""
        c = json.loads(path.read_text())
        if not c.get("stt") or not c.get("tts"):
            raise ValueError(f"{path} names no chosen models; run make bench-speech, or set the engines in config")
        (sw, st), (tw, tt) = c["stt_processes_threads"], c["tts_processes_threads"]
        return cls(c["stt"], sw, st, c["tts"], tw, tt, (c["voice"] or "").split(" ")[0])


# --- inside the worker process


def _stt_main(pipe, cfg):
    from voice_agent.speech.engines import STT_RATE, make_stt

    e = make_stt(cfg.stt, cfg.stt_threads, cfg.stt_options)
    warm = e.open()
    e.feed(warm, np.zeros(STT_RATE, "float32"))
    e.so_far(warm)
    pipe.send(("ready",))
    streams = {}
    while True:
        batch = [pipe.recv()]  # EOFError when the parent dies ends the process
        while len(batch) < 256 and pipe.poll():
            batch.append(pipe.recv())
        fed, touched, paused = {}, {}, []
        for kind, sid, turn, *data in batch:
            if kind == "close":
                streams.pop(sid, None)
                continue
            s = streams.get(sid)
            if s is None or s[0] != turn:
                s = streams[sid] = (turn, e.open())
            if data:
                pcm = np.frombuffer(data[0], np.int16)
                pcm = pcm if cfg.stt == "fake" else pcm.astype("float32") / 32768
                fed[sid] = fed.get(sid, 0) + len(data[0])
                if e.batched:
                    e.accept(s[1], pcm)
                    touched[id(s[1])] = s[1]
                else:
                    e.feed(s[1], pcm)
            if kind == "pause":
                if e.batched:
                    e.flush_silence(s[1])
                    touched[id(s[1])] = s[1]
                    paused.append((sid, turn, s[1]))
                else:
                    pipe.send(("text", sid, turn, e.so_far(s[1])))
        if e.batched:
            e.run(list(touched.values()))
            for sid, turn, s in paused:
                pipe.send(("text", sid, turn, e.text(s)))
        pipe.send(("fed", fed))


def _tts_main(pipe, cfg):
    from voice_agent.speech.engines import Cancelled, clauses, make_tts, trim_lead

    e = make_tts(cfg.tts, cfg.tts_threads, cfg.voice, cfg.tts_options)
    e.synth("Hello there.", lambda c: None)
    pipe.send(("ready",))
    while True:
        kind, rid, *data = pipe.recv()
        if kind != "say":
            continue  # a cancel that arrived after its reply had finished
        resample = None
        if e.rate != OUT_RATE:
            import soxr

            resample = soxr.ResampleStream(e.rate, OUT_RATE, 1, dtype="float32")

        def send(c, rid=rid):
            pipe.send(("pcm", rid, (np.clip(c, -1, 1) * 32767).astype(np.int16).tobytes()))

        def emit(c, resample=resample):
            while pipe.poll():
                if pipe.recv()[0] == "cancel":
                    raise Cancelled
            send(resample.resample_chunk(c) if resample else c)

        try:
            for part in clauses(data[0]) if e.splits else [data[0]]:
                e.synth(part, trim_lead(emit, e.rate))
            if resample:
                send(resample.resample_chunk(np.zeros(0, "float32"), last=True))
        except Cancelled:
            pass
        pipe.send(("done", rid))


def _run(main, pipe, parent_end, cfg):
    os.environ["HF_HUB_OFFLINE"] = "1"  # models are fetched beforehand (voice_agent.models); nothing is looked up online while serving
    parent_end.close()  # or this process would keep its own pipe open and never see the parent die
    try:
        main(pipe, cfg)
    except (EOFError, BrokenPipeError, KeyboardInterrupt):
        pass


# --- in the call server


class _Worker:
    """One process and its lifecycle. Always in exactly one State."""

    def __init__(self, name, main, cfg, on_message, on_dead):
        self.name, self._main, self._cfg = name, main, cfg
        self._on_message, self._on_dead = on_message, on_dead
        self.state, self.pid = State.DEAD, None
        self.outstanding = 0  # requests or audio pieces the worker has not answered
        self.heard_at = 0.0
        self._fails, self._closing = 0, False
        self._loop = asyncio.get_running_loop()
        self._keeper = asyncio.create_task(self._keep_running(), name=f"speech-{name}")

    async def _keep_running(self):
        while not self._closing:
            born = time.monotonic()
            dead = self._start()
            await dead
            self.state, self.outstanding = State.DEAD, 0
            self._on_dead(self)
            await asyncio.to_thread(self._proc.join)
            self._fails = 1 if time.monotonic() - born > STABLE_S else self._fails + 1
            if not self._closing:
                delay = RESTART_S[min(self._fails, len(RESTART_S)) - 1]
                logger.error(f"speech worker {self.name} died (exit {self._proc.exitcode}); restarting in {delay} s")
                await asyncio.sleep(delay)

    def _start(self):
        self.state, self.heard_at = State.STARTING, time.monotonic()
        self._pipe, child = ctx.Pipe()
        self._proc = ctx.Process(target=_run, args=(self._main, child, self._pipe, self._cfg), daemon=True)
        self._proc.start()
        child.close()
        self.pid, self._out = self._proc.pid, queue.SimpleQueue()
        dead = self._loop.create_future()
        threading.Thread(target=self._write, args=(self._pipe, self._out), daemon=True).start()
        threading.Thread(target=self._read, args=(self._pipe, self._out, dead), daemon=True).start()
        return dead

    @staticmethod
    def _write(pipe, out):
        try:
            while (msg := out.get()) is not None:
                pipe.send(msg)
        except OSError:
            pass  # the reader reports the death

    def _read(self, pipe, out, dead):
        try:
            while True:
                self._call(self._heard, pipe.recv())
        except (EOFError, OSError):
            out.put(None)
            self._call(lambda: dead.done() or dead.set_result(None))

    def _call(self, fn, *args):
        try:
            self._loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:
            pass  # the event loop has closed

    def _heard(self, msg):
        self.heard_at = time.monotonic()
        if msg[0] == "ready":
            self.state = State.WARM
        self._on_message(self, msg)
        if self.state is not State.STARTING:
            self.state = State.BUSY if self.outstanding else State.WARM

    def send(self, msg):
        if self.state in (State.STARTING, State.DEAD):
            raise SpeechLost(f"speech worker {self.name} is {self.state.value}")
        if not self.outstanding:
            self.heard_at = time.monotonic()
        self.outstanding += 1
        self.state = State.BUSY
        self._out.put(msg)

    def tell(self, msg):
        """A message that expects no answer."""
        if self.state in (State.WARM, State.BUSY):
            self._out.put(msg)

    def check(self):
        quiet = time.monotonic() - self.heard_at
        if (self.state is State.BUSY and quiet > STUCK_S) or (self.state is State.STARTING and quiet > START_S):
            logger.error(f"speech worker {self.name} is stuck ({self.state.value}, silent for {quiet:.1f} s); killing it")
            self._proc.kill()

    async def close(self):
        self._closing = True
        self._keeper.cancel()
        await asyncio.gather(self._keeper, return_exceptions=True)
        self._out.put(None)
        self._proc.kill()
        await asyncio.to_thread(self._proc.join)
        self._pipe.close()


class TurnText:
    """What the caller has said in this turn, pause by pause."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.text: str | None = ""  # None once any of the turn's audio was lost
        self._changed, self._owed, self.heard_from = False, 0, False  # heard_from: something was read, even if it held no words

    @property
    def gap(self) -> bool:
        """Some speech never became words, or earlier words changed: a number in this turn cannot be trusted."""
        return self._changed or self._owed > 0

    def add(self, so_far: str | None, final=False):
        """so_far is the whole turn up to this pause, or None if audio was lost. final: a last read, with no new speech before it."""
        self.heard_from |= not final
        if so_far is None or self.text is None:
            self.text = None
            return
        self._changed |= not so_far.startswith(self.text)
        added = len(so_far.split()) - len(self.text.split())
        self._owed = max(0, self._owed + (not final) - added)  # each stretch of speech owes a word, which may come one pause late
        self.text = so_far


class SttStream:
    """One call's ear. One engine stream runs through a whole turn, however often the caller pauses (decision 31).

    Turns are numbered, so a late result can never be taken for the current turn.
    """

    def __init__(self, pool, call_id, worker):
        self._pool, self.call_id, self._worker = pool, call_id, worker
        self._sid = pool._next()
        self._turn, self._sent, self._buffer = 0, False, bytearray()
        self._lost: str | None = None  # why this turn's audio is incomplete
        self._waiting: list[tuple[int, asyncio.Future]] = []  # pauses being read, oldest first
        self.pending = 0  # bytes at the worker
        self.dropped = 0  # bytes dropped over the whole call
        pool._streams[self._sid] = self

    def speech_started(self) -> None:
        """Voice detection fired. The local engine hears everything anyway."""

    def feed(self, pcm16k: bytes) -> None:
        self._buffer += pcm16k
        while len(self._buffer) >= CHUNK:
            self._send("audio", bytes(self._buffer[:CHUNK]))
            del self._buffer[:CHUNK]

    def _send(self, kind, pcm):
        if self._lost is None and self.pending + len(pcm) > MAX_PENDING_S * 32000:
            self._lose("the speech-to-text worker fell behind")
        if self._lost is None:
            try:
                self._worker.send((kind, self._sid, self._turn, pcm))
                self.pending += len(pcm)
                self._sent = True
                return
            except SpeechLost as e:
                self._lose(str(e))
        self.dropped += len(pcm)

    def _lose(self, why):
        self._lost = why
        logger.warning(f"call {self.call_id}: caller audio lost, {why}; {self.dropped} bytes dropped earlier in the call")

    async def so_far(self) -> str:
        """Everything heard in this turn up to now. Raises SpeechLost if any of the turn's audio was lost.

        Call it when the caller pauses. The turn goes on: audio fed meanwhile is part of it.
        """
        self._send("pause", bytes(self._buffer))
        self._buffer.clear()
        if self._lost is not None:
            raise SpeechLost(self._lost)
        entry = self._turn, asyncio.get_running_loop().create_future()
        self._waiting.append(entry)
        try:
            return await asyncio.wait_for(entry[1], FINISH_S)
        except TimeoutError:
            if entry[0] == self._turn:
                self._lost = "the speech-to-text worker was too slow"
            raise SpeechLost(f"no text within {FINISH_S} s") from None
        finally:
            if entry in self._waiting:
                self._waiting.remove(entry)

    def next_turn(self) -> None:
        """What was heard so far belongs to a finished turn. The worker opens a fresh engine stream for what comes next."""
        self._buffer.clear()
        self._turn, self._sent, self._lost = self._turn + 1, False, None
        if self._worker.state in (State.DEAD, State.STARTING):  # the next turn goes to a healthy worker, if there is one
            self._worker, self.pending = self._pool._pick(), 0

    def _text(self, turn, text):
        for entry in self._waiting:
            if entry[0] == turn and not entry[1].done():
                entry[1].set_result(text)
                return

    def _fail(self, why):
        for _, result in self._waiting:
            if not result.done():
                result.set_exception(SpeechLost(why))

    def _worker_died(self):
        why = f"speech worker {self._worker.name} died"
        self.pending = 0
        self._fail(why)
        if self._sent and self._lost is None:
            self._lose(why)

    async def close(self) -> None:
        if self._pool._streams.pop(self._sid, None):
            self._worker.tell(("close", self._sid, 0))
            self._fail("the call ended")


class _Reply:
    def __init__(self, worker):
        self.worker, self.audio = worker, asyncio.Queue()


class SpeechPool:
    """Create with `await SpeechPool.start(cfg)`; always `await close()`."""

    checks_itself = False  # its own ear checks its own voice, which only a free engine can afford

    def __init__(self):
        self._id = 0
        self._streams: dict[int, SttStream] = {}
        self._replies: dict[int, _Reply] = {}
        self._waiting: list[asyncio.Future] = []

    @classmethod
    async def start(cls, cfg: SpeechConfig, wait=True):
        self = cls()
        self.checks_itself = cfg.tts.startswith("pocket")
        self._stt = [_Worker(f"stt-{i}", _stt_main, cfg, self._stt_message, self._stt_dead) for i in range(cfg.stt_workers)]
        self._tts = [_Worker(f"tts-{i}", _tts_main, cfg, self._tts_message, self._tts_dead) for i in range(cfg.tts_workers)]
        self._watch = asyncio.create_task(self._watchdog(), name="speech-watchdog")
        while wait and not self.healthy():
            await asyncio.sleep(0.05)
        return self

    def _next(self):
        self._id += 1
        return self._id

    def ready(self) -> dict[str, tuple[int, int]]:
        """Workers able to work, and how many there should be, for each kind."""
        return {k: (sum(w.state in (State.WARM, State.BUSY) for w in ws), len(ws)) for k, ws in (("stt", self._stt), ("tts", self._tts))}

    def healthy(self) -> bool:
        return all(up == of for up, of in self.ready().values())

    async def _watchdog(self):
        while True:
            await asyncio.sleep(0.25)
            for w in [*self._stt, *self._tts]:
                w.check()

    # speech to text
    def listen(self, call_id: str) -> SttStream:
        return SttStream(self, call_id, self._pick())

    def _pick(self) -> _Worker:
        """The least loaded worker that is up, or any if none is."""
        up = [w for w in self._stt if w.state in (State.WARM, State.BUSY)] or self._stt
        return min(up, key=lambda w: sum(s._worker is w for s in self._streams.values()))

    def _stt_message(self, worker, msg):
        if msg[0] == "text":
            if s := self._streams.get(msg[1]):
                s._text(msg[2], msg[3])
        elif msg[0] == "fed":
            worker.outstanding = 0 if not worker._out.qsize() else worker.outstanding
            for sid, n in msg[1].items():
                if s := self._streams.get(sid):
                    s.pending -= n

    def _stt_dead(self, worker):
        for s in self._streams.values():
            if s._worker is worker:
                s._worker_died()

    # text to speech
    async def speak(self, text: str, timing: dict | None = None) -> AsyncIterator[bytes]:
        """24 kHz mono 16-bit PCM. Closing the iterator stops the work. timing receives wait_s, the time spent waiting for a worker.

        If the worker dies before anything was heard, another one says it. After that, words would be repeated.
        """
        heard = False
        try:
            async for pcm in self._speak(text, timing):
                heard = True
                yield pcm
            return
        except WorkerDied:
            if heard:
                raise
        async for pcm in self._speak(text, timing):
            yield pcm

    async def _speak(self, text: str, timing: dict | None) -> AsyncIterator[bytes]:
        t0 = time.monotonic()
        worker = await self._free_worker()
        if timing is not None:
            timing["wait_s"] = time.monotonic() - t0
        rid = self._next()
        reply = self._replies[rid] = _Reply(worker)
        try:
            worker.send(("say", rid, text))
            while True:
                try:
                    item = await asyncio.wait_for(reply.audio.get(), FIRST_AUDIO_S)
                except TimeoutError:
                    raise SpeechLost(f"no audio within {FIRST_AUDIO_S} s") from None
                if item is None:
                    return
                if isinstance(item, SpeechLost):
                    raise item
                yield item
        finally:
            if self._replies.pop(rid, None):
                worker.tell(("cancel", rid))

    async def _free_worker(self):
        deadline = time.monotonic() + WORKER_WAIT_S
        while True:
            if free := next((w for w in self._tts if w.state is State.WARM), None):
                return free
            gate = asyncio.get_running_loop().create_future()
            self._waiting.append(gate)
            try:
                await asyncio.wait_for(gate, deadline - time.monotonic())
            except TimeoutError:
                raise SpeechLost(f"no text-to-speech worker was free within {WORKER_WAIT_S} s") from None
            finally:
                if gate in self._waiting:
                    self._waiting.remove(gate)

    def _tts_message(self, worker, msg):
        if msg[0] == "pcm":
            if r := self._replies.get(msg[1]):
                r.audio.put_nowait(msg[2])
            return
        if msg[0] == "done":
            worker.outstanding = 0
            if r := self._replies.pop(msg[1], None):
                r.audio.put_nowait(None)
        if self._waiting:  # a worker is free: let the longest-waiting reply try
            gate = self._waiting.pop(0)
            if not gate.done():
                gate.set_result(None)

    def _tts_dead(self, worker):
        for r in self._replies.values():
            if r.worker is worker:
                r.audio.put_nowait(WorkerDied(f"speech worker {worker.name} died"))

    async def close(self):
        self._watch.cancel()
        await asyncio.gather(self._watch, *(w.close() for w in [*self._stt, *self._tts]), return_exceptions=True)
