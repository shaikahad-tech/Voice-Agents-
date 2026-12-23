"""Too many callers, and things that break during a call. Real WebRTC, fake speech, fake LLM."""

import asyncio
import os
import signal
import time

import httpx
import pytest

from tests.test_call import SPEECH, Caller, opened, serve
from tests.test_call_desk import agents, say
from voice_agent.store import Store

NEW = {"opening_version": "v7", "prompt_version": "v4"}


async def get(rig, path, **headers):
    async with httpx.AsyncClient(base_url=rig.base) as http:
        return await http.get(path, headers=headers)


async def nobody_left(rig):
    t0 = time.monotonic()
    while time.monotonic() - t0 < 25:  # a caller who vanishes while connecting is noticed after 15 s
        a = rig.app.state.admission
        if not a.calls and not a.busy and not rig.app.state.calls:
            print(f"every place back after {time.monotonic() - t0:.1f} s")
            return True
        await asyncio.sleep(0.05)
    print("left:", {k: (c.phase, c._busy) for k, (c, _) in rig.app.state.calls.items()})
    return False


def test_a_busy_caller_can_leave_a_number(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as first:
            await opened(first)
            async with Caller(rig.base, "mithila") as busy:
                assert (await get(rig, "/health")).json()["full"]
                opening = await busy.keypad()
                assert (await busy.press(opening)).json() == {"result": "shown"}
                assert (await busy.press(opening, "12345")).json() == {"result": "wrong"}
                assert (await busy.press(opening, "9845012345")).json() == {"result": "accepted"}
                await asyncio.wait_for(busy.closed.wait(), 15)
            assert 0 < await first.ask(SPEECH) < 2  # the first call is not disturbed
        await rig.records("call_end", 2)
        got = [r["agent"] for r in await rig.records() if r["call_id"] == busy.call_id]
        assert "All our lines are busy" in got[0] and any("Your callback request is saved" in x for x in got)
        s = Store("mithila", rig.settings.data)
        assert [c["phone"] for c in s.open_requests()["callbacks"]] == ["9845012345"]
        assert len(await rig.seen()) <= 1 and await nobody_left(rig)

    serve(tmp_path, t, ["what are your timings"], safe_calls=1, **NEW)


def test_many_calls_at_once_get_exactly_the_places_there_are(tmp_path):
    async def t(rig):
        async def one(i):
            c = Caller(rig.base, ("mithila", "kaveriya")[i % 2])
            try:
                await c.__aenter__()
                return c
            except httpx.HTTPStatusError as e:
                assert e.response.status_code == 503 and "busy" in e.response.text
                await c.pc.close()

        got = await asyncio.gather(*(one(i) for i in range(16)))
        a = rig.app.state.admission
        assert (a.calls, a.busy, a.refused) == (3, 10, 3)
        await asyncio.gather(*(c.__aexit__() for c in got if c))
        assert await nobody_left(rig)

    serve(tmp_path, t, safe_calls=5, tokens_per_minute=100, **NEW)


def test_failed_set_ups_give_their_place_back(tmp_path):
    async def t(rig):
        async with httpx.AsyncClient(base_url=rig.base) as http:
            for sdp in ("nonsense", "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n") * 5:
                token = (await http.post("/api/session", json={"business": "mithila"})).json()["token"]
                assert (await http.post("/api/offer", json={"token": token, "sdp": sdp})).status_code == 400
        assert rig.app.state.admission.calls == rig.app.state.admission.busy == 0

    serve(tmp_path, t, safe_calls=1, **NEW)


def test_without_the_llm_code_still_answers(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            await rig.llm(status=500)
            for _ in range(6):
                assert 0 < await c.ask(SPEECH) < 2.2
                await c.quiet()
        await rig.records("call_end")
        got = agents(await rig.records())
        assert rig.app.state.gate.state != "closed" and rig.app.state.gate.trips >= 1
        assert got[4].startswith("A person at Kaveriya") and got[5].startswith("We are open from 9 am")
        assert len(await rig.seen()) <= 8  # the breaker stopped asking

    serve(tmp_path, t, ["hello there"] * 5 + ["what are your timings"], **NEW)


@pytest.mark.parametrize("kind", ["_stt", "_tts"])
def test_a_killed_worker_is_covered_by_the_other(tmp_path, kind):
    async def t(rig):
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            stream = next(iter(rig.app.state.pool._streams.values()))
            victim = stream._worker if kind == "_stt" else rig.app.state.pool._tts[0]
            os.kill(victim.pid, signal.SIGKILL)
            await say(c, 2)
        assert agents(await rig.records("fixed_line", 1))[-1].startswith("We are open from 9 am")

    serve(tmp_path, t, ["what are your timings"], speech={"stt_workers": 2, "tts_workers": 2}, **NEW)


def test_with_no_speech_left_the_caller_can_type_a_number(tmp_path, monkeypatch):
    from voice_agent.speech import pool

    monkeypatch.setattr(pool, "RESTART_S", (600,))

    async def t(rig):
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            for w in rig.app.state.pool._stt:
                os.kill(w.pid, signal.SIGKILL)
            t0 = time.monotonic()
            opening = await c.keypad(20)
            assert opening and time.monotonic() - t0 < 14
            await c.press(opening)
            assert (await c.press(opening, "9845012345")).json() == {"result": "accepted"}
            await asyncio.wait_for(c.closed.wait(), 15)
            assert rig.app.state.admission.limit == 0
        assert len(Store("kaveriya", rig.settings.data).open_requests()["callbacks"]) == 1
        assert any("technical problem" in a for a in agents(await rig.records("fixed_line", 2)))

    serve(tmp_path, t, **NEW)


def test_metrics_need_a_key_from_elsewhere_and_hold_no_words(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await say(c)
        await rig.records("call_end")
        r = await get(rig, "/metrics")
        assert r.status_code == 200 and "active calls" in r.text and "SIMULATED" in r.text
        for private in ("9845012345", "I heard you", "98450"):
            assert private not in r.text

    serve(tmp_path, t, ["my phone is broken 9845012345"], **NEW)
