"""The phone channel against a stand-in written from Plivo's documents. It proves nothing about a real account."""

import asyncio
import json

import numpy as np
import pytest
import soundfile as sf
import soxr
import websockets

from tests.test_call import serve
from tests.test_call_desk import agents
from tools.fake_plivo import FakePlivo, PhoneCaller
from voice_agent import phone
from voice_agent.config import ConfigError, load_businesses
from voice_agent.store import Store

NEW = {"opening_version": "v7", "prompt_version": "v4", "phone": True}
PUBLIC, NUMBERS = "https://calls.test", {"918000000001": "mithila", "918000000002": "kaveriya"}
x, sr = sf.read("tests/data/speech_cc0.wav", dtype="float32")
SPEECH = (soxr.resample(x, sr, 8000) * 32767).astype("int16")


def phone_test(tmp_path, monkeypatch, test, texts=("hello there",), **settings):
    async def main(rig):
        async with FakePlivo() as plivo:
            object.__setattr__(account, "api", plivo.url)
            await test(rig, plivo, lambda to="918000000001", **kw: PhoneCaller(plivo, rig.base, PUBLIC, to, **kw))

    account = phone.Account("MATEST", "plivo-test-token", PUBLIC, NUMBERS)
    monkeypatch.setattr(phone.Account, "from_env", classmethod(lambda cls, businesses: account))
    serve(tmp_path, main, texts, **{**NEW, **settings})


async def ended(plivo, caller):
    """The provider was told to end this call. It happens just after the place is given back."""
    for _ in range(200):
        if caller.call in plivo.ended:
            return True
        await asyncio.sleep(0.05)
    return False


async def none_left(rig):
    for _ in range(200):
        a = rig.app.state.admission
        if not a.calls and not a.busy and not rig.app.state.calls:
            return True
        await asyncio.sleep(0.05)
    return False


