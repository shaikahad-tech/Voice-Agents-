"""What happened in each turn, and what it cost. Written by one background task, never on the audio path."""

import asyncio
import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cost.model import inr, load_prices

logger = logging.getLogger(__name__)
PRICE = {"openai/gpt-oss-20b": "groq_gpt_oss_20b", "claude-haiku-5-5": "claude_haiku_5_5"}
MAX_WAITING = 2000


@dataclass
class Turn:
    call_id: str
    business: str
    channel: str
    turn: int
    kind: str  # opening, reply, fixed_line, capture, call_end
    caller: str = ""
    agent: str = ""  # only what the caller heard
    ms: dict[str, float] = field(default_factory=dict)
    model: str = ""
    prompt: str = ""
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0  # includes reasoning
    reasoning_tokens: int = 0
    rupees: float | None = 0.0  # None when it cannot be known
    simulated: bool = False
    errors: list[str] = field(default_factory=list)
    tools: list[dict] = field(default_factory=list)  # name, result and time of each lookup or write
    capture: dict | None = None  # for kind "capture": how an order or phone number was obtained
    at: float = field(default_factory=time.time)


class Costs:
    def __init__(self, path: Path, model: str):
        prices = load_prices(path)
        self.rate = {f: inr(prices, "llm", PRICE.get(model, ""), f) for f in ("input", "cached_input", "output")}

    def rupees(self, input_tokens: int, cached: int, output: int) -> float | None:
        """input_tokens includes the cached ones and output includes reasoning, as OpenAI-compatible APIs report them."""
        r = self.rate
        if None in r.values():
            return None
        return ((input_tokens - cached) * r["input"] + cached * r["cached_input"] + output * r["output"]) / 1e6


def forget(path: Path, days: float) -> int:
    """Delete turns older than this many days. The new file replaces the old one in one step."""
    before, kept, gone = time.time() - days * 86400, path.with_suffix(".tidy"), 0
    with open(path, encoding="utf-8") as old, open(kept, "w", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as new:
        for line in old:
            try:
                keep = json.loads(line)["at"] >= before
            except (ValueError, KeyError, TypeError):
                keep = False  # unreadable, so its age cannot be known
            gone += not keep
            if keep:
                new.write(line)
    os.replace(kept, path)
    return gone


class Recorder:
    def __init__(self, path: Path, on_add=None, keep_days=30):
        self._keep, self._tidied = keep_days, 0.0
        self.path, self.dropped, self._on_add = path, 0, on_add
        self._queue: asyncio.Queue = asyncio.Queue(MAX_WAITING)
        self._task = asyncio.create_task(self._write(), name="recorder")

    def add(self, turn: Turn):
        if self._on_add:
            self._on_add(turn)
        try:
            self._queue.put_nowait(turn)
        except asyncio.QueueFull:
            self.dropped += 1
            logger.error("turn record dropped, %d so far: the disk is not keeping up", self.dropped)

    async def _write(self):
        while True:
            try:
                batch = [await asyncio.wait_for(self._queue.get(), 3600)]
            except TimeoutError:  # a quiet server must still forget old turns on time
                await asyncio.to_thread(self._tidy)
                continue
            while not self._queue.empty():
                batch.append(self._queue.get_nowait())
            try:
                await asyncio.to_thread(self._append, "".join(json.dumps(asdict(t), ensure_ascii=False) + "\n" for t in batch))
            except Exception as e:  # whatever went wrong, later turns must still be recorded
                self.dropped += len(batch)
                logger.error("%d turn records lost: %s", len(batch), type(e).__name__)
            finally:
                for _ in batch:
                    self._queue.task_done()

    def _append(self, text):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Transcripts are private: only this user may read them. Broken characters from the LLM are replaced, not fatal.
        with open(self.path, "a", encoding="utf-8", errors="replace", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            os.fchmod(f.fileno(), 0o600)  # the file may be older than this rule
            f.write(text)
        self._tidy()

    def _tidy(self):
        if time.time() - self._tidied > 86400 and self.path.exists():  # here, because only this task writes the file
            self._tidied = time.time()
            forget(self.path, self._keep)

    async def close(self):
        await self._queue.join()
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
