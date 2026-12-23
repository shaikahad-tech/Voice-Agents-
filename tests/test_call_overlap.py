"""Talking over the agent, silence, "hold on" and "say that again", over real WebRTC with fake speech and the fake LLM."""

import asyncio
import json

import numpy as np

from tests.test_call import SPEECH, Caller, now, opened, serve
from tests.test_call_desk import agents, say
from voice_agent import call as call_module
from voice_agent.store import Store

NEW = {"opening_version": "v8", "prompt_version": "v4"}
LONG = "We repair all makes of machine and we have been here for years. Our people are trained and they carry the parts with them. Ask me anything."
SHORT = SPEECH[: 48000 * 6 // 10]


async def over(c, clip=SHORT, after=1.2):
    """Speak over the agent, and return how long it went on after the caller's first sound."""
    await c.hear(now() - 0.05)
    await asyncio.sleep(after)
    t0 = now()
    c.voice.say(clip)
    last = t0
    while now() - t0 < 2.0:
        heard = [t + s for t, s in c.sounds if t0 <= t]
        gap = [t for t, s in c.sounds if t > last + 0.15]
        if gap:
            break
        last = max([last, *heard])
        await asyncio.sleep(0.01)
    return last - t0


def test_a_real_interruption_stops_the_reply_and_is_answered(tmp_path):
    async def t(rig):
        await rig.llm(reply=LONG)
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            assert await c.ask(SPEECH) is not None
            await rig.llm(reply="Yes, we do.")  # the first reply has been made by now
            stopped = await over(c)
            assert stopped < 0.75, stopped  # voice detection takes 0.2 s, and the network and jitter buffer add theirs
            assert await c.hear(c.voice.spoke_until + 0.3, 6)
            await c.quiet()
        rows = [r for r in await rig.records("reply", 2) if r["kind"] == "reply"]
        heard = rows[0]["agent"]
        assert rows[0]["errors"] == ["interrupted by the caller"] and 3 < len(heard.split()) < 20 and LONG.startswith(heard[:20])
        assert rows[0]["ms"]["total"] > 0
        assert rows[1]["caller"] == "stop do you repair refrigerators" and rows[1]["agent"] == "Yes, we do."
        told = (await rig.seen())[-1]["messages"]
        assert told[-2] == {"role": "assistant", "content": rows[0]["agent"]} and told[-1]["content"] == rows[1]["caller"]

    serve(tmp_path, t, ["tell me about washing machine repair", "stop do you repair refrigerators"], **NEW)


def test_haan_and_noise_do_not_stop_the_agent(tmp_path):
    async def t(rig):
        await rig.llm(reply=LONG)
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            assert await c.ask(SPEECH) is not None
            await over(c)
            await c.quiet(1.5)
        rows = [r for r in await rig.records("reply") if r["kind"] == "reply"]
        assert len(rows) == 1 and rows[0]["errors"] == [] and rows[0]["agent"].endswith("Ask me anything.") and len(await rig.seen()) == 1

    serve(tmp_path, t, ["tell me about washing machine repair", "haan okay"], **NEW)


def test_yes_over_the_digits_confirms_nothing_but_no_is_heard(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            assert await c.ask(SPEECH) is not None
            await over(c)  # yes that's right, in the middle of the digits
            await c.quiet(1.5)
            c.voice.say(SHORT)
            await c.hear(c.voice.spoke_until, 8)
            await c.quiet()
        await rig.records("call_end")
        rows = [r for r in await rig.records() if r["kind"] in ("fixed_line", "reply", "capture")]
        assert rows[0]["agent"].startswith("I heard four five seven") and rows[0]["errors"] == []
        assert rows[1]["agent"].startswith("Sorry, I didn't catch that. Is the number right?")
        assert "capture" not in [r["kind"] for r in rows[:2]]

    serve(tmp_path, t, ["my order number is 457712", "yes that's right", "yes that's right"], **NEW)


def test_going_on_before_the_reply_makes_one_turn(tmp_path):
    async def t(rig):
        await rig.llm(delay_s=1.1, reply="We do.")
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            c.voice.say(np.concatenate([SPEECH, np.zeros(int(48000 * 0.8), "float32"), SPEECH]))
            while c.voice.talking:
                await asyncio.sleep(0.02)
            assert await c.hear(c.voice.spoke_until, 8)
            await c.quiet()
        rows = await rig.records("reply")
        assert rows[-1]["caller"] == "do you repair washing machines made by Samsung" and rows[-1]["agent"].endswith("We do.")
        users = [m["content"] for m in (await rig.seen())[-1]["messages"] if m["role"] == "user" and "<reference>" not in m["content"]]
        assert users == ["do you repair washing machines made by Samsung"] and "dropped" in [r["kind"] for r in await rig.records()]

    serve(tmp_path, t, ["do you repair washing machines", "made by Samsung"], **NEW)


def test_silence_is_checked_twice_and_then_the_call_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(call_module, "SILENCE_S", 1.0)

    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await asyncio.wait_for(c.closed.wait(), 40)
        got = agents(await rig.records("call_end") and await rig.records())
        assert got[0].startswith("I'm still here") and got[1].startswith("I can't hear you") and got[2].endswith("Goodbye.") and len(got) == 3

    serve(tmp_path, t, **NEW)


def test_a_yes_to_the_check_in_confirms_no_number(tmp_path, monkeypatch):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await say(c)
            next(iter(rig.app.state.calls.values()))[0]._patience = 0.5
            await asyncio.sleep(1.5)
            await c.quiet()
            await say(c)
        got = agents(await rig.records("fixed_line", 3))
        assert got[0].startswith("I heard four") and got[1].startswith("I'm still here") and got[2].startswith("I heard four")
        assert all(r["kind"] != "capture" for r in await rig.records())

    serve(tmp_path, t, ["my order number is 457712", "yes"], **NEW)


def test_hold_on_and_say_that_again(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await say(c, 3)
            assert next(iter(rig.app.state.calls.values()))[0]._patience == call_module.HOLD_S
        got = agents(await rig.records("fixed_line", 3))
        assert got[0] == got[1] and "4 to 7 working days" in got[0] and got[2] == "Sure, take your time." and json.dumps(await rig.seen()) == "[]"

    serve(tmp_path, t, ["how long does delivery take", "can you say that again please", "one minute please"], **NEW)


def test_a_yes_over_the_first_half_of_a_question_saves_nothing(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await c.ask(SPEECH)
            await over(c, after=0.1)
            await c.quiet(1.5)
        rows = await rig.records("fixed_line", 3)
        assert "interrupted by the caller" in rows[0]["errors"] and rows[1]["caller"] == "yes raise it"
        assert Store("mithila", rig.settings.data).open_requests()["tickets"] == [] and "?" in rows[1]["agent"]  # it asks again

    serve(tmp_path, t, ["I want to register a complaint", "yes raise it"], **NEW)


def test_yes_then_no_wait_does_not_leave_the_wrong_number(tmp_path):
    for i, pause in enumerate((0.6, 1.5)):  # before the next line is heard, and over it
        async def t(rig, pause=pause):
            store = Store("mithila", rig.settings.data)
            store.setup()
            async with Caller(rig.base, "mithila") as c:
                await opened(c)
                await c.ask(SPEECH)
                await c.quiet()
                c.voice.say(np.concatenate([SHORT, np.zeros(int(48000 * pause), "float32"), SHORT]))
                await asyncio.sleep(pause + 3)
                await c.quiet(1.5)
            rows = [r for r in await rig.records() if r["kind"] in ("fixed_line", "reply")]
            assert "whole number again" in rows[-1]["agent"], [(r["caller"], r["agent"]) for r in rows]

        texts = ["where is my order number 457711", "yes that's right", "no wait that's wrong"]
        serve(tmp_path / str(i), t, texts, opening_version="v10", prompt_version="v5")
