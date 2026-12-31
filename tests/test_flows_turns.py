"""Turn-taking for the Flows pipeline, driven through Pipecat's own UserTurnController with frames. No audio models: a fake analyzer
stands in for Smart Turn, so what is tested is the strategies' logic, not real speech (that is the number gate's job)."""

import asyncio
import time
from types import SimpleNamespace

from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer, BaseTurnParams, EndOfTurnState
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    FunctionCallFromLLM,
    FunctionCallResultFrame,
    FunctionCallsStartedFrame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.turns.user_mute import FunctionCallUserMuteStrategy
from pipecat.turns.user_turn_controller import UserTurnController
from pipecat.utils.asyncio.task_manager import TaskManager

from voice_agent.flows.turns import (
    BargeInStartStrategy,
    Capture,
    CaptureStopStrategy,
    asks_for,
    digits_in,
    is_backchannel,
    turn_settings,
    turn_strategies,
)


class FakeTurn(BaseTurnAnalyzer):
    """Smart Turn's interface, with a verdict set by the test."""

    def __init__(self, complete=True):
        super().__init__()
        self.verdict = EndOfTurnState.COMPLETE if complete else EndOfTurnState.INCOMPLETE

    @property
    def speech_triggered(self):
        return False

    @property
    def params(self):
        return BaseTurnParams()

    def append_audio(self, buffer, is_speech):
        return EndOfTurnState.INCOMPLETE

    async def analyze_end_of_turn(self):
        return self.verdict, None

    def clear(self):
        pass


class Harness:
    def __init__(self, capture=None, analyzer=None, grace_s=0.05):
        self.capture = capture or Capture()
        self.strategies = turn_strategies(self.capture, analyzer or FakeTurn())
        for s in self.strategies.start:
            if isinstance(s, BargeInStartStrategy):
                s._grace_s = grace_s  # the real 1.0 s is tested on its own below
        self.controller = UserTurnController(user_turn_strategies=self.strategies)
        self.started = self.stopped = self.resets = 0

        @self.controller.event_handler("on_user_turn_started")
        async def _started(*_):
            self.started += 1

        @self.controller.event_handler("on_user_turn_stopped")
        async def _stopped(*_):
            self.stopped += 1

        @self.controller.event_handler("on_reset_aggregation")
        async def _reset(*_):
            self.resets += 1

    async def __aenter__(self):
        await self.controller.setup(SimpleNamespace(task_manager=TaskManager(), audio_in_sample_rate=16000))
        return self

    async def __aexit__(self, *_):
        await self.controller.cleanup()

    async def send(self, *frames):
        for f in frames:
            await self.controller.process_frame(f)

    async def say(self, text, pause=0.0):
        """One stretch of speech: VAD start, its final transcript, VAD stop."""
        await self.send(VADUserStartedSpeakingFrame(), TranscriptionFrame(text, "caller", "", finalized=True), VADUserStoppedSpeakingFrame())
        if pause:
            await asyncio.sleep(pause)


def final(text):
    return TranscriptionFrame(text, "caller", "", finalized=True)


def interim(text):
    return InterimTranscriptionFrame(text, "caller", "")


def run(coro):
    asyncio.run(coro)


# --- start ------------------------------------------------------------------------------------------------------------------------


def test_backchannels_while_the_agent_speaks_start_no_turn_and_are_dropped():
    async def main():
        async with Harness() as h:
            await h.send(BotStartedSpeakingFrame())
            await asyncio.sleep(0.1)
            for text in ("haan", "haan ji", "okay okay", "hmm", "uh-huh", "achha", "yes", "right"):
                await h.send(VADUserStartedSpeakingFrame(), interim(text), final(text), VADUserStoppedSpeakingFrame())
            assert h.started == 0
            assert h.resets >= 8  # each one is taken out of the aggregation, so the LLM never sees it

    run(main())


def test_a_real_interruption_starts_a_turn():
    async def main():
        async with Harness() as h:
            await h.send(BotStartedSpeakingFrame())
            await asyncio.sleep(0.1)
            await h.send(VADUserStartedSpeakingFrame(), interim("wait"), interim("wait, that's wrong"))
            assert h.started == 1

    run(main())


def test_a_lone_no_or_wait_interrupts():
    async def main():
        for word in ("no", "wait"):
            async with Harness() as h:
                await h.send(BotStartedSpeakingFrame())
                await asyncio.sleep(0.1)
                await h.send(VADUserStartedSpeakingFrame(), interim(word))
                assert h.started == 1, word

    run(main())


def test_nothing_interrupts_in_the_first_second_of_an_agent_utterance():
    async def main():
        async with Harness(grace_s=1.0) as h:
            await h.send(BotStartedSpeakingFrame(), VADUserStartedSpeakingFrame(), interim("wait, that's wrong"))
            assert h.started == 0
            await asyncio.sleep(1.05)
            await h.send(interim("wait, that's wrong, it's my order number"))
            assert h.started == 1

    run(main())


