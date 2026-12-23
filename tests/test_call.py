"""Whole calls over real WebRTC on this machine, with fake speech engines and the fake LLM. No models, no network, no keys."""

import asyncio
import json
import os
import signal
import socket
import time
from dataclasses import replace

import httpx
import pytest
import uvicorn

from tools.caller import Caller, clip, now
from voice_agent.config import Settings, load_businesses
from voice_agent.server import create_app, quiet_logs
from voice_agent.speech.pool import SpeechConfig
from voice_agent.store import Store

SPEECH = clip("tests/data/speech_cc0.wav")
quiet_logs()


class Rig:
    async def llm(self, **control):
        async with httpx.AsyncClient() as http:
            await http.post(f"{self.app.state.fake.root}/control", json=control)

    async def seen(self):
        async with httpx.AsyncClient() as http:
            return (await http.get(f"{self.app.state.fake.root}/seen")).json()

    async def records(self, kind=None, wait=1):
        """Records so far, waiting until there are at least `wait` of this kind."""
        for _ in range(100):
            path = self.settings.records
            rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
            rows = [r for r in rows if kind in (None, r["kind"])]
            if len(rows) >= wait:
                return rows
            await asyncio.sleep(0.05)
        return rows


def serve(tmp_path, test, texts=("hello there",), speech=None, **settings):
    async def main():
        rig = Rig()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # Written for calls without a desk. tests/test_call_desk.py covers calls with one.
        versions = {"opening_version": "v5", "prompt_version": "v3", **settings}
        rig.settings = Settings(port=port, speech="fake", records=tmp_path / "turns.jsonl", data=tmp_path / "business",
                                **{"keep_rejected_numbers": True, **versions})  # the tests check what was read back
        rig.app = create_app(rig.settings, SpeechConfig(stt_options={"texts": list(texts)}, **(speech or {})))
        rig.base = f"http://127.0.0.1:{port}"
        rig.server = uvicorn.Server(uvicorn.Config(rig.app, port=port, log_level="error"))
        rig.server.install_signal_handlers = lambda: None
        running = asyncio.create_task(rig.server.serve())
        while not rig.server.started:
            if running.done():
                running.result()
            await asyncio.sleep(0.05)
        try:
            await asyncio.wait_for(test(rig), 90)
        finally:
            rig.server.should_exit = True
            await running

    asyncio.run(main())


async def opened(c):
    assert await c.hear(0) is not None
    await c.quiet()


