"""Numbers for the operator, and alerts. It never receives what anyone said, so it cannot show it."""

import html
import json
import logging
import time
from collections import deque

logger = logging.getLogger("voice_agent.alerts")
WINDOW_S = 900  # figures cover the last 15 minutes
ENOUGH = 20  # turns needed before a rate or a percentile can raise an alert
LATENCY_P95_MS, ERROR_SHARE, DISK_FREE_GB, NEAR_FULL, COST_OVER = 2500, 0.05, 2.0, 0.8, 1.25


def percentile(values, q):
    v = sorted(values)
    return v[min(len(v) - 1, int(q * len(v)))] if v else None


class Alerts:
    """Each is logged once when it starts and once when it clears."""

    def __init__(self):
        self.active: dict[str, dict] = {}
        self.recent: deque = deque(maxlen=50)

    def check(self, name, on, detail=""):
        if on and name not in self.active:
            self.active[name] = {"alert": name, "detail": detail, "since": time.time()}
            self._log(logging.ERROR, {"alert": name, "state": "started", "detail": detail})
        elif not on and name in self.active:
            del self.active[name]
            self._log(logging.WARNING, {"alert": name, "state": "cleared"})

    def once(self, name, detail=""):
        """Something that happened, with no end to wait for."""
        self._log(logging.ERROR, {"alert": name, "state": "event", "detail": detail})

    def _log(self, level, row):
        self.recent.append({"at": time.time(), **row})
        logger.log(level, "%s", json.dumps(row))


class Metrics:
    def __init__(self, targets: dict[str, float]):
        """targets: the most a minute may cost, in rupees, by channel."""
        self._targets, self._turns, self._ended = targets, deque(), deque()
        self.alerts = Alerts()

    def turn(self, t):
        """Takes only numbers and labels from a turn record."""
        now = time.time()
        if t.kind == "call_end":
            self._ended.append((now, t.business, t.channel, t.ms.get("length", 0) / 60000))
        elif t.kind in ("reply", "fixed_line"):
            self._turns.append((now, t.business, t.channel, "LLM" if t.model else "code", t.ms.get("total"), bool(t.errors), t.rupees or 0.0))
        for q in (self._turns, self._ended):
            while q and q[0][0] < now - WINDOW_S:
                q.popleft()

    def latency(self) -> dict[str, dict]:
        groups = {}
        for _, _, channel, by, total, _, _ in self._turns:
            if total is not None:
                groups.setdefault(f"{channel}, {by}", []).append(total)
        return {k: {"turns": len(v), "p50_ms": percentile(v, 0.5), "p95_ms": percentile(v, 0.95)} for k, v in sorted(groups.items())}

    def llm_cost(self) -> dict[str, dict]:
        out = {}
        for _, business, channel, minutes in self._ended:
            row = out.setdefault((business, channel), [0.0, 0.0])
            row[0] += minutes
        for _, business, channel, _, _, _, rupees in self._turns:
            if (business, channel) in out:
                out[business, channel][1] += rupees
        return {f"{b}, {c}": {"minutes": round(m, 1), "llm_rupees_a_minute": round(r / m, 4) if m else None, "target": self._targets.get(c)}
                for (b, c), (m, r) in sorted(out.items())}

    def watch(self, admission, gate, workers, disk_free_gb, dropped):
        """Raise and clear alerts. Called every few seconds."""
        a, n = self.alerts, len(self._turns)
        bad = sum(t[5] for t in self._turns)
        slow = percentile([t[4] for t in self._turns if t[4] is not None], 0.95)
        a.check("errors", n >= ENOUGH and bad / n > ERROR_SHARE, f"{bad} of {n} turns")
        a.check("latency", n >= ENOUGH and slow is not None and slow > LATENCY_P95_MS, f"p95 {slow} ms")
        a.check("disk", disk_free_gb < DISK_FREE_GB, f"{disk_free_gb:.1f} GB free")
        a.check("near capacity", admission.calls >= NEAR_FULL * admission.safe, f"{admission.calls} of {admission.safe} safe calls")
        a.check("LLM breaker", gate.state != "closed", gate.state)
        a.check("speech workers", workers[0] < workers[1], f"{workers[0]} of {workers[1]} ready")
        a.check("records dropped", dropped > 0, str(dropped))
        over = [k for k, v in self.llm_cost().items() if v["target"] and v["minutes"] >= 5 and v["llm_rupees_a_minute"] > COST_OVER * v["target"]]
        a.check("cost", bool(over), ", ".join(over))


def page(data: dict) -> str:
    """The figures as plain tables. Everything is escaped."""
    e = lambda v: html.escape(str(v))  # noqa: E731

    def table(title, value):
        if isinstance(value, list):
            rows = "".join(f"<tr>{''.join(f'<td>{e(v)}</td>' for v in r.values())}</tr>" for r in value) or "<tr><td>none</td></tr>"
        else:
            flat = lambda v: ", ".join(f"{a} {b}" for a, b in v.items()) if isinstance(v, dict) else v  # noqa: E731
            rows = "".join(f"<tr><th scope=row>{e(k)}</th><td>{e(flat(v))}</td></tr>" for k, v in value.items()) or "<tr><td>none yet</td></tr>"
        return f"<h2>{e(title)}</h2><table>{rows}</table>"

    return ("<!doctype html><html lang=en><meta charset=utf-8><meta http-equiv=refresh content=10>"
            "<meta name=viewport content='width=device-width'>"
            "<title>Voice agent metrics</title><style>body{font:16px system-ui;margin:2rem;max-width:60rem}table{border-collapse:collapse}"
            "th,td{text-align:left;padding:.3rem .8rem;border-bottom:1px solid #ccc}"
            "</style><h1>Voice agent metrics</h1>"
            + "".join(table(k, v) for k, v in data.items()) + "</html>")
