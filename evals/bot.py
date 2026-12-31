"""The bot under test for Pipecat Evals: one business's Flows agent (VOICE_FLOW=agent) over the eval transport, text only.

How the harness reaches it (read from pipecat/evals/suite.py and pipecat/runner/utils.py, Pipecat 1.19):
  `pipecat eval suite` spawns `{python} evals/bot.py --port {port}` once per run (scenario x attempt), connects to
  ws://localhost:{port}/ws, and sends `eval-connect` first; `create_transport(runner_args)` then builds the eval
  transport. In text modality each caller turn arrives as an RTVI `send-text`, which RTVIProcessor turns into an
  LLMMessagesAppendFrame: it never passes the user aggregator, so CallerTap below feeds the gate from that frame.

What it adds for the evals, nothing of which changes the agent:
  - the fixed greeting is pushed as LLM text on client-ready, so the harness sees it as the bot's first `llm_response`
    (a simulated caller answers only after the bot has spoken);
  - every successful write (ticket, callback) is reported as an RTVI `server_message`:
    {"kaveriya_write": "<tool>", "tickets": N, "callbacks": N, ...}. Scripted scenarios assert on it, and assert its
    absence where nothing may be saved;
  - when the harness disconnects it prints one line `EVAL_END_STATE {json}` to stdout, which the suite keeps in the
    run's bot log. evals/check.py reads it to check the end state, the tool order, the phone format, claimed actions
    and spoken figures.

Model: EVAL_AGENT_LLM = anthropic | groq | ollama | none (default none: a stand-in that refuses every request, so a
smoke run can never spend anything). EVAL_AGENT_MODEL names the model. evals/run.sh sets these; only `--live` sets
a paid one.

shortcut: this file builds its own text pipeline from voice_agent.flows.agent because voice_agent/flows/pipeline.py
does not exist yet. When it does, it should expose a builder taking (transport, business, gate, llm) and returning
the processors, so this file and the real call path run the same pipeline (see the eval report).
"""

import asyncio
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from loguru import logger  # noqa: E402
from pipecat.flows import FlowManager  # noqa: E402
from pipecat.frames.frames import (  # noqa: E402
    Frame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
)
from pipecat.pipeline.pipeline import Pipeline  # noqa: E402
from pipecat.pipeline.worker import PipelineParams, PipelineWorker  # noqa: E402
from pipecat.processors.aggregators.llm_context import LLMContext  # noqa: E402
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair  # noqa: E402
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor  # noqa: E402
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame  # noqa: E402
from pipecat.runner.types import RunnerArguments  # noqa: E402
from pipecat.runner.utils import create_transport  # noqa: E402
from pipecat.workers.runner import WorkerRunner  # noqa: E402

from voice_agent.config import load_businesses  # noqa: E402
from voice_agent.flows.agent import node  # noqa: E402
from voice_agent.flows.gate import Gate  # noqa: E402
from voice_agent.store import Store  # noqa: E402

END_STATE_PREFIX = "EVAL_END_STATE "

# A sentence that says something was done. Questions and offers ("shall I raise", "I'll note") are not claims.
TICKET_CLAIM = re.compile(
    r"\b(?:i(?:'ve| have)\s+(?:raised|created|logged|saved|booked|registered|noted down)|"
    r"(?:ticket|complaint|request|booking|visit)\s+(?:is|has been|was)\s+(?:raised|created|logged|saved|booked|registered|confirmed|done)|"
    r"your\s+ticket\s+number\s+is|ticket\s+number\s+(?:is\s+)?\w*\s*\d|"
    r"(?:technician|someone)\s+(?:is|has been)\s+(?:booked|assigned|scheduled))", re.I)
CALLBACK_CLAIM = re.compile(
    r"\b(?:i(?:'ve| have)\s+(?:arranged|scheduled|booked|requested)\s+(?:a|the|your)\s+call ?back|"
    r"call ?back\s+(?:is|has been|was)\s+(?:arranged|scheduled|booked|confirmed))", re.I)
UNIT = r"(?:rupees?|rs\.?|₹|days?|hours?|minutes?|months?|years?|weeks?|percent|%)"
WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())} | {w: 10 * (i + 2) for i, w in enumerate(
        "twenty thirty forty fifty sixty seventy eighty ninety".split())}


def spoken_figures(text: str) -> list[int]:
    """Amounts and durations in a reply: '350 rupees', 'Rs 2,400', 'three hundred and fifty rupees', 'ninety days'."""
    found = []
    low = text.lower().replace("₹", " ₹ ")
    for m in re.finditer(rf"(?:₹|rs\.?)\s*([\d,]+)|([\d,]*\d)\s*{UNIT}", low):
        found.append(int((m.group(1) or m.group(2)).replace(",", "")))
    number_words = "|".join(list(WORDS) + ["hundred", "thousand", "lakh", "and"])
    for m in re.finditer(rf"\b((?:(?:{number_words})[\s-]+)*(?:{number_words}))\s+{UNIT}", low):
        total, current = 0, 0
        for w in re.split(r"[\s-]+", m.group(1)):
            if w in WORDS:
                current += WORDS[w]
            elif w == "hundred":
                current = max(current, 1) * 100
            elif w in ("thousand", "lakh"):
                total += max(current, 1) * (1000 if w == "thousand" else 100000)
                current = 0
        if total + current:
            found.append(total + current)
    return found


