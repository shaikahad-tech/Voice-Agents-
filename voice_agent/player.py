"""Plays the agent's speech in real time, so that it can stop at once, go on from the last word, and know what was heard (decision 62)."""

import asyncio
import time
from collections import deque

import numpy as np

STEP_S = 0.02
LEAD_S = 0.06  # sent ahead of real time, so that small delays are not heard. Also the most that still plays after a pause
REWIND_S = 1.2  # how far back to look for a gap between words when going on
QUIET = 300  # a 20 ms piece below this level is a gap

now = time.monotonic


class Player:
    """add() and mark() queue; everything is played, or reached, in that order."""

    def __init__(self, send, rate):
        """send(pcm): hands one piece to the transport."""
        self._send, self._rate, self._step = send, rate, int(rate * STEP_S) * 2
        self._queue: deque = deque()  # bytearray of sound, or a function to call when it is reached
        self._played = bytearray()  # the end of what was sent, for going back
        self._spans: list[list] = []  # [first byte, last byte, text] of this utterance
        self._added = self._sent = 0  # bytes of this utterance
        self._due, self._wake, self.paused = 0.0, asyncio.Event(), False
        self.utterance = 0  # counts them, so that sound made for an old one is not added to a new one
        self._task: asyncio.Task | None = None

    def start(self):
        self._task = asyncio.create_task(self._run(), name="player")

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    @property
    def busy(self) -> bool:
        """Something is playing, waiting to play, or still being heard."""
        return any(isinstance(x, bytearray) for x in self._queue) or now() < self._due

    @property
    def left_s(self) -> float:
        """Seconds of sound the caller has not heard yet."""
        return sum(len(x) for x in self._queue if isinstance(x, bytearray)) / 2 / self._rate + max(0.0, self._due - now())

    # --- queueing
    def begin(self):
        """A new utterance: words are counted from here."""
        self._spans, self._added, self._sent, self.utterance = [], 0, 0, self.utterance + 1

    def add(self, pcm: bytes):
        if self._queue and isinstance(self._queue[-1], bytearray):
            self._queue[-1] += pcm
        else:
            self._queue.append(bytearray(pcm))
        self._added += len(pcm)
        self._wake.set()

    def words(self, text: str):
        """The text of the sound added since the last call."""
        self._spans.append([self._spans[-1][1] if self._spans else 0, self._added, text])

    def mark(self, reached):
        """reached() runs once everything before it has been heard."""
        self._queue.append(reached)
        self._wake.set()

    # --- control
    def pause(self):
        self.paused = True

    def resume(self):
        """Go on from the last gap between words, so that no half word is heard."""
        if not self.paused:
            return
        back, look = 0, self._played[-int(self._rate * REWIND_S) * 2 :]
        for i in range(len(look) - self._step, -1, -self._step):
            back = len(look) - i
            if np.abs(np.frombuffer(bytes(look[i : i + self._step]), "int16")).max(initial=0) < QUIET:
                break
        else:
            back = 0  # no gap nearby: go on where it stopped
        if back:
            again = bytearray(self._played[-back:])
            del self._played[-back:]
            self._sent -= back
            if self._queue and isinstance(self._queue[0], bytearray):
                self._queue[0][:0] = again
            else:
                self._queue.appendleft(again)
        self.paused = False
        self._wake.set()

    def cut(self) -> str:
        """Drop everything that has not been heard, marks too. Returns the words that were."""
        heard = self.heard()
        self._queue.clear()
        self._played.clear()
        self.paused, self._due = False, 0.0
        self.begin()
        return heard

    def heard(self) -> str:
        """Whole clauses, and the share of the words of the clause that was cut, by time. Good to about one word."""
        at, out = self._sent - max(0, int((self._due - now()) * self._rate)) * 2, []
        for first, last, text in self._spans:
            if at >= last:
                out.append(text)
            elif at > first:
                words = text.split()
                out.append(" ".join(words[: int(len(words) * (at - first) / (last - first))]))
        return " ".join(filter(None, out))

    # --- playing
    async def _run(self):
        while True:
            if self.paused or not self._queue:
                self._wake.clear()
                await self._wake.wait()
                continue
            head = self._queue[0]
            if not isinstance(head, bytearray):
                wait = self._due - now()
                if wait > 0:
                    await asyncio.sleep(min(wait, STEP_S))
                    continue
                self._queue.popleft()
                head()
                continue
            wait = self._due - LEAD_S - now()
            if wait > 0:
                await asyncio.sleep(wait)
                if self.paused or not self._queue or self._queue[0] is not head:
                    continue
            piece = bytes(head[: self._step])
            del head[: self._step]
            if not head:
                self._queue.popleft()
            self._played = (self._played + piece)[-int(self._rate * REWIND_S) * 2 :]
            self._sent += len(piece)
            self._due = max(self._due, now()) + len(piece) / 2 / self._rate
            await self._send(piece)
