"""Speech engines. They run only inside worker processes. CPU only."""

import os
import re
import sys
import threading
import time
from pathlib import Path

import numpy as np

STT_RATE = SR = 16000
MODELS = Path(__file__).resolve().parents[2] / "models"
POCKET_REFERENCE = MODELS.parent / "bench/audio/src/voices/0a67.wav"  # the voice for the sherpa build of Pocket, CC0; benchmark only
# name: (folder, silence in seconds that flushes the last chunk). Measured: errors stop falling at these values.
SHERPA_STT = {
    "nemotron-160ms": ("sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25", 0.8),
    "nemotron-560ms": ("sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25", 1.2),
    "fastconformer-480ms": ("sherpa-onnx-nemo-streaming-fast-conformer-transducer-en-480ms-int8", 1.2),
    "fastconformer-multi": ("fastconformer-multi-en-480ms-int8", 1.2),
    "kroko": ("sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06", 1.2),
}


def _need(path):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    return str(path)


def moonshine_dir(size):
    return MODELS / f"moonshine/download.moonshine.ai/model/{size}-streaming-en/quantized_26_11_02"


class Cancelled(Exception):
    """Raised from emit() to stop a reply part way."""


class FakeStt:
    """Text is the distinct sample values heard, in order: a call that sends samples of 7 hears '7'.

    options: texts (answers to give in turn instead, one per caller turn), slow (seconds per read), slow_on (only for turns with this value),
    stall_on / crash_on (a sample value that hangs or kills the worker).
    """

    batched = False

    def __init__(self, options):
        self.o, self.n = options, -1  # the first stream read is the warm-up

    def open(self):
        return {"heard": [], "text": None}

    def feed(self, s, pcm):
        for v in dict.fromkeys(pcm.tolist()):
            if v == self.o.get("stall_on"):
                time.sleep(3600)
            if v == self.o.get("crash_on"):
                os._exit(9)
            if v and v not in s["heard"]:
                s["heard"].append(v)

    def so_far(self, s):
        if self.o.get("slow_on") in (None, *s["heard"]):
            time.sleep(self.o.get("slow", 0))
        if not (texts := self.o.get("texts")):
            return " ".join(map(str, s["heard"]))
        if s["text"] is None:
            s["text"], self.n = texts[max(self.n, 0) % len(texts)], self.n + 1
        if isinstance(s["text"], list):  # one text for each read of the same turn; the last one stays
            return s["text"].pop(0) if len(s["text"]) > 1 else s["text"][0]
        return s["text"]


class FakeTts:
    """100 ms of a constant tone per word. Words 'STALL' and 'CRASH' do what they say. options: slow (seconds per word)."""

    rate, splits = 24000, False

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


class SherpaStt:
    batched = True

    def __init__(self, name, threads):
        import sherpa_onnx

        folder, self.flush = SHERPA_STT[name]
        d = MODELS / folder

        def part(p):
            return _need(d / p if (d / p).exists() else d / p.replace(".int8", ""))

        self.r = sherpa_onnx.OnlineRecognizer.from_transducer(
            _need(d / "tokens.txt"), part("encoder.int8.onnx"), part("decoder.int8.onnx"), part("joiner.int8.onnx"),
            num_threads=threads, provider="cpu")

    def open(self):
        return self.r.create_stream()

    def accept(self, s, x):
        s.accept_waveform(SR, x)

    def flush_silence(self, s):
        """Pushes out the last chunk. The stream stays open: to the model, the caller simply paused a little longer."""
        s.accept_waveform(SR, np.zeros(int(self.flush * SR), "float32"))

    def run(self, streams):
        """Decode everything that is ready, batching across streams."""
        while ready := [s for s in streams if self.r.is_ready(s)]:
            self.r.decode_streams(ready)

    def text(self, s):
        return self.r.get_result(s).strip()

    def feed(self, s, x):
        self.accept(s, x)
        self.run([s])

    def so_far(self, s):
        self.flush_silence(s)
        self.run([s])
        return self.text(s)


class MoonshineStt:
    batched = False

    def __init__(self, name, threads):
        if threads == 1:
            os.environ["MOONSHINE_ORT_SINGLE_THREAD"] = "1"
        import moonshine_voice as m

        size = name.split("-")[1]
        self.t = m.Transcriber(_need(moonshine_dir(size)), m.ModelArch[f"{size.upper()}_STREAMING"],
                               options={"return_audio_data": "false", "ort_providers": "cpu"})

    def open(self):
        s = self.t.create_stream(update_interval=0.5)
        s.start()
        return s

    def feed(self, s, x):
        s.add_audio(x.tolist(), SR)

    def so_far(self, s):
        from moonshine_voice import Transcriber

        result = s.update_transcription(Transcriber.MOONSHINE_FLAG_FORCE_UPDATE)
        return " ".join(line.text.strip() for line in result.lines).strip() if result else ""


