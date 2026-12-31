"""One business's agent as a Pipecat Flows node: the system prompt, and tools that act only through the gate.

It starts as one node with all its tools, as LiveKit, Retell and Vapi advise ("start with a single agent and a small set of tools").
Split it into nodes only where an eval shows the single prompt failing (REBUILD_PROMPT.md 5.1).
"""

from pathlib import Path

from pipecat.flows import NO_RESPONSE, FlowsFunctionSchema, NodeConfig

from voice_agent.config import ROOT, Business
from voice_agent.flows.gate import Gate

PROMPT = (Path(__file__).parent / "prompt.md").read_text()
STR = {"type": "string"}


def facts(business: Business) -> str:
    sheet = ROOT / "training" / business.id / "facts.md"
    return sheet.read_text().strip() if sheet.exists() else business.facts.strip()


def system_prompt(business: Business, call_notice: str) -> str:
    """Stable for a business, so it is cached: what changes during a call goes in messages, never here."""
    return (PROMPT.replace("{business_name}", business.name).replace("{about}", business.about.strip())
            .replace("{call_notice}", call_notice).replace("{facts}", facts(business)))


def _fn(name, description, properties, required, work):
    async def handler(args, flow_manager):
        return work(args)
    return FlowsFunctionSchema(name=name, description=description, properties=properties, required=required, handler=handler)


def tools(gate: Gate) -> list[FlowsFunctionSchema]:
    ticket = {
        "name": STR, "phone": {"type": "string", "description": "10 digits only, e.g. 9876543210"},
        "appliance_or_service": {"type": "string", "description": "what needs help, in the caller's word: mixer, fridge, AC"},
        "brand": STR, "issue": {"type": "string", "description": "the problem in one sentence, in the caller's words"},
        "address": {"type": "string", "description": "area and city, as the caller said it"},
        "preferred_time": {"type": "string", "description": "only if the caller asked for one; it is a wish, never a promise"}}
    need = ["phone", "appliance_or_service", "issue", "address"]
    callback = {"phone": {"type": "string", "description": "10 digits only"}, "reason": STR, "when": STR}

    async def wait(args, flow_manager):
        return {"ok": True}, NO_RESPONSE

    return [
        _fn("read_back_ticket", "Hold the ticket details before saving. Then read them back to the caller as one question.", ticket, need,
            lambda a: gate.read_back("create_ticket", a)),
        _fn("create_ticket", "Save a repair ticket, only after the caller said a clear yes to the read-back of exactly these details. "
            "Returns ticket_id.", ticket, need, gate.create_ticket),
        _fn("read_back_callback", "Hold a callback request. Then read it back to the caller as one question.", callback, ["phone", "reason"],
            lambda a: gate.read_back("schedule_callback", a)),
        _fn("schedule_callback", "Ask the business to call the caller back, only after a clear yes to the read-back.", callback, ["phone", "reason"],
            gate.schedule_callback),
        _fn("search_facts", "Look up prices, timings, areas or policies of the business when FACTS do not have them.", {"query": STR}, ["query"],
            gate.search_facts),
        _fn("transfer_to_human", "The caller wants a person, or you could not help twice.", {"reason": STR, "summary": STR}, ["reason", "summary"],
            gate.transfer_to_human),
        _fn("end_call", "The caller has nothing else, or said goodbye. Ends the call after one goodbye.",
            {"outcome": {"type": "string", "enum": ["resolved", "ticket_created", "callback", "no_action", "emergency_redirect"]}}, ["outcome"],
            gate.end_call),
        FlowsFunctionSchema(name="wait_for_caller", description="The caller said 'one second' or is talking to someone else. Say nothing.",
                            properties={}, required=[], handler=wait),
    ]


def node(business: Business, gate: Gate, call_notice: str) -> NodeConfig:
    return {
        "name": "call",
        "role_message": system_prompt(business, call_notice),
        "task_messages": [{"role": "developer", "content": "The call has started and the caller has heard the greeting. Help them."}],
        "functions": tools(gate),
        "respond_immediately": False,  # the fixed greeting is played by code, then the caller speaks first
    }
