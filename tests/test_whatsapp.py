"""The WhatsApp channel against a stand-in written from Meta's documents. It proves nothing about a real account."""

import asyncio
import time

import httpx
import pytest

from tests.test_call import SPEECH, opened, serve
from tests.test_call_desk import agents
from tests.test_phone import none_left
from tools.fake_meta import FakeMeta, WhatsAppCaller
from voice_agent import whatsapp
from voice_agent.config import ConfigError, load_businesses

NEW = {"opening_version": "v7", "prompt_version": "v4", "whatsapp": True}


def wa_test(tmp_path, monkeypatch, test, texts=("hello there",), **settings):
    async def main(rig):
        async with FakeMeta() as meta:
            object.__setattr__(account, "graph", meta.url)
            await test(rig, meta, lambda number="111", **kw: WhatsAppCaller(meta, rig.base, number, **kw))

    account = whatsapp.Account("app-secret", "verify-me", "access-token", "", {"111": "mithila", "222": "kaveriya"})
    monkeypatch.setattr(whatsapp.Account, "from_env", classmethod(lambda cls, businesses: account))
    serve(tmp_path, main, texts, **{**NEW, **settings})


async def saw(meta, caller, action):
    for _ in range(200):
        if action in meta.actions(caller.id):
            return True
        await asyncio.sleep(0.05)
    return False


def test_two_businesses_at_once(tmp_path, monkeypatch):
    async def t(rig, meta, caller):
        async with caller() as a, caller("222") as b:
            await asyncio.gather(opened(a), opened(b))
            assert all(0 < s < 2.2 for s in await asyncio.gather(a.ask(SPEECH), b.ask(SPEECH)))
            await asyncio.gather(a.quiet(), b.quiet())
            await asyncio.gather(a.ask(SPEECH), b.ask(SPEECH))
            await asyncio.gather(a.quiet(), b.quiet())
        for c in (a, b):
            assert await saw(meta, c, "terminate") and meta.actions(c.id)[:2] == ["pre_accept", "accept"]
        assert meta.problems == [] and await none_left(rig)
        rows = await rig.records("call_end", 2)
        rows = await rig.records()
        for name in ("Mithila", "Kaveriya"):
            mine = [r for r in rows if r["business"] == name.lower()]
            assert name in mine[0]["agent"] and "transcribed" in mine[0]["agent"] and {r["channel"] for r in mine} == {"whatsapp"}
            assert len(agents(mine)) == 2

    wa_test(tmp_path, monkeypatch, t, ["what are your timings"])


def test_the_agent_can_end_the_call(tmp_path, monkeypatch):
    async def t(rig, meta, caller):
        async with caller() as c:
            await opened(c)
            await c.ask(SPEECH)
            assert await saw(meta, c, "terminate") and await none_left(rig)

    wa_test(tmp_path, monkeypatch, t, ["ok thank you bye"])


def test_webhooks_must_be_signed_and_the_address_verified(tmp_path, monkeypatch):
    async def t(rig, meta, caller):
        c = caller()
        session = await c.offer()
        assert (await c.webhook("connect", secret="wrong", session=session)).status_code == 403
        assert (await c.webhook("connect", change=b" ", session=session)).status_code == 403
        async with httpx.AsyncClient(base_url=rig.base) as http:
            good = {"hub.mode": "subscribe", "hub.challenge": "12345", "hub.verify_token": "verify-me"}
            r = await http.get("/whatsapp", params=good)
            assert r.status_code == 200 and r.text == "12345"
            assert (await http.get("/whatsapp", params={**good, "hub.verify_token": "no"})).status_code == 403
        await asyncio.sleep(0.3)
        assert meta.log == [] and not rig.app.state.calls
        await c.pc.close()

    wa_test(tmp_path, monkeypatch, t)


def test_repeats_old_notices_and_early_ends_start_nothing_extra(tmp_path, monkeypatch):
    async def t(rig, meta, caller):
        early = caller()
        session = await early.offer()
        await early.webhook("terminate", status="COMPLETED")
        await early.webhook("connect", session=session)
        old = caller()
        await old.webhook("connect", at=time.time() - 600, session=await old.offer())
        await asyncio.sleep(0.3)
        assert meta.log == [] and not rig.app.state.calls
        async with caller() as c:
            for _ in range(3):
                await c.webhook("connect", session={"sdp_type": "offer", "sdp": c.pc.localDescription.sdp})
            await opened(c)
            assert rig.app.state.admission.calls == 1 and meta.actions(c.id) == ["pre_accept", "accept"]
            await c.webhook("terminate", status="COMPLETED", duration=5)
            assert await none_left(rig)
        assert "terminate" not in meta.actions(c.id)  # Meta ended it, so there is nothing to end
        await early.pc.close()
        await old.pc.close()

    wa_test(tmp_path, monkeypatch, t)


@pytest.mark.parametrize("problem", ["pre_accept", "accept", "media", "unknown number", "full"])
def test_a_call_that_cannot_be_set_up_is_ended_and_its_place_returned(tmp_path, monkeypatch, problem):
    monkeypatch.setattr(whatsapp, "MEDIA_S", 2)

    async def t(rig, meta, caller):
        meta.refuse = {problem}
        if problem == "full":
            rig.app.state.admission.full_limit = rig.app.state.admission.limit = rig.app.state.admission.busy = 0  # full_limit: the limit is worked out again when a speech worker comes back
            monkeypatch.setattr("voice_agent.limits.BUSY_CALLS", 0)
        async with caller("999" if problem == "unknown number" else "111", connect_media=problem != "media") as c:
            assert await saw(meta, c, "reject" if problem in ("unknown number", "full") else "terminate")
            assert await none_left(rig)

    wa_test(tmp_path, monkeypatch, t)


def test_it_does_not_start_unchecked():
    b, env = load_businesses(), dict.fromkeys(("WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN", "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_GRAPH_URL"), "x")
    no_url, env = env, {**env, "VOICE_PUBLIC_URL": "https://calls.example.com"}
    for given, why in (({}, "is empty"), (no_url, "VOICE_PUBLIC_URL is empty"), (env, "Still unknown"), ({**env, "VOICE_CHANNELS_CHECKED": "yes"}, "no business file")):
        with pytest.raises(ConfigError, match=why):
            whatsapp.Account.from_env(b, given)
    assert "secret" not in repr(whatsapp.Account("secret", "secret", "secret", "g", {}))


def test_one_bad_call_notice_does_not_hide_a_good_one():
    import json

    good = {"id": "wacid.1", "event": "terminate", "timestamp": "5"}
    bad = [{"id": 7, "event": "connect"}, "text", {"id": "wacid.2", "event": "connect", "timestamp": "nan", "session": {"sdp": "m=audio"}}, {"event": "x"}]
    raw = json.dumps({"entry": [{"changes": [{"field": "calls", "value": {"metadata": {"phone_number_id": "1"}, "calls": [*bad, good]}}, {"field": "calls", "value": {}}]}]})
    assert [c["id"] for _, c in whatsapp._calls(raw.encode())] == ["wacid.1"] and whatsapp._calls(b"[" * 100000) == []
