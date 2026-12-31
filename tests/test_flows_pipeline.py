"""The agent call path, with a scripted LLM and silent speech: no network, no key, no model loaded."""

import asyncio
import uuid

import pytest
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    EndFrame,
    Frame,
    FunctionCallFromLLM,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    LLMTextFrame,
    OutputAudioRawFrame,
    TTSAudioRawFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.llm_service import LLMService
from pipecat.services.settings import LLMSettings, TTSSettings
from pipecat.services.tts_service import TTSService
from pipecat.turns.user_start import ExternalUserTurnStartStrategy
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from voice_agent.config import ConfigError, Settings, load_businesses, load_script
from voice_agent.flows.gate import Gate
from voice_agent.flows.pipeline import AgentCall, LlmMark, Tail, TurnIn
from voice_agent.speech.pool import OUT_RATE
from voice_agent.store import Store

SILENCE = b"\0\0" * int(OUT_RATE * 0.05)


class ScriptedLLM(LLMService):
    """Answers each context with the next (text, tool call) in its script, and notes what the gate had seen by then."""

    def __init__(self, script, gate):
        super().__init__(settings=LLMSettings(model="scripted"))
        self._script, self._gate, self.seen = list(script), gate, []

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if not isinstance(frame, LLMContextFrame):
            await self.push_frame(frame, direction)
            return
        self.seen.append((list(self._gate.heard), frame.context.get_messages()[-1]))
        text, tool = self._script.pop(0) if self._script else ("", None)
        await self.push_frame(LLMFullResponseStartFrame())
        if text:
            await self.push_frame(LLMTextFrame(text))
        if tool:
            await self.run_function_calls([FunctionCallFromLLM(function_name=tool[0], tool_call_id=uuid.uuid4().hex, arguments=tool[1],
                                                               context=frame.context)])
        await self.push_frame(LLMFullResponseEndFrame())


class SilentTTS(TTSService):
    def __init__(self):
        super().__init__(push_start_frame=True, push_stop_frames=True, sample_rate=OUT_RATE,
                         settings=TTSSettings(model="x", voice="x", language=None))

    async def run_tts(self, text, context_id):
        yield TTSAudioRawFrame(SILENCE, OUT_RATE, 1, context_id=context_id)


class Speaker(FrameProcessor):
    """Stands in for the output transport: says when the bot starts and stops making sound, and keeps the order of sound and end."""

    def __init__(self):
        super().__init__()
        self.events, self._quiet = [], None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, OutputAudioRawFrame) and direction is FrameDirection.DOWNSTREAM:
            self.events.append("sound")
            if self._quiet is None:
                await self.push_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
            else:
                await self.cancel_task(self._quiet)
            self._quiet = self.create_task(self._stop(), "quiet")
        elif isinstance(frame, EndFrame):
            self.events.append("end")
        await self.push_frame(frame, direction)

    async def cleanup(self):
        if self._quiet:
            await self.cancel_task(self._quiet)
        await super().cleanup()

    async def _stop(self):
        await asyncio.sleep(0.1)
        self._quiet = None
        await self.push_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)


class Through(FrameProcessor):
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)


class Transport:
    def __init__(self):
        self._in, self._out, self.handlers = Through(), Speaker(), {}

    def input(self):
        return self._in

    def output(self):
        return self._out

    def event_handler(self, name):
        def add(fn):
            self.handlers[name] = fn
            return fn
        return add


class Records:
    def __init__(self):
        self.turns = []

    def add(self, turn):
        self.turns.append(turn)


def make_call(tmp_path, script):
    store = Store("kaveriya", tmp_path)
    store.setup()
    gate = Gate("c1", store)
    b = load_businesses()["kaveriya"]
    s = load_script(b, Settings())
    audio = {"opening": SILENCE, "llm_failed": SILENCE, "time_up": SILENCE}
    llm = ScriptedLLM(script, gate)
    turns = UserTurnStrategies(start=[ExternalUserTurnStartStrategy()], stop=[ExternalUserTurnStopStrategy()])
    call = AgentCall("c1", "web", b, s, audio, Settings(), None, Records(), gate, llm=llm, stt=Through(), tts=SilentTTS(),
                     pre_guards=[], post_guards=[], user_params={"user_turn_strategies": turns, "user_mute_strategies": []})
    return call, gate, llm


async def started(call, transport):
    await call.build(transport)
    up = asyncio.Event()

    @call.worker.event_handler("on_pipeline_started")
    async def _(_w, _f):
        up.set()

    task = asyncio.create_task(call.run(transport))
    await asyncio.wait_for(up.wait(), 5)
    await call.connected()
    return task


