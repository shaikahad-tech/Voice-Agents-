"""What every provider channel shares: the server it starts calls on, repeated webhooks, and reading requests safely."""

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)
CHECKED = "VOICE_CHANNELS_CHECKED"


@dataclass(frozen=True)
class Host:
    """The call server, as a channel sees it."""

    launch: Callable
    admission: object
    businesses: dict
    calls: dict
    draining: Callable[[], bool]
    metrics: object
    state: object


class Recent:
    """Remembers IDs for a while. Providers send the same webhook more than once, and sometimes the end before the start."""

    def __init__(self, seconds=3600, most=10000, clock=time.monotonic):
        self._seconds, self._most, self._clock, self._items = seconds, most, clock, OrderedDict()

    def get(self, key):
        self._forget()
        return self._items.get(key, (0, None))[1]

    def first(self, key, value=True) -> bool:
        """True only the first time a key is seen."""
        self._forget()
        if key in self._items:
            return False
        self._items[key] = self._clock(), value
        return True

    def pop(self, key):
        return self._items.pop(key, (0, None))[1]

    def _forget(self):
        while self._items:
            at, _ = next(iter(self._items.values()))
            if at > self._clock() - self._seconds and len(self._items) <= self._most:
                return
            self._items.popitem(last=False)


async def body(request: Request, most: int) -> bytes:
    """The raw bytes, never more than `most`."""
    out = bytearray()
    async for piece in request.stream():
        out += piece
        if len(out) > most:
            raise HTTPException(413, "too large")
    return bytes(out)


def masked(number: str) -> str:
    return f"...{number[-2:]}" if number else "unknown"


async def until(what, tries=3, pause=1.0) -> bool:
    """Tries an action that ends a call at the provider. A call left open costs money, so failure is reported, not hidden."""
    for i in range(tries):
        try:
            if await what():
                return True
        except Exception as e:  # network trouble of any kind: try again
            logger.warning("the provider could not be reached: %s", type(e).__name__)
        await asyncio.sleep(pause * (i + 1))
    return False
