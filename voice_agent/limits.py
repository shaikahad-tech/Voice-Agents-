"""How much is let in: places for calls, and requests to the LLM. Shared by every call on the server, and touched only from the event loop."""

import json
import math
import os
import platform
import random
import re
import time
from collections import deque
from pathlib import Path

ADMIT = 0.7  # SPEC 8: share of the measured safe number of calls
BUSINESS_SHARE = 0.7  # one business may hold this share of the places, and always at least one
BUSY_CALLS = 10  # calls that only play recorded lines; beyond these, a call is refused before it is answered


def host() -> dict:
    return {"system": platform.system(), "machine": platform.machine(), "cores": os.cpu_count()}


def safe_calls(path: Path, here=None) -> tuple[int, str]:
    """(measured safe calls, "") or (0, why the measurement cannot be used)."""
    try:
        d = json.loads(path.read_text())
        safe = d["safe_calls"]
        if not isinstance(safe, int) or safe < 1:
            return 0, "the capacity file has no safe number of calls"
    except (OSError, ValueError, KeyError):
        return 0, "there is no capacity measurement"
    if (d.get("host") or {}) != (here or host()):
        return 0, "capacity was measured on a different machine"
    return safe, ""


class Place:
    def __init__(self, admission, business, busy):
        self._admission, self.business, self.busy, self._held = admission, business, busy, True

    def release(self):
        """However a call ends, and however many times this is called, one place comes back."""
        if self._held:
            self._held = False
            self._admission._back(self)


class Admission:
    def __init__(self, safe: int):
        self.safe, self.full_limit = safe, max(1, math.floor(safe * ADMIT))
        self.limit, self.active, self.busy, self.refused = self.full_limit, {}, 0, 0

    @property
    def calls(self) -> int:
        return sum(self.active.values())

    def workers(self, up: int, of: int):
        """Fewer speech workers carry fewer calls. Active calls stay."""
        self.limit = self.full_limit if up >= of else math.floor(self.full_limit * up / of)

    def take(self, business: str) -> Place | None:
        """A place for a call, a place for a busy call, or None. Nothing here waits, so two calls cannot get the same place."""
        share = max(1, math.ceil(self.full_limit * BUSINESS_SHARE))
        if self.calls < self.limit and self.active.get(business, 0) < share:
            self.active[business] = self.active.get(business, 0) + 1
            return Place(self, business, False)
        if self.busy < BUSY_CALLS:
            self.busy += 1
            return Place(self, business, True)
        self.refused += 1
        return None

    def _back(self, place):
        if place.busy:
            self.busy -= 1
        else:
            self.active[place.business] -= 1


class LlmGate:
    """One circuit breaker and one request budget for the LLM."""

    FAILURES, WINDOW_S, PAUSE_S = 3, 30.0, 15.0  # this many failures within the window open it for the pause
    MARGIN = 0.95  # stop short of the provider's limits

    def __init__(self, per_minute=0, per_day=0, tokens_minute=0, tokens_day=0, clock=time.time):
        """A limit of 0 means none."""
        self._limits = ((60, per_minute, 0), (86400, per_day, 0), (60, tokens_minute, 1), (86400, tokens_day, 1))
        self._clock, self._sent, self._failed = clock, deque(), deque()
        self._open_until, self._trial, self.trips, self.turned_away = 0.0, False, 0, 0

    @property
    def state(self) -> str:
        t = self._clock()
        return "open" if t < self._open_until else "half open" if self._open_until else "closed"

    def _spent(self) -> bool:
        t = self._clock()
        while self._sent and self._sent[0][0] <= t - 86400:
            self._sent.popleft()
        for window, limit, tokens in self._limits:
            if limit:
                used = sum(s[1] if tokens else 1 for s in self._sent if s[0] > t - window)
                if used + (0 if tokens else 1) > limit * (self.MARGIN if limit >= 20 else 1):
                    return True
        return False

    def allow(self, call="") -> bool:
        """One call may use half of a minute's requests. May a request go out now? After a pause exactly one goes, as a trial."""
        t, per_minute = self._clock(), self._limits[0][1]
        greedy = call and per_minute and sum(s[2] == call and s[0] > t - 60 for s in self._sent) >= max(1, per_minute // 2)
        if self.state == "open" or self._trial or greedy or self._spent():
            self.turned_away += 1
            return False
        self._trial = self.state == "half open"
        self._sent.append([t, 0, call])
        return True

    def worked(self, tokens=0):
        if self._sent:
            self._sent[-1][1] += tokens
        self._open_until, self._trial = 0.0, False
        self._failed.clear()

    def abandoned(self):
        """The caller left before an answer. That says nothing about the LLM."""
        self._trial = False

    def failed(self, error=""):
        t = self._clock()
        self._failed.append(t)
        while self._failed and self._failed[0] < t - self.WINDOW_S:
            self._failed.popleft()
        wait = retry_after(error)
        if wait or self._trial or len(self._failed) >= self.FAILURES:
            self._open_until, self._trial = t + (wait or self.PAUSE_S * random.uniform(1, 1.3)), False
            self.trips += 1
            self._failed.clear()


def retry_after(error: str) -> float:
    """Seconds a rate-limit reply asks for. 0 if it is another kind of error."""
    if not re.search(r"\b429\b|rate.?limit", error, re.I):
        return 0.0
    m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)(ms|s))?", error, re.I)
    if not m or not any(m.groups()):
        return 60.0
    hours, minutes, seconds, unit = m.groups()
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds or 0) / (1000 if unit == "ms" else 1) or 1.0