async def until(test, seconds=5.0):
    async with asyncio.timeout(seconds):
        while not test():
            await asyncio.sleep(0.02)


async def caller(call, text):
    await call.worker.queue_frame(LLMMessagesAppendFrame([{"role": "user", "content": text}], run_llm=True))


def test_the_pipeline_builds_in_order(tmp_path):
    call, _, llm = make_call(tmp_path, [])

    async def go():
        await call.build(Transport())
        return [type(p) for p in call.pipeline.processors]

    kinds = asyncio.run(go())
    order = [kinds.index(k) for k in (TurnIn, ScriptedLLM, LlmMark, SilentTTS, Tail)]
    assert order == sorted(order)


def test_a_caller_turn_reaches_the_gate_before_the_llm(tmp_path):
    call, gate, llm = make_call(tmp_path, [("A humming mixer before guests arrive is a worry. Where are you?", None)])

    async def go():
        t = Transport()
        task = await started(call, t)
        await until(lambda: any(r.kind == "opening" for r in call._recorder.turns))
        await caller(call, "my mixer hums and my card pin is 4321")
        await until(lambda: llm.seen and "sound" in t._out.events[1:])
        await call.cancel()
        await task

    asyncio.run(go())
    heard, last = llm.seen[0]
    assert len(heard) == 1 and last == {"role": "user", "content": heard[0]}
    assert "4321" not in heard[0] and "mixer" in heard[0]  # redacted before the gate and the LLM
    kinds = [r.kind for r in call._recorder.turns]
    assert kinds == ["opening", "reply", "call_end"]
    reply = call._recorder.turns[1]
    assert reply.simulated and reply.model == "stand-in" and "4321" not in reply.caller and "Where are you" in reply.agent


def test_end_call_hangs_up_after_the_goodbye(tmp_path):
    call, gate, llm = make_call(tmp_path, [("", ("end_call", {"outcome": "resolved"})), ("Thanks for calling, goodbye.", None)])

    async def go():
        t = Transport()
        task = await started(call, t)
        await until(lambda: any(r.kind == "opening" for r in call._recorder.turns))
        await caller(call, "no that's all, bye")
        await asyncio.wait_for(task, 10)  # the call ends by itself
        return t._out.events

    events = asyncio.run(go())
    assert gate.hang_up and len(llm.seen) == 2  # the tool's result ran the LLM once more, for the goodbye
    assert events[-1] == "end" and events.count("sound") >= 2  # the opening, then the goodbye, then the end
    assert "goodbye" in call._recorder.turns[-2].agent


def test_the_agent_flow_refuses_to_start_without_a_credential(tmp_path):
    with pytest.raises(ConfigError, match="Anthropic"):
        Settings.from_env({"VOICE_FLOW": "agent", "ANTHROPIC_CONFIG_DIR": str(tmp_path)})
    with pytest.raises(ConfigError, match="VOICE_FLOW"):
        Settings.from_env({"VOICE_FLOW": "llm"})
    s = Settings.from_env({"VOICE_FLOW": "agent", "ANTHROPIC_API_KEY": "not-a-real-key", "VOICE_AGENT_MODEL": "claude-sonnet-5-6"})
    assert s.flow == "agent" and s.agent_model == "claude-sonnet-5-6"
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "default.json").write_text("{}")
    assert Settings.from_env({"VOICE_FLOW": "agent", "ANTHROPIC_CONFIG_DIR": str(tmp_path)}).flow == "agent"
    d = Settings.from_env({})
    assert d.flow == "desk" and d.agent_model == "claude-haiku-5-5"


def test_a_number_asked_for_turns_capture_on_and_its_draft_reaches_the_llm(tmp_path):
    call, gate, llm = make_call(tmp_path, [("Sure. What's your phone number?", None), ("Thanks.", None)])

    async def go():
        task = await started(call, Transport())
        await until(lambda: any(r.kind == "opening" for r in call._recorder.turns))
        await caller(call, "please log a mixer repair")
        await until(lambda: call.capture.active)
        assert call.capture.kind == "phone"
        call.capture.draft = "9845012345"  # what the stop strategy collected across the caller's pauses
        await caller(call, "12345")
        await until(lambda: len(llm.seen) == 2)
        context = list(call.context.get_messages())
        await call.cancel()
        await task
        return context

    context = asyncio.run(go())
    assert not call.capture.active  # "Thanks." asks for nothing
    notes = [m for m in context if m.get("role") == "developer" and "Digits heard so far" in str(m.get("content"))]
    assert len(notes) == 1 and "9845012345" in notes[0]["content"]
    assert all("9845012345" not in r.caller for r in call._recorder.turns)  # the draft never goes into a record
