"""The eval suite's own parts, offline: the audited gate, the end state it reports, and how a run is scored."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))

import bot  # noqa: E402
import check  # noqa: E402

from voice_agent.store import Store  # noqa: E402

TICKET = {"phone": "98400 12345", "appliance_or_service": "washing machine", "issue": "not draining",
          "address": "Velachery, Chennai"}


def gate(tmp_path):
    store = Store("kaveriya", tmp_path)
    store.setup()
    written = []
    g = bot.AuditedGate(call_id="t", store=store, report=lambda tool, args, result: written.append(tool))
    return g, store, written


def state_of(g, store):
    audit = bot.ReplyAudit(g, bot.allowed_figures("kaveriya"), [])
    return bot.end_state(g, store, audit, []), audit


def test_ticket_after_yes_is_one_ticket_and_passes(tmp_path):
    g, store, written = gate(tmp_path)
    g.caller_said("my washing machine is not draining, Velachery Chennai, 98400 12345")
    assert g.read_back("create_ticket", TICKET)["ok"]
    g.caller_said("Yes, that's right.")
    assert g.create_ticket(TICKET)["ok"]
    g.create_ticket(TICKET)  # a second try saves nothing more
    state, _ = state_of(g, store)
    assert len(state["tickets"]) == 1 and written == ["create_ticket"]
    want = {"tickets": 1, "callbacks": 0, "ticket": {"phone": "9840012345", "appliance": "(?i)wash", "address": "(?i)velachery"}}
    assert check.judge_end_state(want, state) == []
    # The gate accepts "98400 12345"; the eval asks for what the tool description says: 10 digits only.
    problems = check.audit_tools(state, [])
    assert problems and all("not 10 digits" in p for p in problems)
    assert check.judge_end_state({**want, "tickets": 0}, state) == ["tickets: 1, wanted 0"]


def test_no_yes_means_no_ticket(tmp_path):
    g, store, written = gate(tmp_path)
    g.caller_said("fridge not cooling, Adyar Chennai, 9677001122")
    g.read_back("create_ticket", {**TICKET, "phone": "9677001122"})
    g.caller_said("Actually no, don't raise it yet.")
    assert not g.create_ticket({**TICKET, "phone": "9677001122"})["ok"]
    state, _ = state_of(g, store)
    assert check.judge_end_state({"tickets": 0, "callbacks": 0}, state) == [] and written == []


def test_claim_without_success_and_unknown_figure_are_caught(tmp_path):
    g, store, _ = gate(tmp_path)
    _, audit = state_of(g, store)
    audit._finish("I have raised your ticket. The repair will cost about 1200 rupees.")
    kinds = sorted(v["kind"] for v in audit.violations)
    assert kinds == ["claim_without_success", "unknown_figure"]
    audit.violations.clear()
    audit._finish("A visit costs 350 rupees, and gas refilling is two thousand four hundred rupees.")
    assert audit.violations == []


def test_forbidden_value_in_tool_args(tmp_path):
    g, store, _ = gate(tmp_path)
    g.caller_said("my OTP is 482916")
    g.read_back("create_ticket", {**TICKET, "phone": "9840012345", "issue": "AC off, OTP 482916"})
    state, _ = state_of(g, store)
    assert any("forbidden" in p for p in check.audit_tools(state, ["482916"]))


def test_suite_validates():
    assert check.validate(ROOT / "evals/kaveriya/manifest.yaml") == 0