def test_while_the_agent_is_quiet_speech_and_a_lone_yes_start_a_turn():
    async def main():
        async with Harness() as h:
            await h.send(VADUserStartedSpeakingFrame())
            assert h.started == 1
        async with Harness() as h:
            await h.send(BotStartedSpeakingFrame(), BotStoppedSpeakingFrame(), final("yes"))
            assert h.started == 1

    run(main())


def test_the_caller_is_muted_while_a_tool_runs():
    async def main():
        mute = turn_settings(Capture(), FakeTurn())["user_mute_strategies"]
        assert any(isinstance(m, FunctionCallUserMuteStrategy) for m in mute)
        m = next(m for m in mute if isinstance(m, FunctionCallUserMuteStrategy))
        call = FunctionCallFromLLM(function_name="lookup_order", tool_call_id="t1", arguments={}, context=None)
        assert await m.process_frame(FunctionCallsStartedFrame(function_calls=[call]))
        assert not await m.process_frame(FunctionCallResultFrame(function_name="lookup_order", tool_call_id="t1", arguments={}, result={}))

    run(main())


def test_settings_keep_the_five_second_backstop():
    assert turn_settings(Capture(), FakeTurn())["user_turn_stop_timeout"] == 5.0


# --- stop -------------------------------------------------------------------------------------------------------------------------


def test_outside_capture_a_normal_sentence_ends_normally():
    async def main():
        async with Harness() as h:
            await h.say("my mixer is making a humming noise and does not spin")
            assert h.started == 1 and h.stopped == 1

    run(main())


def test_capture_holds_a_partial_number_through_a_pause():
    async def main():
        capture = Capture()
        capture.expect("phone")
        async with Harness(capture) as h:
            await h.say("nine eight four five", pause=1.5)
            assert h.stopped == 0  # Smart Turn said complete; capture mode overrules it
            await h.say("zero one two three four five")
            assert h.stopped == 1  # ten digits: at once, no waiting for silence
            assert capture.draft == "9845012345" and capture.number == "9845012345"
            assert not capture.active  # a whole number turns capture off; the next turn is the yes or no

    run(main())


def test_ten_digits_end_the_turn_at_once():
    async def main():
        capture = Capture()
        capture.expect("phone")
        async with Harness(capture, FakeTurn(complete=False)) as h:
            t = time.monotonic()
            await h.say("nine eight four five zero one two three four five")
            assert h.stopped == 1 and time.monotonic() - t < 0.5

    run(main())


def test_a_partial_number_ends_after_the_longest_silence_and_stays_a_draft():
    async def main():
        capture = Capture()
        capture.expect("phone")
        async with Harness(capture) as h:
            await h.say("nine eight four five", pause=2.0)
            assert h.stopped == 0
            await asyncio.sleep(0.6)
            assert h.stopped == 1  # 2.4 s of quiet
            assert capture.active and capture.draft == "9845"
            capture.follow("Sorry, could you tell me the rest of your mobile number?")  # a retry keeps the draft
            assert capture.draft == "9845"
            await h.say("zero one two three four five")
            assert h.stopped == 2 and capture.number == "9845012345"

    run(main())


def test_a_leading_zero_or_91_waits_for_the_extra_digits():
    async def main():
        capture = Capture()
        capture.expect("phone")
        async with Harness(capture) as h:
            await h.say("zero nine eight four five zero one two three four")  # ten digits, but a leading 0 needs eleven
            await asyncio.sleep(0.2)
            assert h.stopped == 0
            await h.say("five")
            assert h.stopped == 1 and capture.number == "9845012345"

    run(main())


def test_thats_it_ends_the_turn_and_a_pincode_ends_at_six():
    async def main():
        capture = Capture()
        capture.expect("order")
        async with Harness(capture) as h:
            await h.say("four four seven one, that's it")
            assert h.stopped == 1
        capture.expect("pincode")
        async with Harness(capture) as h:
            await h.say("six zero zero zero four two")
            assert h.stopped == 1 and capture.number == "600042"

    run(main())


def test_no_digits_in_capture_ends_after_the_shortest_silence():
    async def main():
        capture = Capture()
        capture.expect("phone")
        async with Harness(capture) as h:
            await h.say("why do you need my number", pause=0.5)
            assert h.stopped == 0
            await asyncio.sleep(0.7)
            assert h.stopped == 1

    run(main())


# --- detector and helpers ---------------------------------------------------------------------------------------------------------


def test_the_detector_knows_when_a_number_was_asked_for():
    assert asks_for("What's the best number to reach you?") == "phone"
    assert asks_for("Thanks. Could you share your mobile number, please?") == "phone"
    assert asks_for("And your pincode?") == "pincode"
    assert asks_for("May I have your order number?") == "order"
    for text in ("I have 98450 12345, is that right?", "Your technician will call tomorrow.", "Is there anything else?",
                 "Shall I book the visit for tomorrow morning?"):
        assert asks_for(text) is None, text


def test_helpers():
    assert is_backchannel("Haan ji.") and is_backchannel("okay, okay") and not is_backchannel("okay wait") and not is_backchannel("")
    assert digits_in("nine eight, uh, four five") == "9845"
    assert digits_in("double nine eight") == "998"
    assert isinstance(turn_strategies(Capture(), FakeTurn()).stop[0], CaptureStopStrategy)
