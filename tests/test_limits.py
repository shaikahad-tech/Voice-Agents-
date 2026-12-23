import json
import logging
import random

import pytest

from voice_agent.limits import BUSY_CALLS, Admission, LlmGate, host, retry_after, safe_calls
from voice_agent.metrics import ENOUGH, Metrics, page
from voice_agent.record import Turn


def test_the_limit_is_seventy_percent_of_what_was_measured(tmp_path):
    f = tmp_path / "c.json"
    assert safe_calls(f)[0] == 0
    f.write_text(json.dumps({"safe_calls": 9, "host": host()}))
    assert safe_calls(f) == (9, "") and Admission(9).full_limit == 6 and Admission(1).full_limit == 1 and Admission(0).full_limit == 1
    f.write_text(json.dumps({"safe_calls": 9, "host": {"system": "Other"}}))
    assert safe_calls(f)[0] == 0
    f.write_text("{")
    assert safe_calls(f)[0] == 0


def test_no_more_than_the_limit_and_every_place_comes_back_once():
    a = Admission(9)
    got = [a.take(b) for b in ("x", "y") * 25]
    calls, busy = [p for p in got if p and not p.busy], [p for p in got if p and p.busy]
    assert len(calls) == 6 and len(busy) == BUSY_CALLS and a.refused == 50 - 6 - BUSY_CALLS
    for p in calls + busy:
        p.release()
        p.release()
    assert a.calls == 0 and a.busy == 0
    rng, held = random.Random(1), []
    for _ in range(2000):
        if held and rng.random() < 0.5:
            held.pop(rng.randrange(len(held))).release()
        elif p := a.take(rng.choice("xyz")):
            held.append(p)
        assert a.calls == sum(not p.busy for p in held) <= 6 and a.busy == sum(p.busy for p in held)


def test_one_business_cannot_take_every_place():
    a = Admission(9)
    assert sum(not a.take("x").busy for _ in range(8)) == 5 and not a.take("y").busy


def test_fewer_workers_admit_fewer_calls():
    a = Admission(9)
    first = [a.take("x") for _ in range(4)]
    a.workers(1, 2)
    assert a.limit == 3 and a.take("y").busy and a.calls == 4
    a.workers(0, 2)
    assert a.limit == 0
    a.workers(2, 2)
    assert a.limit == 6 and not a.take("y").busy and all(not p.busy for p in first)


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def test_the_breaker_opens_tries_once_and_closes():
    c = Clock()
    g = LlmGate(clock=c)
    for _ in range(3):
        assert g.allow()
        g.failed("500")
    assert g.state == "open" and not g.allow()
    c.t += 20
    assert g.state == "half open" and g.allow() and not g.allow()  # one trial at a time
    g.failed("500")
    assert g.state == "open"
    c.t += 20
    assert g.allow()
    g.abandoned()
    assert g.allow()
    g.worked()
    assert g.state == "closed" and g.allow() and g.allow()


def test_old_failures_do_not_add_up():
    c = Clock()
    g = LlmGate(clock=c)
    for _ in range(6):
        g.failed("500")
        c.t += 20
    assert g.state == "closed"


@pytest.mark.parametrize("error,seconds", [
    ("Error code: 429 - rate limit reached, please try again in 7.66s", 7.66), ("429 Please try again in 2m59.56s.", 179.56),
    ("rate_limit_exceeded, try again in 500ms", 0.5), ("Error code: 429", 60), ("Error code: 500", 0), ("429 try again in 1h2m3s", 3723),
])
def test_rate_limit_waits(error, seconds):
    assert retry_after(error) == pytest.approx(seconds)


def test_a_rate_limit_opens_at_once_for_the_time_given():
    c = Clock()
    g = LlmGate(clock=c)
    g.failed("429 try again in 30s")
    c.t += 29
    assert not g.allow()
    c.t += 2
    assert g.allow()


def test_the_free_limits_are_not_reached():
    c = Clock()
    g = LlmGate(per_minute=10, per_day=100, clock=c)
    assert sum(g.allow() for _ in range(15)) == 10
    c.t += 61
    assert g.allow()
    sent = 11
    while c.t < 1000 + 80000:
        c.t += 30
        sent += g.allow()
    assert sent == 95
    g = LlmGate(tokens_minute=8000, clock=c)
    assert g.allow()
    g.worked(7700)
    assert not g.allow()
    c.t += 61
    assert g.allow()


def turn(**kw):
    return Turn("c", "<b>alpha</b>", "web", 1, "reply", caller="my number is 9845012345", agent="hello", **kw)


def test_alerts_start_once_and_clear_once(caplog):
    m, a, g = Metrics({"web": 0.1}), Admission(9), LlmGate()
    with caplog.at_level(logging.WARNING, "voice_agent.alerts"):
        for _ in range(3):
            m.watch(a, g, (1, 2), 100, 0)
        for _ in range(3):
            m.watch(a, g, (2, 2), 100, 0)
    rows = [json.loads(r.message) for r in caplog.records]
    assert [(r["alert"], r["state"]) for r in rows] == [("speech workers", "started"), ("speech workers", "cleared")]
    for _ in range(ENOUGH):
        m.turn(turn(ms={"total": 4000}, errors=["x"], model="m", rupees=1.0))
    m.turn(Turn("c", "<b>alpha</b>", "web", 1, "call_end", ms={"length": 600000}))
    for _ in range(5):
        a.take("x"), a.take("y")
    a.safe = 7
    g.failed("429")
    m.watch(a, g, (2, 2), 1, 4)
    assert set(m.alerts.active) == {"errors", "latency", "disk", "near capacity", "LLM breaker", "records dropped", "cost"}


def test_the_page_escapes_names_and_holds_no_words():
    m = Metrics({"web": 0.1})
    m.turn(turn(ms={"total": 900}, model="m"))
    m.turn(Turn("c", "<b>alpha</b>", "web", 1, "call_end", ms={"length": 60000}))
    text = page({"Latency": m.latency(), "Cost": m.llm_cost(), "Alerts": list(m.alerts.recent)})
    assert "<b>" not in text and "&lt;b&gt;alpha" in text and "9845012345" not in text and "hello" not in text


def test_one_call_cannot_use_up_everyones_requests():
    g = LlmGate(per_minute=10, clock=Clock())
    assert sum(g.allow("a") for _ in range(9)) == 5 and sum(g.allow("b") for _ in range(4)) == 4
