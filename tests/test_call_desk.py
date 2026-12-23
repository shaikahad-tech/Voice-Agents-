"""Whole calls with the desk: knowledge, guides, lookups, tickets and callbacks, over real WebRTC with fake speech and the fake LLM."""

import json

from tests.test_call import SPEECH, Caller, opened, serve
from voice_agent.config import ROOT
from voice_agent.ingest import ingest
from voice_agent.store import Store

NEW = {"opening_version": "v6", "prompt_version": "v4"}


def stores(rig, *businesses):
    out = []
    for b in businesses:
        s = Store(b, rig.settings.data)
        s.setup()
        ingest(s, ["help.txt"], ROOT / "knowledge" / b)
        out.append(s)
    return out


async def say(c, times=1):
    for _ in range(times):
        assert await c.ask(SPEECH) is not None
        await c.quiet()


def agents(rows):
    return [r["agent"] for r in rows if r["kind"] in ("fixed_line", "reply")]


def test_approved_answers_and_guides_need_no_llm(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            await say(c, 5)
        assert await rig.seen() == []
        got = agents(await rig.records("fixed_line", 5))
        assert got[0].startswith("Our support line is open from 8 am") and "power light" in got[1] and "wait ten seconds" in got[2]
        assert got[3].startswith("100 Mbps is 599") and got[4].startswith("Good, I'm glad")

    serve(tmp_path, t, ["what are your timings", "my internet is not working", "no", "what plans do you have", "yes it is working now"], **NEW)


def test_a_passage_is_given_for_one_turn_and_made_up_figures_are_stopped(tmp_path):
    async def t(rig):
        stores(rig, "tarangini")
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            await rig.llm(reply="A lost router costs fifteen hundred rupees to replace.")
            await rig.llm(reply="A lost router costs 1,500 rupees to replace.")
            await say(c)
            await rig.llm(reply="You can pause it for up to 90 days, at no price at all.")
            await say(c)
            await rig.llm(reply="Sure thing, I've booked a technician for you.")
            await say(c)
        seen = await rig.seen()
        one, two = (json.dumps(r["messages"]) for r in seen[:2])
        assert "1,500 rupees" in one and "<reference>" in one and "60 days" not in one
        assert "60 days" in two and two.count("<reference>") == one.count("<reference>")
        rows = [r for r in await rig.records("reply", 3) if r["kind"] == "reply"]
        assert rows[0]["agent"] == "A lost router costs 1,500 rupees to replace." and rows[0]["tools"][0]["tool"] == "search_knowledge_base"
        assert "90" not in rows[1]["agent"] and "I don't know that" in rows[1]["agent"] and rows[1]["errors"] == ["reply stopped: not_known"]
        assert "booked" not in rows[2]["agent"] and "haven't done anything" in rows[2]["agent"]

    serve(tmp_path, t, ["what does a lost router cost", "can I pause the connection", "the router speed in my home is slow"], **NEW)


def test_an_order_is_told_only_after_both_details_match(tmp_path):
    async def t(rig):
        s, other = stores(rig, "mithila", "kaveriya")
        s.put_order("457712", "9845012345", "shipped", "2027-01-02")
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await say(c, 5)
        got = agents(await rig.records("fixed_line", 5))
        assert "order number and registered phone" in got[0] and "I heard" in got[1] and "phone number registered" in got[2]
        assert got[4] == "Your order is on its way, and it is expected on Saturday the second of January."
        assert await rig.seen() == []

    serve(tmp_path, t, ["where is my order", "457712", "yes that's right", "9845012345", "yes that's right"], **NEW)


def test_a_ticket_and_a_goodbye(tmp_path):
    async def t(rig):
        s = stores(rig, "kaveriya")[0]
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            await say(c, 3)
            import asyncio

            await asyncio.wait_for(c.closed.wait(), 10)  # the agent hangs up after its goodbye
        got = agents(await rig.records("fixed_line", 3))
        assert got[0].startswith("Shall I raise a ticket about a repair") and got[1].endswith("one zero zero one.") and "Goodbye" in got[2]
        assert [x["number"] for x in s.open_requests()["tickets"]] == ["1001"]

    serve(tmp_path, t, ["please send a technician", "yes please", "no thank you bye"], **NEW)


def test_danger_comes_first(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "kaveriya") as c:
            await opened(c)
            await say(c)
        assert "one one two" in agents(await rig.records("fixed_line", 1))[0] and await rig.seen() == []

    serve(tmp_path, t, ["there is smoke coming from order number 4577121"], **NEW)


def test_a_missing_database_does_not_end_the_call(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            (rig.settings.data / "mithila.db").unlink()
            await say(c, 2)
        got = agents(await rig.records("fixed_line", 2))
        assert "I don't know that" in got[0] and got[1].startswith("Delivery is free above 999")

    serve(tmp_path, t, ["what does gift wrapping cost", "what are the delivery charges"], **NEW)


def test_danger_is_heard_in_the_middle_of_a_number(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await say(c, 2)
        got = agents(await rig.records("fixed_line", 2))
        assert "I heard" in got[0] and "one one two" in got[1]

    serve(tmp_path, t, ["my order number is 457712", "there is smoke coming from the machine"], **NEW)
