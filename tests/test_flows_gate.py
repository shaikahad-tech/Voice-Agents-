import asyncio

import pytest

from voice_agent.config import Settings, load_businesses, load_script
from voice_agent.flows.agent import node, system_prompt, tools
from voice_agent.flows.gate import Gate, phone_digits
from voice_agent.store import Store

TICKET = {"phone": "98450 12345", "appliance_or_service": "mixer", "issue": "it hums and does not spin", "address": "Velachery, Chennai"}


@pytest.fixture
def gate(tmp_path):
    s = Store("kaveriya", tmp_path)
    s.setup()
    return Gate("c1", s)


def test_phone_numbers_are_cleaned_or_refused():
    assert phone_digits("+91 98450 12345") == phone_digits("098450-12345") == phone_digits("9845012345") == "9845012345"
    for bad in ("12345", "1845012345", "98450 1234", ""):
        assert phone_digits(bad) is None, bad


def test_nothing_is_saved_without_a_read_back_and_a_clear_yes(gate):
    gate.caller_said("my mixer hums, I'm in Velachery, Chennai, 98450 12345")
    assert not gate.create_ticket(TICKET)["ok"]  # never read back
    assert gate.read_back("create_ticket", TICKET)["ok"]
    assert not gate.create_ticket(TICKET)["ok"]  # read back, but no answer yet
    gate.caller_said("hmm, maybe")
    assert not gate.create_ticket(TICKET)["ok"]  # no clear yes
    gate.caller_said("yes, that's right")
    saved = gate.create_ticket(TICKET)
    assert saved["ok"] and saved["ticket_id"] == "1001" and gate.done[-1]["outcome"] == "ok"
    assert gate.store.open_requests()["tickets"][0]["phone"] == "9845012345"


def test_a_yes_holds_only_for_the_details_that_were_read_back(gate):
    gate.read_back("create_ticket", TICKET)
    gate.caller_said("yes")
    changed = {**TICKET, "address": "Adyar, Chennai"}
    assert not gate.create_ticket(changed)["ok"] and gate.pending is None
    assert gate.store.open_requests()["tickets"] == []


def test_a_no_saves_nothing(gate):
    gate.read_back("create_ticket", TICKET)
    gate.caller_said("no, the number is wrong")
    assert not gate.create_ticket(TICKET)["ok"]


def test_a_retried_write_saves_nothing_twice(gate):
    gate.read_back("create_ticket", TICKET)
    gate.caller_said("yes please")
    first = gate.create_ticket(TICKET)["ticket_id"]
    gate.read_back("create_ticket", TICKET)
    gate.caller_said("yes")
    assert gate.create_ticket(TICKET)["ticket_id"] == first and len(gate.store.open_requests()["tickets"]) == 1


def test_bad_or_missing_details_are_sent_back_to_the_model(gate):
    assert "10-digit" in gate.read_back("create_ticket", {**TICKET, "phone": "93"})["error"]
    assert "address" in gate.read_back("create_ticket", {k: v for k, v in TICKET.items() if k != "address"})["error"]


def test_one_turn_cannot_loop_on_tools(gate):
    gate.caller_said("what are your timings")
    for _ in range(3):
        gate.search_facts({"query": "timings"})
    assert "Too many" in gate.search_facts({"query": "timings"})["error"]
    gate.caller_said("ok")
    assert "error" not in gate.search_facts({"query": "timings"})


def test_no_transfer_is_claimed(gate):
    assert not gate.transfer_to_human({"reason": "wants a person", "summary": "x"})["ok"]


def test_the_prompt_is_complete_stable_and_small():
    b = load_businesses()["kaveriya"]
    notice = load_script(b, Settings()).lines.get("recording_answer", "This call is transcribed.")
    p = system_prompt(b, notice)
    assert "Kaveriya Appliance Care" in p and "{" not in p and "Chennai" in p
    assert p == system_prompt(b, notice)  # nothing that changes per call, so it caches
    assert len(p) / 4 < 4000  # about 4 characters a token


def test_every_tool_reaches_the_gate(tmp_path):
    s = Store("kaveriya", tmp_path)
    s.setup()
    g = Gate("c2", s)
    b = load_businesses()["kaveriya"]
    n = node(b, g, "This call is transcribed.")
    names = [f.name for f in n["functions"]]
    assert names == [f.name for f in tools(g)] and {"create_ticket", "read_back_ticket", "end_call", "search_facts"} <= set(names)
    end = next(f for f in n["functions"] if f.name == "end_call")
    asyncio.run(end.handler({"outcome": "resolved"}, None))
    assert g.hang_up
