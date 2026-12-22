"""Speech engines. They run only inside worker processes."""

import os
import time

import numpy as np

STT_RATE = 16000


class Cancelled(Exception):
    """Raised from emit() to stop a reply part way."""


class FakeStt:
    """Text is the distinct sample values heard, in order: a call that sends samples of 7 hears '7'.

    options: texts (answers to give in turn instead), slow (seconds per finish), slow_on (only for turns with this value),
    stall_on / crash_on (a sample value that hangs or kills the worker).
    """

    batched = False

    def __init__(self, options):
        self.o = options

    def open(self):
        return []

    def feed(self, s, pcm):
        for v in dict.fromkeys(pcm.tolist()):
            if v == self.o.get("stall_on"):
                time.sleep(3600)
            if v == self.o.get("crash_on"):
                os._exit(9)
            if v and v not in s:
                s.append(v)

    def finish(self, s):
        if texts := self.o.get("texts"):
            self.n = getattr(self, "n", -2) + 1  # the first call is the warm-up
            time.sleep(self.o.get("slow", 0))
            return texts[max(self.n, 0) % len(texts)]
        if self.o.get("slow_on") in (None, *s):
            time.sleep(self.o.get("slow", 0))
        return " ".join(map(str, s))


class FakeTts:
    """100 ms of a constant tone per word. Words 'STALL' and 'CRASH' do what they say. options: slow (seconds per word)."""

    rate = 24000

    def __init__(self, options):
        self.o = options

    def synth(self, text, emit):
        for word in text.split():
            if word == "STALL":
                time.sleep(3600)
            if word == "CRASH":
                os._exit(9)
            time.sleep(self.o.get("slow", 0))
            emit((0.3 * np.sin(np.arange(2400) * 0.1)).astype("float32"))


def make_stt(name, threads, options):
    if name == "fake":
        return FakeStt(options)
    raise ValueError(f"unknown speech-to-text engine: {name}")


def make_tts(name, threads, voice, options):
    if name == "fake":
        return FakeTts(options)
    raise ValueError(f"unknown text-to-speech engine: {name}")
