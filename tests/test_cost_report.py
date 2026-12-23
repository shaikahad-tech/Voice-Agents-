import pytest

from cost.model import load_prices
from tools.cost_report import report
from voice_agent.config import ROOT


def row(kind, channel="phone", business="a", at=10, **kw):
    return {"kind": kind, "channel": channel, "business": business, "at": at, "model": "", "simulated": False, "rupees": 0.0, "ms": {}, **kw}


def test_costs_add_up_by_business_and_channel():
    rows = [row("call_end", ms={"length": 120000}), row("billing", ms={"billed": 150000}), row("reply", model="m", rupees=0.02),
            row("reply", model="m", rupees=None), row("call_end", "web", "b", ms={"length": 60000}), row("call_end", "web", "b", at=1, ms={"length": 9e9})]
    r = report(rows, load_prices(ROOT / "cost/prices.toml"), rent=3.0, since=5)
    a, b = r["lines"]["a", "phone"], r["lines"]["b", "web"]
    assert a["telephony"] == pytest.approx(2.5 * 0.38) and a["LLM"] == 0.02 and a["server share"] == pytest.approx(2) and b["total"] == pytest.approx(1)
    assert a["a minute"] == pytest.approx((0.95 + 0.02 + 2) / 2) and r["replies with unknown cost"] == 1