def clauses(text, least=20):
    """Split at punctuation, so an engine that cannot stream can still start speaking at once (decision 16)."""
    out = []
    for piece in re.findall(r"[^,.?!]+[,.?!]*\s*", text):
        if out and len(out[-1]) < least:
            out[-1] += piece
        else:
            out.append(piece)
    if len(out) > 1 and len(out[-1]) < least:
        out[-2:] = [out[-2] + out[-1]]
    return [c.strip() for c in out]


class PocketNative:
    """Kyutai's own package: the only engine here that streams inside a sentence."""

    splits = False

    def __init__(self, threads, voice="marius"):
        import torch
        from pocket_tts import TTSModel

        torch.set_num_threads(threads)
        # Eight-bit weights: 2.3 times faster per frame on Linux, but 28 times slower on macOS (decision 47).
        self.m = TTSModel.load_model(quantize=sys.platform != "darwin")
        assert str(self.m.device) == "cpu"
        self.rate, self.state = self.m.sample_rate, self.m.get_state_for_audio_prompt(voice or "marius")

    def synth(self, text, emit):
        stop = threading.Event()
        try:
            for c in self.m.generate_audio_stream(self.state, text, stop=stop):
                emit(c.numpy())
        finally:
            stop.set()  # if emit() raised, the decoder thread must not run on


def trim_lead(emit, sr, floor=0.01, keep=0.03):
    """Drop the silence before the first word (decision 17), keeping 30 ms so the attack is not clipped."""
    started = False

    def on_audio(c):
        nonlocal started
        if not started:
            loud = np.flatnonzero(np.abs(c) > floor)
            if not len(loud):
                return
            started, c = True, c[max(0, loud[0] - int(keep * sr)):]
        emit(c)

    return on_audio


class SherpaTts:
    def __init__(self, name, threads):
        import sherpa_onnx as s
        import soundfile as sf

        self.gen, self.splits = s.GenerationConfig(), True
        if name == "pocket-sherpa":
            d = MODELS / "sherpa-onnx-pocket-tts-int8-2026-01-26"
            part = {"pocket": s.OfflineTtsPocketModelConfig(
                lm_flow=_need(d / "lm_flow.int8.onnx"), lm_main=_need(d / "lm_main.int8.onnx"), encoder=_need(d / "encoder.onnx"),
                decoder=_need(d / "decoder.int8.onnx"), text_conditioner=_need(d / "text_conditioner.onnx"),
                vocab_json=_need(d / "vocab.json"), token_scores_json=_need(d / "token_scores.json"))}
            x, sr = sf.read(_need(POCKET_REFERENCE), dtype="float32", always_2d=True)
            self.gen.reference_audio, self.gen.reference_sample_rate, self.gen.num_steps = x[:, 0], sr, 2
        elif name == "supertonic-3":
            d = MODELS / "sherpa-onnx-supertonic-3-tts-int8-2026-05-11"
            part = {"supertonic": s.OfflineTtsSupertonicModelConfig(
                duration_predictor=_need(d / "duration_predictor.int8.onnx"), text_encoder=_need(d / "text_encoder.int8.onnx"),
                vector_estimator=_need(d / "vector_estimator.int8.onnx"), vocoder=_need(d / "vocoder.int8.onnx"),
                tts_json=_need(d / "tts.json"), unicode_indexer=_need(d / "unicode_indexer.bin"), voice_style=_need(d / "voice.bin"))}
            self.gen.num_steps, self.gen.extra = 5, {"lang": "en"}
        else:
            d = MODELS / {"kokoro-v1.0": "kokoro-int8-multi-lang-v1_0", "kokoro-v0.19": "kokoro-int8-en-v0_19"}[name]
            lex = d / "lexicon-us-en.txt"
            part = {"kokoro": s.OfflineTtsKokoroModelConfig(
                model=_need(d / "model.int8.onnx"), voices=_need(d / "voices.bin"), tokens=_need(d / "tokens.txt"),
                lexicon=str(lex) if lex.exists() else "", data_dir=str(d / "espeak-ng-data"))}
        self.t = s.OfflineTts(s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(num_threads=threads, provider="cpu", **part)))
        self.rate = self.t.sample_rate

    def synth(self, text, emit):
        stopped = None

        def on_audio(samples, _progress):
            nonlocal stopped
            try:
                emit(np.array(samples))
                return 1
            except Cancelled as e:  # must not cross the C++ code, so stop it and raise again below
                stopped = e
                return 0

        audio = self.t.generate(text, self.gen, callback=on_audio)
        if stopped:
            raise stopped
        if not len(audio.samples):
            raise RuntimeError("engine returned no audio")


def make_stt(name, threads, options=None):
    if name == "fake":
        return FakeStt(options or {})
    if name in SHERPA_STT:
        return SherpaStt(name, threads)
    if name.startswith("moonshine-"):
        return MoonshineStt(name, threads)
    raise ValueError(f"unknown speech-to-text engine: {name}")


def make_tts(name, threads, voice="", options=None):
    if name == "fake":
        return FakeTts(options or {})
    if name == "pocket-native":
        return PocketNative(threads, voice)
    return SherpaTts(name, threads)
