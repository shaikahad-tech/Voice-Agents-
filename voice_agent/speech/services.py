"""Pipecat speech services over the shared worker pool. They hold no model and know no engine."""

import re
import time
from collections.abc import AsyncGenerator, AsyncIterator

from pipecat.frames.frames import (
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    UserMuteStartedFrame,
    UserMuteStoppedFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.utils.text.base_text_aggregator import Aggregation, BaseTextAggregator, TextType
from pipecat.utils.time import time_now_iso8601

from voice_agent.speech.pool import FINISH_S, OUT_RATE, SpeechLost, SpeechPool, SttStream, TurnText
from voice_agent.speech.sound import Level

# What the transcript frame carries. Pipecat ends a turn only once it has text, so every pause must send some; the words
# themselves go to on_text, because each pause gives the whole turn so far and Pipecat would join the versions together.
HEARD = "\ue000"  # private use: no speech engine can produce it


class PoolSTT(STTService):
    """Keeps the caller's turn so far in `turn`. on_text() is called each time it grows."""

    def __init__(self, stream: SttStream, on_text):
        super().__init__(ttfs_p99_latency=FINISH_S, settings=STTSettings(model="pool", language=None))
        self._stream, self._on_text, self._deaf, self.turn = stream, on_text, False, TurnText()
        self.ended_at = 0.0  # when the caller last fell quiet

    @property
    def hears_speech(self) -> bool:
        """True while the caller is speaking. Unlike the call's own copy, it stays right while the call waits for the rest of a number."""
        return self._user_speaking

    def next_turn(self):
        self._stream.next_turn()
        self.turn = TurnText()  # a new object: a read that is still under way adds to the old one

    async def read(self, final=False):
        turn = self.turn
        try:
            turn.add(await self._stream.so_far(), final)
        except SpeechLost:
            turn.add(None)
        self._on_text()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, UserMuteStartedFrame):
            self._deaf = True
            self.next_turn()
        elif isinstance(frame, UserMuteStoppedFrame):
            self._deaf = False
        await super().process_frame(frame, direction)

    async def process_audio_frame(self, frame: InputAudioRawFrame, direction: FrameDirection):
        if not self._deaf:  # what the caller says over the agent is not part of their next turn
            await super().process_audio_frame(frame, direction)

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        self._stream.feed(audio)
        yield None

    async def _handle_vad_user_started_speaking(self, frame):
        await super()._handle_vad_user_started_speaking(frame)
        if not self._deaf:
            self._stream.speech_started()

    async def _handle_vad_user_stopped_speaking(self, frame: VADUserStoppedSpeakingFrame):
        await super()._handle_vad_user_stopped_speaking(frame)
        self.ended_at = time.monotonic() - frame.stop_secs
        if not self._deaf:
            self.create_task(self._read(), "stt-read")  # audio keeps flowing while the last chunk is flushed

    async def _read(self):
        await self.read()
        if not self._user_speaking:  # if they went on, this is only part of it and must not end the turn
            self.request_finalize()
            self.confirm_finalize()
        await self.push_frame(TranscriptionFrame(HEARD, self._user_id, time_now_iso8601()))


class PoolTTS(TTSService):
    def __init__(self, pool: SpeechPool, on_wait, said=str):
        """said(text): the text as the voice must read it."""
        super().__init__(push_start_frame=True, push_stop_frames=True, sample_rate=OUT_RATE,
                         settings=TTSSettings(model="pool", voice="pool", language=None))
        self._pool, self._on_wait, self._said, self._level = pool, on_wait, said, Level()

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        timing = {}
        try:
            async for pcm in self._pool.speak(self._said(text), timing):
                yield TTSAudioRawFrame(self._level.add(pcm), OUT_RATE, 1, context_id=context_id)
        except SpeechLost as e:
            yield ErrorFrame(error=f"speech lost: {e}")
        finally:
            self._on_wait(timing.get("wait_s", 0.0))


NUMBER = r"(?:\d[\d ]*|zero|one|two|three|four|five|six|seven|eight|nine|double|triple)"
BREAK = re.compile(r"[,;:.!?]+(?=\s)")
IN_NUMBER = re.compile(rf"\b{NUMBER}$", re.I), re.compile(rf"^\s*{NUMBER}\b", re.I)


class Clauses(BaseTextAggregator):
    """Releases text sentence by sentence, once there are 20 characters, so speech starts before the reply is finished.

    It splits at the end of a sentence, and at a comma only in a very long one: each piece is voiced with the melody of a whole
    sentence, so a cut in the middle is heard. The LLM writes a sentence in a few hundredths of a second, so waiting costs little.
    It never splits inside a number: redaction must see all of it, and a split would change how it is read out.
    """

    LEAST, LONG = 20, 110

    def __init__(self):
        super().__init__()
        self._text = ""

    @property
    def text(self) -> Aggregation:
        return Aggregation(self._text.strip(), TextType.SENTENCE)

    async def aggregate(self, text: str) -> AsyncIterator[Aggregation]:
        self._text += text
        start = 0
        while m := BREAK.search(self._text, start):
            head, tail = self._text[: m.end()], self._text[m.end():]
            if len(head.strip()) < (self.LEAST if head[-1] in ".!?" else self.LONG):
                start = m.end()
                continue
            if IN_NUMBER[0].search(self._text[: m.start()]):
                if not re.match(r"\s+\S+\s", tail):
                    return  # wait for the next word to see whether the number goes on
                if IN_NUMBER[1].match(tail):
                    start = m.end()
                    continue
            self._text, start = tail.lstrip(), 0
            yield Aggregation(head.strip(), TextType.SENTENCE)

    async def flush(self) -> Aggregation | None:
        text, self._text = self._text.strip(), ""
        return Aggregation(text, TextType.SENTENCE) if text else None

    async def handle_interruption(self):
        self._text = ""

    async def reset(self):
        self._text = ""