def test_a_phone_call_from_start_to_end(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        c = caller(jitter=0.01)
        assert await c.dial()
        await c.quiet()
        for _ in range(2):
            assert 0 < await c.ask(SPEECH) < 2.2
            await c.quiet()
        await asyncio.wait_for(c.closed.wait(), 10)
        assert await ended(plivo, c) and plivo.ended == [c.call] and c.problems == [] and await none_left(rig)
        await c.webhook("/phone/hangup", Event="Hangup", AnswerTime="2026-12-23 10:00:00", EndTime="2026-12-23 10:00:41")
        rows = await rig.records("billing")
        rows = await rig.records()
        assert "transcribed" in rows[0]["agent"] and "Mithila" in rows[0]["agent"] and {r["channel"] for r in rows} == {"phone"}
        assert agents(rows)[0].startswith("Customer support is open") and "Goodbye" in agents(rows)[1]
        assert rows[-1]["kind"] == "billing" and rows[-1]["ms"] == {"length": 41000, "billed": 60000}

    phone_test(tmp_path, monkeypatch, t, ["what are your timings", "ok thank you bye"])


def test_a_number_by_phone_keys(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        c = caller()
        await c.dial()
        await c.quiet()
        await c.press("4539148803436467")  # no keypad is open: a card number typed by habit
        for _ in range(3):
            await c.ask(SPEECH)
            await c.quiet()
        await c.press("4577#")  # too short
        await c.quiet(1.0)
        await c.press("99*457712#")
        await c.quiet(1.0)
        await c.leave()
        kept = json.dumps(await rig.records("call_end"))
        capture = (await rig.records("capture"))[-1]["capture"]
        assert capture["result"] == "confirmed" and capture["by"] == "keypad"
        said = " ".join(agents(await rig.records()))
        assert "phone's keypad" in said and "right number of digits" in said and "4539148803436467" not in kept and "on your screen" not in said

    phone_test(tmp_path, monkeypatch, t, ["where is my order", "45771", "45771"])


def test_only_signed_webhooks_count(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        c = caller()
        assert (await c.webhook("/phone/answer", token="wrong")).status_code == 403
        assert (await c.webhook("/phone/answer", change={"To": "918000000002"})).status_code == 403
        assert (await c.webhook("/phone/answer", Extra="x" * 30_000)).status_code == 413
        assert (await c.webhook("/phone/hangup", token="wrong")).status_code == 403
        r = await caller(to="919999999999").webhook("/phone/answer")
        assert "<Hangup" in r.text and "<Stream" not in r.text
        assert not rig.app.state.calls

    phone_test(tmp_path, monkeypatch, t)


def test_a_stream_belongs_to_one_announced_call_once(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        c = caller()
        with pytest.raises(websockets.InvalidStatus):
            await c.open(f"wss://calls.test/phone/stream/{'a' * 32}")
        first, again = await c.webhook("/phone/answer"), await c.webhook("/phone/answer")
        assert first.text == again.text
        address = first.text.split("</Stream>")[0].split(">")[-1]
        with pytest.raises(websockets.InvalidStatus):
            await c.open(address, token="wrong")
        other = caller()
        await other.open(address, call=other.call)  # a stream that names another call is ended
        await asyncio.wait_for(other.closed.wait(), 5)
        with pytest.raises(websockets.InvalidStatus):
            await c.open(address)
        assert not rig.app.state.calls and rig.app.state.admission.calls == 0

    phone_test(tmp_path, monkeypatch, t)


def test_the_end_may_come_before_the_start(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        c = caller()
        await c.webhook("/phone/hangup", Event="Hangup")
        assert not await c.dial()
        d = caller()
        r = await d.webhook("/phone/answer")
        await d.webhook("/phone/hangup", Event="Hangup")
        with pytest.raises(websockets.InvalidStatus):
            await d.open(r.text.split("</Stream>")[0].split(">")[-1])
        assert not rig.app.state.calls

    phone_test(tmp_path, monkeypatch, t)


def test_a_lost_connection_ends_the_call_everywhere(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        plivo.fail = 1  # the first attempt to hang up fails
        a, b = caller(), caller(to="918000000002")
        await asyncio.gather(a.dial(), b.dial())
        await asyncio.gather(a.quiet(), b.quiet())
        await a.leave(webhook=False)
        await b.leave(webhook=True)
        assert await none_left(rig) and await ended(plivo, a)
        by = {r["call_id"]: r["business"] for r in await rig.records("call_end", 2)}
        assert by == {f"phone-{a.call}": "mithila", f"phone-{b.call}": "kaveriya"}

    phone_test(tmp_path, monkeypatch, t)


def test_a_busy_line_takes_a_number_by_keys(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        a, b = caller(), caller()
        await a.dial()
        await a.quiet()
        await b.dial()
        await b.quiet(1.0)
        await b.press("9845012345#")
        await asyncio.wait_for(b.closed.wait(), 15)
        assert [c["phone"] for c in Store("mithila", rig.settings.data).open_requests()["callbacks"]] == ["9845012345"]
        assert await ended(plivo, b)
        await a.leave()
        assert await none_left(rig)

    phone_test(tmp_path, monkeypatch, t, safe_calls=1)


def test_it_does_not_start_unchecked():
    env = {"PLIVO_AUTH_ID": "a", "PLIVO_AUTH_TOKEN": "b", "VOICE_PUBLIC_URL": "https://x.test"}
    b = load_businesses()
    with pytest.raises(ConfigError, match="is empty"):
        phone.Account.from_env(b, {})
    with pytest.raises(ConfigError, match="Still unknown"):
        phone.Account.from_env(b, env)
    with pytest.raises(ConfigError, match="no business file"):
        phone.Account.from_env(b, {**env, "VOICE_CHANNELS_CHECKED": "yes"})
    with pytest.raises(ValueError):
        asyncio.run(phone.hang_up(phone.Account("a", "b", "c", {}), ""))
    assert np.abs(SPEECH).max() > 1000


def test_the_spending_limit_holds_for_phone_calls_too(tmp_path, monkeypatch):
    async def t(rig, plivo, caller):
        monkeypatch.setattr(type(rig.app.state.pool), "may_start", False, raising=False)
        c = caller()
        assert not await c.dial()
        assert not rig.app.state.calls and rig.app.state.admission.calls == 0

    phone_test(tmp_path, monkeypatch, t)