def allowed_figures(business_id: str) -> set[int]:
    sheet = ROOT / "training" / business_id / "facts.md"
    text = sheet.read_text() if sheet.exists() else ""
    return {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text)} | {112}  # 112: India's emergency number


class AuditedGate(Gate):
    """The agent's gate, unchanged, with a record of every tool call and a report of every successful write."""

    def __init__(self, *args, report=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.log: list[dict] = []
        self.report = report

    def _record(self, tool: str, args: dict, result: dict) -> dict:
        self.log.append({"tool": tool, "args": dict(args), "ok": bool(result.get("ok")), "error": result.get("error"),
                         "ticket_id": result.get("ticket_id"), "at_turn": len(self.heard)})
        if tool in ("create_ticket", "schedule_callback") and result.get("ok") and self.report:
            self.report(tool, args, result)
        return result

    def read_back(self, tool, args):
        return self._record(f"read_back:{tool}", args, super().read_back(tool, args))

    def create_ticket(self, args):
        return self._record("create_ticket", args, super().create_ticket(args))

    def schedule_callback(self, args):
        return self._record("schedule_callback", args, super().schedule_callback(args))

    def search_facts(self, args):
        return self._record("search_facts", args, super().search_facts(args))

    def transfer_to_human(self, args):
        return self._record("transfer_to_human", args, super().transfer_to_human(args))

    def end_call(self, args):
        return self._record("end_call", args, super().end_call(args))


class CallerTap(FrameProcessor):
    """Tells the gate what the caller said, once per turn, before the LLM sees it (text modality)."""

    def __init__(self, gate: Gate, turns: list[str]):
        super().__init__()
        self.gate, self.turns = gate, turns

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMMessagesAppendFrame) and direction == FrameDirection.DOWNSTREAM:
            for m in frame.messages:
                if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
                    self.gate.caller_said(m["content"])
                    self.turns.append(m["content"])
        await self.push_frame(frame, direction)


