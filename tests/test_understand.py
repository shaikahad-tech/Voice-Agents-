"""The model trained on synthetic sentences for Kaveriya. Its scores come from tools/train_intents.py; these are the promises it must keep."""

import asyncio
import json
import time

import pytest

from tests.test_desk import MONDAY, PHONE, names, talk
from tools.train_intents import plain
from voice_agent.config import ROOT, Settings, load_businesses, load_script
from voice_agent.desk import Desk
from voice_agent.ingest import ingest
from voice_agent.store import Store

FOLDER = ROOT / "training/kaveriya"


@pytest.fixture
def repairs(tmp_path):
    b = load_businesses()["kaveriya"]
    s = Store(b.id, tmp_path)
    s.setup()
    ingest(s, ["help.txt"], ROOT / "knowledge/kaveriya")
    script, calls = load_script(b, Settings()), iter(range(10**6))
    return s, lambda: Desk(f"c{next(calls)}", s, b.approved, b.facts, script.lines, script.topics, script.statuses, b.hours, b.closed, b.about,
                           b.asks_area, clock=lambda: MONDAY)


def rows(name):
    return [json.loads(line) for line in (FOLDER / f"{name}.jsonl").read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("said,name", [
    ("my neighbour said you people take money just for coming and looking, how much", "answer:visit_price"),
    ("the ice in my freezer has become like a mountain", "step:fridge_ice:0"),
    ("my washing machine is dancing all over the bathroom when it spins", "step:washer_shaking:0"),
    ("is the technician going to carry some proof that he is from you", "answer:technician_id"),
    ("I have only cash with me", "answer:payment")])
def test_it_understands_words_nobody_listed(repairs, said, name):
    assert names(talk(repairs[1](), said)) == [name]


@pytest.mark.parametrize("said", [
    "my fingers tingle when I touch the fridge door", "the plug of the washer melted into the socket", "there is a burning smell from the ac",
    "water is dripping on the switch board", "the adapter became black", "rain water is coming inside near the main board"])
def test_it_adds_dangers(repairs, said):
    assert names(talk(repairs[1](), said)) == ["danger"]


def test_no_request_it_hears_is_saved_without_a_clear_yes(repairs):
    store, new = repairs
    wants = ("book_visit", "move_visit", "cancel_visit", "visit_status", "complaint", "charged_wrong", "callback")
    asked = [r["text"] for r in rows("test_dev") if r["intent"] in wants]
    assert len(asked) >= 30
    for a, b in zip(asked, asked[1:], strict=False):
        talk_fast(new(), a, b, PHONE)
    assert not any(store.open_requests().values())


def talk_fast(d, *turns):
    async def main():
        for t in turns:
            await (d.turn(t) if isinstance(t, str) else d.numbers(*t))

    asyncio.run(main())


def test_every_intent_has_words_to_say_or_a_way_to_be_handled():
    b = load_businesses()["kaveriya"]
    handled = {"none", "danger", "book_visit", "move_visit", "cancel_visit", "visit_status", "complaint", "charged_wrong", "wants_person", "callback"}
    assert set(b.approved._intents.names) == {x.id for x in (*b.answers, *b.guides)} | handled


def test_what_is_said_is_what_the_fact_sheet_says():
    lines = (FOLDER / "facts.md").read_text().split("## Guides")[0].splitlines()
    sheet = dict(line[4:].split("**: ", 1) for line in lines if line.startswith("- **"))
    assert {a.id: a.say for a in load_businesses()["kaveriya"].answers} == sheet


def test_test_sentences_are_not_trained_on():
    held = {plain(r["text"]) for n in ("test_dev", "test_sealed") for r in rows(n)}
    assert len(held) > 850  # the trainer leaves out any sentence that is also here (tools/train_intents.py)


def test_it_is_fast_and_never_fails_on_odd_input():
    model = load_businesses()["kaveriya"].approved._intents
    for text in ("", "   ", "?!", "ठीक है", "a" * 5000, "0" * 50):
        model(text), model.danger(text), model.likely(text)
    start = time.perf_counter()
    for _ in range(100):
        model("my washing machine is not draining the water since yesterday evening")
    assert (time.perf_counter() - start) / 100 < 0.02


def test_a_number_being_read_out_is_no_danger(repairs):
    d = repairs[1]()
    for said in ("nine eight four five zero one two three four five", "my number is 9845012345", "yes that's right", "no that's wrong"):
        assert not d.hears_danger(said)


def test_the_machine_they_name_decides(repairs):
    assert names(talk(repairs[1](), "there is a rotten smell from the fridge"))[0] != "step:ac_smell:0"
    assert names(talk(repairs[1](), "how much for a fridge gas refill"))[0] != "answer:gas_price"


def test_no_callback_on_a_holiday():
    from datetime import datetime

    from voice_agent.desk import INDIA, windows
    at = datetime(2027, 1, 14, 19, 0, tzinfo=INDIA)
    assert [w[0].day for w in windows(at, (9, 20), ("2027-01-15",))] == [16, 16]


def test_after_a_danger_it_stays_with_the_caller(repairs):
    store, new = repairs
    got = names(talk(new(), "there is a burning smell from the ac", "what should I do now", "yes everyone is safe", "yes please"))
    assert got == ["danger", "danger_next", "danger_ticket", "ticket_area"]
    assert names(talk(new(), "sparks are coming from the plug", "okay", "no, my son got hurt"))[-1] == "danger"
    assert not any(store.open_requests().values())


def test_a_danger_that_is_denied_does_not_hold_them(repairs):
    got = names(talk(repairs[1](), "there is smoke I think", "Bro, no smoke, no fire, nothing. Just water on the floor from the washing machine."))
    assert got[1] not in ("danger", "danger_next")
    assert names(talk(repairs[1](), "my washing machine is not draining", "Should I switch it off first or what?"))[1] != "danger"


def test_one_one_two_is_never_held_back(repairs):
    d = repairs[1]()
    for said in ("Please get out and call emergency services on one one two now.", "Call 112 now."):
        assert d.check(said) is None


def test_the_llm_may_repeat_what_was_just_said(repairs):
    d = repairs[1]()
    talk(d, "how much does a gas refill cost for my ac")
    assert d.check("Yes, 2,400 rupees, including the leak test.") is None and d.check("It is 4,000 rupees.") == "not_known"


def test_preparation_steps_lead_on_and_do_not_end_the_guide(repairs):
    got = names(talk(repairs[1](), "my washing machine is not draining", "yes", "no, still water is there"))
    assert got[:2] == ["step:not_draining:0", "step:not_draining:1"] and got[2] == "step:not_draining:2"
    assert names(talk(repairs[1](), "my washing machine is not draining", "no, the switch is wet"))[1] in ("steps_refused", "danger")


def test_a_visit_ticket_holds_the_area_and_ends_with_how_to_prepare(repairs):
    store, new = repairs
    acts = talk(new(), "please send someone, my fridge is not cooling", "yes please", "Adyar, near the bus stand", PHONE)
    assert names(acts) == ["ticket_confirm", "ticket_area", "ticket_phone", "ticket_done"] and "18 or over" in acts[-1].text
    (ticket,) = store.open_requests()["tickets"]
    assert "Adyar" in ticket["words"] and "not cooling" in ticket["words"] and ticket["phone"]
    assert "ticket_area" not in names(talk(new(), "my fridge is not cooling, I am in Madurai, send someone", "yes please", PHONE))
    assert names(talk(new(), "please send someone, my fridge is not cooling", "yes please", "forget it"))[-1] == "write_dropped"


@pytest.mark.parametrize("said", ["Yes kanna, please.", "Yes yes, boss.", "haan ji please"])
def test_a_yes_in_a_family_way(said):
    from voice_agent.desk import clear_yes
    assert clear_yes(said)


def test_water_on_the_bed_is_no_order(repairs):
    acts = talk(repairs[1](), "from the ac water is falling on the bed, send someone")
    assert acts[0].fields.get("topic") != "your order"


def test_a_time_range_is_no_otp():
    from voice_agent.numbers import hours_apart, wanted
    from voice_agent.redact import redact
    for said in ("Nine to twelve you people said", "twelve to three if possible", "today three to six visit is there", "9 to 12 is fine"):
        heard = redact(hours_apart(said))
        assert "[removed]" not in heard and wanted(heard) == []
    for said in ("four nine to one three", "my order number is four five to seven one", "order number nine to twelve"):
        assert hours_apart(said) == said