def test_a_call_is_heard_answered_and_recorded(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            for _ in range(2):
                assert 0 < await c.ask(SPEECH) < 2
                await c.quiet()
        opening, one, two, end = await rig.records(wait=4)
        assert opening["kind"] == "opening" and opening["errors"] == [] and "transcribed" in opening["agent"]
        assert "Tarangini Broadband" in opening["agent"] and "AI assistant" in opening["agent"]
        assert one["caller"] == "my router is not working" and two["caller"] == "the light is green"
        assert one["agent"].startswith("I heard you say, my router is not working.")
        assert {"end_of_turn", "speech_to_text", "llm", "speech", "playout", "total"} <= set(one["ms"])
        assert one["ms"]["total"] == pytest.approx(sum(one["ms"][k] for k in ("end_of_turn", "llm", "speech", "playout")), abs=1)
        assert two["cached_tokens"] > 0 and one["simulated"] and one["prompt"] == "system.v3" and one["model"] == "openai/gpt-oss-20b"
        fresh = two["input_tokens"] - two["cached_tokens"]
        assert two["rupees"] == pytest.approx((fresh * 0.17 + two["cached_tokens"] * 0.09 + two["output_tokens"] * 0.36) / 1e6 * 92.496665)
        assert end["kind"] == "call_end"
        request = (await rig.seen())[-1]
        assert request["model"] == "openai/gpt-oss-20b" and request["reasoning_effort"] == "low"
        roles = [m["role"] for m in request["messages"]]
        assert roles == ["system", "assistant", "user", "assistant", "user"]
        assert not rig.app.state.calls and not rig.app.state.pool._streams

    serve(tmp_path, t, ["my router is not working", "the light is green"])


def test_some_answers_are_never_left_to_the_llm(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            for _ in range(2):
                assert 0 < await c.ask(SPEECH) < 2
                await c.quiet()
            assert await rig.seen() == []
            await c.ask(SPEECH)
            await c.quiet()
        secret, recording = (await rig.records("fixed_line", 2))[:2]
        assert "keep that private" in secret["agent"] and "482913" not in json.dumps(secret)
        assert "transcribed" in recording["agent"] and "not recorded" in recording["agent"]
        told = (await rig.seen())[0]["messages"]  # the LLM still knows what was said
        assert "keep that private" in json.dumps(told) and "482913" not in json.dumps(told)

    serve(tmp_path, t, ["my OTP is 482913", "are you recording this call", "my router is not working"])


def test_a_long_reply_is_cut_and_a_silent_llm_is_covered(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            await rig.llm(reply="We are open every day. " + "Our plans start at a low price and include tax and support. " * 5)
            assert 0 < await c.ask(SPEECH) < 2
            await c.quiet()
            await rig.llm(reply=" ")
            assert 0 < await c.ask(SPEECH) < 2
            await c.quiet()
        long, silent = (await rig.records("reply", 2))[:2]
        assert long["agent"].startswith("We are open every day.") and len(long["agent"]) < 150 and long["agent"].endswith("support.")
        assert "one thing at a time" in silent["agent"] and silent["errors"] == ["the LLM returned nothing"]

    serve(tmp_path, t, ["tell me everything", "and the rest"])


def test_businesses_never_mix(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as a, Caller(rig.base, "kaveriya") as b:
            await asyncio.gather(opened(a), opened(b))
            for _ in range(3):
                await asyncio.gather(a.ask(SPEECH), b.ask(SPEECH))
                await asyncio.gather(a.quiet(), b.quiet())
        seen = await rig.seen()
        assert len(seen) == 6
        for r in seen:
            text = json.dumps(r)
            assert ("Mithila" in text) != ("Kaveriya" in text)
            assert "Tarangini" not in text
        rows = await rig.records("reply", 6)
        for r in rows:
            assert {x["business"] for x in rows if x["call_id"] == r["call_id"]} == {r["business"]}

    serve(tmp_path, t)


def test_secrets_reach_neither_the_llm_nor_the_records(tmp_path, capfd):
    texts = ["my card number is four five three two, zero one five one, one two eight three, zero three six six",
             "aadhaar is 2345 6789 0123 and the OTP is 482913",
             "call me on plus nine one 98450 12345 about order number 45771, pin code 560034"]

    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            for _ in texts:
                assert await c.ask(SPEECH) is not None
                await c.quiet()
        rows, seen = await rig.records("reply", 3), json.dumps(await rig.seen())
        kept = json.dumps(rows) + seen
        for secret in ("four five three two", "2345 6789", "482913", "three six six"):
            assert secret not in kept
        assert rows[2]["caller"] == texts[2] and "45771" in seen and "560034" in seen

    serve(tmp_path, t, texts, opening_version="v1")  # without number capture, so the third sentence goes straight to the LLM
    logs = "".join(capfd.readouterr())
    assert "482913" not in logs and "45771" not in logs and "How else can I help" not in logs


def test_without_interruptions_nothing_can_be_talked_over(tmp_path):
    async def t(rig):
        await rig.llm(reply="This is a long reply that goes on for a good while so that the caller can talk over all of it. " * 2)
        async with Caller(rig.base, "tarangini") as c:
            start = await c.hear(0)
            c.voice.say(SPEECH[:48000])  # one second, over the opening
            await c.quiet()
            assert c.sounds[-1][0] - start > 1.4  # played to the end
            await asyncio.sleep(1)
            assert await rig.seen() == []
            assert await c.ask(SPEECH) is not None
            c.voice.say(SPEECH[:48000])  # over the reply
            await c.quiet()
            await asyncio.sleep(1)
        assert len(await rig.seen()) == 1
        assert [r["caller"] for r in await rig.records("reply")] == ["first"]

    serve(tmp_path, t, ["first", "second"], interruptions=False)


def test_hanging_up_during_the_opening_is_recorded_as_incomplete(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await c.hear(0)
            async with httpx.AsyncClient() as http:
                await http.post(f"{rig.base}/api/hangup", json={"token": c.token})
        (row,) = await rig.records("opening")
        assert row["errors"] == ["the opening was not heard to the end"]
        await rig.records("call_end")
        assert not rig.app.state.calls

    serve(tmp_path, t)


@pytest.mark.parametrize("fault,error", [({"status": 500}, "500"), ({"delay_s": 5}, "timed out"), ({"fail_after": 6, "token_s": 0.01}, "")])
def test_llm_failure_is_answered_in_time_and_the_call_goes_on(tmp_path, fault, error):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            await rig.llm(reply="Please switch the router off and then wait for ten seconds before you go on", **fault)
            wait = await c.ask(SPEECH)
            assert wait is not None and wait < 2
            await c.quiet()
            (row,) = await rig.records("reply")
            assert "had trouble answering" in row["agent"] and row["errors"] and error in " ".join(row["errors"])
            assert row["rupees"] is None  # the tokens were used but never reported
            await rig.llm(status=200, delay_s=0, fail_after=None, reply=None)
            assert await c.ask(SPEECH) < 2
            await c.quiet()
        assert (await rig.records("reply", 2))[1]["errors"] == []

    serve(tmp_path, t)


def test_a_dead_speech_worker_mid_turn_asks_the_caller_to_repeat(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            c.voice.say(SPEECH)
            await asyncio.sleep(1)
            os.kill(rig.app.state.pool._stt[0].pid, signal.SIGKILL)
            while c.voice.talking:
                await asyncio.sleep(0.01)
            first = await c.hear(c.voice.spoke_until)
            assert first - c.voice.spoke_until < 2
            await c.quiet()
            assert await rig.seen() == []  # a damaged turn never reaches the LLM
            (row,) = await rig.records("fixed_line")
            assert "say it again" in row["agent"] and row["caller"] == ""
            while not rig.app.state.pool.healthy():
                await asyncio.sleep(0.05)
            assert await c.ask(SPEECH) is not None
            await c.quiet()
        assert len(await rig.records("reply")) == 1

    serve(tmp_path, t)


def test_noise_is_not_answered_twice_in_a_row(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            assert await c.ask(SPEECH) is not None
            await c.quiet()
            spoke_from = now()
            c.voice.say(SPEECH)
            await asyncio.sleep(4)
            assert not [s for s in c.sounds if s[0] > spoke_from]
        assert len(await rig.records("fixed_line")) == 1 and await rig.seen() == []

    serve(tmp_path, t, [""])


def test_a_caller_whose_phone_sends_nothing_while_quiet(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini", silent_gaps=True) as c:
            await opened(c)
            for _ in range(2):
                assert await c.ask(SPEECH) < 2
                await c.quiet()
        assert [r["errors"] for r in await rig.records("reply", 2)] == [[], []]

    serve(tmp_path, t)


async def says(c, times=1):
    for _ in range(times):
        assert await c.ask(SPEECH) is not None
        await c.quiet()


ORDER = "where is my order number four five double seven one two"  # 457712; Mithila's order numbers have six digits


def test_a_number_is_read_back_and_only_the_confirmed_one_reaches_the_llm(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c)
            assert await rig.seen() == []  # nothing until the caller has said yes
            await says(c)
        (request,) = await rig.seen()
        assert request["messages"][-1] == {"role": "user", "content": "where is my order number 457712"}
        assert "I heard" not in json.dumps(request) and "double" not in json.dumps(request["messages"][1:])
        line, capture, reply = [r for r in await rig.records(wait=4) if r["kind"] in ("fixed_line", "capture", "reply")]
        assert line["agent"].startswith("I heard four five seven, seven one two, is that right?")
        assert capture["capture"].pop("seconds") < 20
        assert capture["capture"] == {
            "type": "order", "result": "confirmed", "by": "voice", "misses": 0, "exchanges": 1, "heard": ["yes that's right"]}
        assert reply["caller"] == "where is my order number 457712"

    serve(tmp_path, t, [ORDER, "yes that's right"])


def test_an_order_number_first_taken_for_a_phone_number_is_reported_as_an_order(tmp_path, monkeypatch):
    from voice_agent import server
    any_length = {b.id: replace(b, order_digits=(4, 11)) for b in load_businesses().values()}
    monkeypatch.setattr(server, "load_businesses", lambda: any_length)

    async def t(rig):
        store = Store("mithila", rig.settings.data)
        store.setup()
        store.put_order("66659897271", "9845012345", "shipped", "2027-01-02")
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c, 6)
        one, two = await rig.records("capture", 2)
        assert (one["capture"]["type"], one["capture"]["misses"], two["capture"]["type"]) == ("order", 1, "phone")
        said = [r["agent"] for r in await rig.records()]
        assert any("order is on its way" in s for s in said), json.dumps(said)

    texts = ["It is odd a number six six five nine eight nine seven two seven one", "no that's wrong",
             "six six six five nine eight nine seven two seven one", "yes", "9845012345", "yes"]
    serve(tmp_path, t, texts, opening_version="v10", prompt_version="v5")


def test_two_misses_open_the_keypad_and_it_accepts_only_the_right_input(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c, Caller(rig.base, "tarangini") as other:
            await asyncio.gather(opened(c), opened(other))
            assert (await c.press("anything", "457712")).status_code == 409  # closed
            await says(c, 2)  # wrong number, "no"
            c.voice.say(SPEECH)  # wrong length again
            opening = await c.keypad()
            assert opening and c.messages[-1]["kind"] == "order"
            assert (await c.press(opening, "457712")).status_code == 409  # not shown yet
            assert (await c.press(opening)).json() == {"result": "shown"}
            assert await c.hear(now()) is not None
            await c.quiet()
            assert (await c.press(opening, "4577")).json() == {"result": "wrong"}
            assert (await other.press(opening, "457712")).status_code == 409
            assert (await c.press("0" * 16, "457712")).status_code == 409
            assert (await c.press(opening, "1" * 21)).status_code == 422
            assert (await c.press(opening, "457712", token="x.y")).status_code == 401
            assert await rig.seen() == []
            assert (await c.press(opening, "457712")).json() == {"result": "accepted"}
            assert (await c.press(opening, "999999")).status_code == 409  # closed again
            await c.hear(now())
            await c.quiet(1.2)
            assert c.messages[-1] == {"type": "keypad", "open": False, "id": opening}
        assert [r["messages"][-1]["content"] for r in await rig.seen()] == ["where is my order number 457712"]
        (row,) = await rig.records("capture")
        assert row["capture"]["by"] == "keypad" and row["business"] == "mithila" and "4577" not in json.dumps(row)
        assert row["capture"]["heard"] == ["no that's wrong", "[4 digits]"]

    serve(tmp_path, t, ["where is my order number 457711", "no that's wrong", "4577", "hello"])


def test_records_hold_only_numbers_that_were_confirmed(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c, 4)
        rows = await rig.records("reply")
        kept = json.dumps(await rig.records())
        assert "457711" not in kept and "seven one one" not in kept and "[6 digits]" in kept
        assert rows[0]["caller"] == "where is my order number 457712"

    serve(tmp_path, t, ["where is my order number 457711", "no that's wrong", "4 5 7 7 1 2", "yes that's right"], keep_rejected_numbers=False)


def test_digits_that_lead_nowhere_are_not_kept(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c, 3)
        kept = json.dumps([*await rig.records("fixed_line", 3), *await rig.seen()])
        assert "seven three" not in kept and "eight nine" not in kept and "[3 digits]" in kept

    texts = ["It is odd a number seven three zero", "my order number is four five eight nine one two",
             "no the machine is on fire four five eight nine one two"]
    serve(tmp_path, t, texts, keep_rejected_numbers=False, opening_version="v10", prompt_version="v5")


@pytest.mark.parametrize("bad", ["45771a", "４５７７１２", "-45771", "457 712"])
def test_the_keypad_takes_nothing_but_digits(tmp_path, bad):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c, 1)
            c.voice.say(SPEECH)
            opening = await c.keypad()
            await c.press(opening)
            for _ in range(2):
                assert (await c.press(opening, bad)).json() == {"result": "wrong"}
            assert (await c.press(opening, bad)).status_code == 409  # three tries, then it gives up
            assert await c.hear(now()) is not None
            await c.quiet()
        assert await rig.seen() == []
        assert (await rig.records("capture"))[0]["capture"]["result"] == "gave_up"

    serve(tmp_path, t, ["my order number is 45", "4577"])


def test_a_digit_too_short_for_voice_detection_does_not_end_the_number(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c, 2)
        said = [r["agent"] for r in await rig.records("fixed_line", 2)]
        assert "right number of digits" in said[0] and said[1].startswith("I heard four five seven, seven one two")

    # In the retry, two more digits turn up with no voice activity to announce them.
    serve(tmp_path, t, ["my order number is 4577", ["4 5 7 7", "4 5 7 7 1", "4 5 7 7 1 2"]])


def test_a_pause_inside_a_number_does_not_end_it(tmp_path):
    """The Acceptor's case: 0.95 s between two halves of a number that is being given for the first time."""
    import numpy as np

    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            assert await c.ask(np.concatenate([SPEECH, np.zeros(int(0.95 * 48000), "float32"), SPEECH])) > 0
            await c.quiet()
        rows = await rig.records("fixed_line")
        assert len(rows) == 1 and rows[0]["caller"].endswith("seven seven one two") and "four five seven" in rows[0]["agent"]

    half = "my order number is four five"  # the engine hears the rest only once it has been said
    serve(tmp_path, t, [[half, half, half + " seven seven one two"]])


def test_a_named_phone_number_is_not_complete_at_the_order_length():
    from types import SimpleNamespace

    from voice_agent.call import Call

    c = SimpleNamespace(_capture=None, business=SimpleNamespace(order_digits=(6, 6)))
    half = "my phone number is nine eight four five zero one"
    assert not Call._whole_number(c, half) and Call._too_short(c, half)
    assert Call._whole_number(c, half + " two three four five") and not Call._too_short(c, half + " two three four five")
    assert Call._whole_number(c, "my order number is four five seven seven one two")


def test_a_lost_word_beside_the_number_never_confirms_it(tmp_path):
    from voice_agent.speech.pool import TurnText

    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c)
            call = next(iter(rig.app.state.calls.values()))[0]
            call._stt.turn = TurnText()
            call._stt.turn._changed = True  # part of this reply was lost: it may have been "no"
            await says(c)
            assert await rig.seen() == []
            assert "Is the number right" in (await rig.records("fixed_line", 2))[-1]["agent"]

    serve(tmp_path, t, ["my order number is 457712", "457712"])


def test_sound_from_before_the_agent_stopped_is_not_an_answer():
    from types import SimpleNamespace

    from voice_agent.call import Call, Phase
    from voice_agent.speech.pool import TurnText

    async def main():
        dropped = []
        turn = TurnText()
        turn.add("")
        c = SimpleNamespace(phase=Phase.LISTENING, _stopping=None, _carry="", speech_ended_at=10.0, _listening_since=10.1,
                            _stt=SimpleNamespace(turn=turn, next_turn=lambda: dropped.append(1)))
        context = SimpleNamespace(get_messages=lambda: [], set_messages=lambda m: None)
        assert await Call.take_turn(c, context) is False and dropped == [1]  # it would fail on _begin() if it went any further

    asyncio.run(main())


def test_only_a_whole_yes_is_answered_without_waiting():
    from types import SimpleNamespace

    from voice_agent.call import Call
    from voice_agent.numbers import Capture, Format, Kind, Step

    c = SimpleNamespace(_capture=Capture(Kind.ORDER, Format(), True))
    for text, whole in (("Yes, that's right.", True), ("yes", True), ("yes that's", False), ("no that's wrong", False), ("yes but", False),
                        ("yes 4 5 7", False), (None, False), ("", False)):
        assert Call._plain_yes(c, text) is whole, text
    c._capture.step = Step.RETRY
    assert not Call._plain_yes(c, "yes")
    for digits, whole in ((6, True), ((4, 11), False)):  # a guess with ten digits may go on only where order numbers can be that long
        c.business = SimpleNamespace(order_digits=(digits, digits) if isinstance(digits, int) else digits)
        c._capture = Capture(Kind.PHONE, Format(), True, guessed=True)
        assert Call._whole_number(c, "9 8 4 5 0 1 2 3 4 5") is whole


def test_a_complete_number_is_not_thrown_away_over_a_blip(tmp_path):
    from types import SimpleNamespace

    from voice_agent.call import Call
    from voice_agent.numbers import Capture, Format, Kind, Step

    c = SimpleNamespace(business=SimpleNamespace(order_digits=(7, 7)), _capture=Capture(Kind.ORDER, Format(7, 7), True))
    assert Call._whole_number(c, "3 3 0 1 2 8 9") and not Call._whole_number(c, "3 3 0 1 2") and not Call._whole_number(c, None)
    c.business.order_digits = (4, 11)  # any length would do, so nothing proves that it is complete
    assert not Call._whole_number(c, "3 3 0 1 2 8 9")
    c._capture.step, c.business.order_digits = Step.RETRY, (7, 7)
    assert Call._too_short(c, "3 3 0 1 2") and not Call._too_short(c, "") and not Call._too_short(c, "3 3 0 1 2 8 9")


def test_without_a_working_screen_the_caller_is_told_honestly(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila", screen=False) as c:
            await opened(c)
            await says(c, 1)
            assert await c.ask(SPEECH) < 2
            await c.quiet()
        assert await rig.seen() == []
        rows = await rig.records()
        assert any("couldn't get that number" in r["agent"] for r in rows)
        assert (await rig.records("capture"))[0]["capture"]["result"] == "gave_up"

    serve(tmp_path, t, ["my order number is 45", "4577"])


def test_a_dead_voice_worker_does_not_stop_the_read_back(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            os.kill(rig.app.state.pool._tts[0].pid, signal.SIGKILL)
            assert await c.ask(SPEECH) < 2
            await c.quiet()
        assert "four five seven" in (await rig.records("fixed_line"))[0]["agent"]

    serve(tmp_path, t, [ORDER])


def test_secrets_said_during_capture_are_still_removed(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c, 3)
        kept = json.dumps(await rig.records()) + json.dumps(await rig.seen())
        assert "4532" not in kept and "482913" not in kept and "[removed]" in kept

    serve(tmp_path, t, [ORDER, "my card number is 4532015112830366", "the otp is 482913"])


def test_unconfirmed_digits_never_reach_the_llm(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c, 3)
            await rig.records("reply")
        (request,) = await rig.seen()
        last = request["messages"][-1]["content"]
        assert "457712" in last and "4577 " not in last + " " and "45771 " not in last

    # too short, so the retry is asked for at once; then the right number, then yes
    serve(tmp_path, t, ["my order number is 4577", "4 5 7 7 1 2", "yes that's right"])


def test_nobody_waits_two_seconds_in_silence(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            await rig.llm(delay_s=1.35)
            c.voice.say(SPEECH)
            while c.voice.talking:
                await asyncio.sleep(0.01)
            end = c.voice.spoke_until
            assert await c.hear(end) - end < 2
            await c.quiet(1.2)
        (row,) = await rig.records("reply")
        assert row["errors"] == [] and row["agent"].startswith("I heard you say") and "One moment" not in row["agent"]
        if "filler" in row["ms"]:
            assert row["ms"]["filler"] < row["ms"]["total"]  # the answer's own time is not hidden by it

    serve(tmp_path, t)


def test_a_tool_call_nobody_offered_is_asked_again_once(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            for errors in (1, 2):
                await rig.llm(tool_errors=errors)
                assert await c.ask(SPEECH) < 2
                await c.quiet()
        one, two = await rig.records("reply", 2)
        assert one["agent"].startswith("I heard you say") and "called a tool" in one["errors"][0]
        assert one["rupees"] is None  # the first request's tokens are never reported
        assert "had trouble answering" in two["agent"]

    serve(tmp_path, t)


def test_a_reply_that_never_comes_gets_a_filler_then_an_apology(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            await rig.llm(delay_s=20)
            assert await c.ask(SPEECH) < 2
            await c.quiet(1.5)
        (row,) = await rig.records("reply")
        assert "had trouble answering" in row["agent"] and "reply timed out" in row["errors"]

    serve(tmp_path, t)


def test_words_said_just_before_a_reply_do_not_spoil_the_next_number(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await rig.llm(delay_s=0.9)
            c.voice.say(SPEECH)
            while c.voice.talking:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.55)
            c.voice.say(SPEECH[:36000])  # goes on just as the reply is being made
            await c.hear(now())
            await c.quiet(1.2)
            await says(c)
            await rig.records("fixed_line")
        assert any("I heard four five seven, seven one two" in r["agent"] for r in await rig.records("fixed_line"))

    serve(tmp_path, t, ["what time do you open", ORDER, ORDER, ORDER])


def test_an_otp_said_during_a_call_is_never_read_aloud(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c)
        kept = json.dumps(await rig.records()) + json.dumps(await rig.seen())
        assert "482913" not in kept and "four eight two" not in kept and "I heard four" not in kept

    serve(tmp_path, t, ["the OTP for my order is 482913"])


def test_one_moment_is_said_once(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await rig.llm(delay_s=1.2)
            c.voice.say(SPEECH)
            while c.voice.talking:
                await asyncio.sleep(0.01)
            end = c.voice.spoke_until
            assert await c.hear(end) - end < 2
            await c.quiet(1.5)
        (row,) = await rig.records("reply")
        starts = [b[0] for a, b in zip(c.sounds, c.sounds[1:], strict=False) if b[0] - a[0] > 0.15 and b[0] > end]
        assert len(starts) <= 2 and "filler" in row["ms"]

    serve(tmp_path, t, ["I have called ten times"])


def test_the_old_opening_file_switches_capture_off(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "mithila") as c:
            await opened(c)
            await says(c)
        assert (await rig.seen())[0]["messages"][-1]["content"] == ORDER
        assert await rig.records("capture", 0) == []

    serve(tmp_path, t, [ORDER], opening_version="v1")


def test_time_limit_warns_then_ends_the_call(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await asyncio.wait_for(c.closed.wait(), 20)
        said = [r["agent"] for r in await rig.records("fixed_line", 2)]
        assert "has to end soon" in said[0] and "reached the time limit" in said[1]
        assert len(await rig.records("call_end")) == 1

    serve(tmp_path, t, max_call_s=6, warn_before_s=3)


def test_tokens_and_offers(tmp_path):
    async def t(rig):
        async with httpx.AsyncClient(base_url=rig.base) as http:
            assert (await http.post("/api/session", json={"business": "nobody"})).status_code == 404
            assert (await http.post("/api/session", json={"business": "mithila"}, headers={"origin": "http://evil.test"})).status_code == 403
            good = (await http.post("/api/session", json={"business": "mithila"})).json()["token"]
            body, sign = good.split(".")
            for bad in ("", "x", f"{body}.", f"{body}.{sign[:-2]}aa", f"{body[:-3]}AAA.{sign}", f".{sign}"):
                assert (await http.post("/api/offer", json={"token": bad, "sdp": "v=0"})).status_code == 401
            for extra in ({"pc_id": "x"}, {"type": "offer"}, {"request_data": {"business": "kaveriya"}}):
                assert (await http.post("/api/offer", json={"token": good, "sdp": "v=0", **extra})).status_code == 422
            assert (await http.post("/api/offer", json={"token": good, "sdp": "not sdp"})).status_code == 400
            assert (await http.post("/api/offer", json={"token": good, "sdp": "v=0"})).status_code == 401  # used
            await asyncio.sleep(1.1)
            old = (await http.post("/api/session", json={"business": "mithila"})).json()["token"]
            await asyncio.sleep(1.1)
            assert (await http.post("/api/offer", json={"token": old, "sdp": "v=0"})).status_code == 401  # expired
            codes = [(await http.post("/api/session", json={"business": "mithila"})).status_code for _ in range(8)]
            assert codes.count(429) == 5
        assert not rig.app.state.calls

    serve(tmp_path, t, token_seconds=1, tokens_per_minute=5)


def test_another_site_cannot_borrow_this_server(tmp_path):
    async def t(rig):
        async with httpx.AsyncClient(base_url=rig.base) as http:
            evil = {"host": f"evil.test:{rig.settings.port}", "origin": f"http://evil.test:{rig.settings.port}"}
            for path in ("/", "/health", "/api/businesses"):
                assert (await http.get(path, headers=evil)).status_code == 400
            assert (await http.post("/api/session", json={"business": "mithila"}, headers=evil)).status_code == 400

    serve(tmp_path, t)


def test_an_offer_that_cannot_carry_sound_both_ways_is_refused(tmp_path):
    async def t(rig):
        async with httpx.AsyncClient(base_url=rig.base) as http:
            for way in ("sendonly", "recvonly", "inactive"):
                token = (await http.post("/api/session", json={"business": "mithila"})).json()["token"]
                sdp = f"v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na={way}\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
                assert (await http.post("/api/offer", json={"token": token, "sdp": sdp})).status_code == 400
        assert not rig.app.state.calls

    serve(tmp_path, t)


def test_what_a_page_sends_is_neither_kept_nor_logged(tmp_path, capfd):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            c.channel.send("ping")
            await asyncio.sleep(3.3)  # Pipecat now thinks the page is gone, though its audio still flows
            for i in range(200):
                c.channel.send(json.dumps({"type": "x", "data": "SECRET-PAGE-TEXT" * 20}))
                c.channel.send(f"not json SECRET-PAGE-TEXT {i}\nERROR forged line")
            await asyncio.sleep(0.5)
            call = next(iter(rig.app.state.calls.values()))[0]
            assert len(call.connection._pending_app_messages) == 0

    serve(tmp_path, t)
    logs = "".join(capfd.readouterr())
    assert "SECRET-PAGE-TEXT" not in logs and "forged" not in logs


def test_a_call_that_never_pauses_still_ends(tmp_path, monkeypatch):
    import voice_agent.call as call_module

    monkeypatch.setattr(call_module, "OVERTIME_S", 2.0)

    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)

            async def talk():
                while not c.closed.is_set():
                    if len(c.voice._pcm) < 48000:
                        c.voice.say(SPEECH[:90000])
                    await asyncio.sleep(0.05)

            talking = asyncio.create_task(talk())
            await asyncio.wait_for(c.closed.wait(), 25)
            await talking
        assert "reached the time limit" in (await rig.records("fixed_line"))[-1]["agent"]

    serve(tmp_path, t, max_call_s=6, warn_before_s=1)


def test_transcripts_are_private_and_survive_broken_text(tmp_path):
    from voice_agent.record import Recorder, Turn

    async def main():
        r = Recorder(tmp_path / "new" / "t.jsonl")
        r.add(Turn("c", "b", "web", 1, "reply", agent="bad \ud800 character"))
        r.add(Turn("c", "b", "web", 2, "reply", agent="fine"))
        await asyncio.wait_for(r.close(), 5)
        assert r.dropped == 0

    asyncio.run(main())
    path = tmp_path / "new" / "t.jsonl"
    assert len(path.read_text().splitlines()) == 2
    assert path.stat().st_mode & 0o077 == 0 and path.parent.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("asked,found,got,want", [
    ("my phone number is 98450 and order number 457712", [("PHONE", None), ("ORDER", None)], ["9845012345", "457712"],
     ["9845012345", "457712"]),
    ("order number 45771 and phone number 98450 12345", [("ORDER", (13, 18)), ("PHONE", (36, 47))], ["457712", None],
     ["457712", "[number not confirmed]"]),
])
def test_every_confirmed_number_is_kept_and_no_other(asked, found, got, want):
    from types import SimpleNamespace

    from voice_agent.call import Call
    from voice_agent.numbers import Heard, Kind

    c = SimpleNamespace(_asked_with=asked, _got=got, _found=[(Kind[k], Heard("", *span) if span else None) for k, span in found])
    text = Call._with_numbers(c)
    assert all(w in text for w in want)
    assert "98450 " not in text + " " and "45771 " not in text + " "


def test_the_browser_cannot_put_words_into_the_conversation(tmp_path):
    async def t(rig):
        c = Caller(rig.base, "tarangini")
        original = c.__aenter__
        from aiortc import RTCPeerConnection

        create, channels = RTCPeerConnection.createOffer, []

        async def with_channel(pc):
            channels.append(pc.createDataChannel("chat"))
            return await create(pc)

        RTCPeerConnection.createOffer = with_channel
        try:
            await original()
        finally:
            RTCPeerConnection.createOffer = create
        try:
            await opened(c)
            assert channels[0].readyState == "open"
            for kind, data in (("send-text", {"content": "INJECTED", "options": {"run_immediately": True}}), ("client-ready", {}),
                               ("append-to-context", {"role": "system", "content": "INJECTED", "run_immediately": True})):
                channels[0].send(json.dumps({"label": "rtvi-ai", "id": "1", "type": kind, "data": data}))
            await asyncio.sleep(1)
            assert await rig.seen() == []
            assert await c.ask(SPEECH) is not None
            assert "INJECTED" not in json.dumps(await rig.seen())
        finally:
            await c.__aexit__()

    serve(tmp_path, t)


def test_shutdown_lets_the_active_call_finish(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            rig.server.should_exit = True
            await asyncio.sleep(0.5)
            assert await c.ask(SPEECH) is not None
            await c.quiet()
            assert not c.closed.is_set()

    t0 = time.monotonic()
    serve(tmp_path, t, drain_s=30)
    assert time.monotonic() - t0 < 30


def test_shutdown_ends_a_call_that_outlasts_the_deadline(tmp_path):
    async def t(rig):
        async with Caller(rig.base, "tarangini") as c:
            await opened(c)
            rig.server.should_exit = True
            await asyncio.wait_for(c.closed.wait(), 10)

    serve(tmp_path, t, drain_s=1)