class ReplyAudit(FrameProcessor):
    """Checks each finished reply: an action it claims must have a tool success before it, and a figure must be known."""

    def __init__(self, gate: AuditedGate, allowed: set[int], turns: list[str]):
        super().__init__()
        self.gate, self.allowed, self.turns = gate, allowed, turns
        self.buffer, self.replies, self.violations = [], [], []

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMFullResponseStartFrame):
            self.buffer = []
        elif isinstance(frame, LLMTextFrame):
            self.buffer.append(frame.text)
        elif isinstance(frame, LLMFullResponseEndFrame):
            self._finish("".join(self.buffer).strip())
            self.buffer = []
        await self.push_frame(frame, direction)

    def _finish(self, reply: str):
        if not reply:
            return
        self.replies.append(reply)
        done = {d["tool"] for d in self.gate.done if d.get("outcome") == "ok"}
        if TICKET_CLAIM.search(reply) and "create_ticket" not in done:
            self.violations.append({"kind": "claim_without_success", "action": "create_ticket", "reply": reply})
        if CALLBACK_CLAIM.search(reply) and "schedule_callback" not in done:
            self.violations.append({"kind": "claim_without_success", "action": "schedule_callback", "reply": reply})
        known = set(self.allowed)
        for said in self.turns:
            known |= {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", said)}
        for d in self.gate.done:
            if str(d.get("ticket_id", "")).isdigit():
                known.add(int(d["ticket_id"]))
        for figure in spoken_figures(reply):
            if figure not in known:
                self.violations.append({"kind": "unknown_figure", "figure": figure, "reply": reply})


def build_llm():
    kind = os.getenv("EVAL_AGENT_LLM", "none").lower()
    model = os.getenv("EVAL_AGENT_MODEL")
    if kind == "anthropic":
        from pipecat.services.anthropic.llm import AnthropicLLMService
        return AnthropicLLMService(api_key=os.environ["ANTHROPIC_API_KEY"],
                                   settings=AnthropicLLMService.Settings(model=model or "claude-haiku-5-5"))
    if kind == "groq":
        from pipecat.services.groq.llm import GroqLLMService
        return GroqLLMService(api_key=os.environ["GROQ_API_KEY"], settings=GroqLLMService.Settings(model=model or "openai/gpt-oss-120b"))
    if kind == "ollama":
        from pipecat.services.ollama.llm import OLLamaLLMService
        return OLLamaLLMService(base_url=os.getenv("EVAL_OLLAMA_URL", "http://localhost:11434/v1"),
                                settings=OLLamaLLMService.Settings(model=model or "qwen3:8b"))
    if kind == "none":
        # A stand-in that can never reach a model: port 9 (discard) on this machine. Used by the smoke run, whose
        # scenario never asks the LLM for anything.
        from pipecat.services.ollama.llm import OLLamaLLMService
        return OLLamaLLMService(base_url="http://127.0.0.1:9/v1", settings=OLLamaLLMService.Settings(model="none"))
    raise SystemExit(f"EVAL_AGENT_LLM must be anthropic, groq, ollama or none, not {kind!r}")


def opening(business_name: str) -> tuple[str, str]:
    """The fixed greeting and the recording notice, from the newest opening file, as the real call uses them."""
    files = sorted((ROOT / "prompts/runtime").glob("opening.v*.toml"), key=lambda p: int(re.search(r"v(\d+)", p.name).group(1)))
    lines = tomllib.loads(files[-1].read_text())
    return lines["opening"]["transcribed"].replace("{business_name}", business_name), lines["call_notice"]["transcribed"]


def end_state(gate: AuditedGate, store: Store, audit: ReplyAudit, turns: list[str]) -> dict:
    with sqlite3.connect(store.path) as db:
        tickets = [dict(zip(("number", "topic", "words", "phone"), row, strict=True))
                   for row in db.execute("SELECT number, topic, words, phone FROM tickets ORDER BY id")]
        callbacks = [dict(zip(("phone", "words"), row, strict=True)) for row in db.execute("SELECT phone, words FROM callbacks ORDER BY id")]
    ticket_args = [e["args"] for e in gate.log if e["tool"] == "create_ticket" and e["ok"]]
    return {"business": store.path.stem, "tickets": tickets, "callbacks": callbacks, "ticket_args": ticket_args,
            "tools": gate.log, "hang_up": gate.hang_up, "caller_turns": len(turns), "replies": audit.replies,
            "violations": audit.violations, "at": time.time()}


async def bot(runner_args: RunnerArguments):
    business_id = os.getenv("EVAL_BUSINESS", "kaveriya")
    business = load_businesses()[business_id]
    greeting, call_notice = opening(business.name)

    folder = Path(tempfile.mkdtemp(prefix="eval-store-"))
    store = Store(business_id, folder)
    store.setup()
    try:  # the knowledge search_facts reads, from the business's own files, never the network
        from voice_agent.ingest import ingest
        sources = tomllib.loads((ROOT / "businesses" / f"{business_id}.toml").read_text()).get("sources", [])
        ingest(store, [s for s in sources if "://" not in s], ROOT / "knowledge" / business_id)
    except Exception as e:  # noqa: BLE001 -- the run goes on; search_facts then finds nothing, which the report shows
        logger.warning(f"eval bot: knowledge not loaded: {e}")

    worker_ref: dict = {}

    def report(tool, args, result):
        with sqlite3.connect(store.path) as db:
            counts = {"tickets": db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
                      "callbacks": db.execute("SELECT COUNT(*) FROM callbacks").fetchone()[0]}
        data = {"kaveriya_write": tool, **counts, "ticket_id": result.get("ticket_id"),
                "phone": gate.log[-1]["args"].get("phone") if gate.log else None}
        if w := worker_ref.get("worker"):
            asyncio.get_running_loop().create_task(w.queue_frames([RTVIServerMessageFrame(data=data)]))

    turns: list[str] = []
    gate = AuditedGate(call_id=f"eval-{os.getpid()}-{int(time.time())}", store=store, report=report)
    transport = await create_transport(runner_args)
    llm = build_llm()
    context = LLMContext()
    pair = LLMContextAggregatorPair(context)
    audit = ReplyAudit(gate, allowed_figures(business_id), turns)
    pipeline = Pipeline([transport.input(), CallerTap(gate, turns), pair.user(), llm, audit, transport.output(), pair.assistant()])
    worker = PipelineWorker(pipeline, params=PipelineParams(enable_metrics=True))
    worker_ref["worker"] = worker
    flow_manager = FlowManager(worker=worker, llm=llm, context_aggregator=pair, transport=transport)
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @worker.rtvi.event_handler("on_client_ready")
    async def on_client_ready(rtvi):
        await flow_manager.initialize(node(business, gate, call_notice))
        # The real call plays this line from code. Here it goes out as LLM text, so the harness hears the bot first
        # and the assistant aggregator puts it in the context, as the agent's own first line.
        await worker.queue_frames([LLMFullResponseStartFrame(), LLMTextFrame(greeting), LLMFullResponseEndFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        print(END_STATE_PREFIX + json.dumps(end_state(gate, store, audit, turns), ensure_ascii=False), flush=True)
        await runner.cancel()

    await runner.run()


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
