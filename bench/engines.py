"""One small adapter per engine. CPU only."""

import os
import re
import tempfile
from contextlib import contextmanager

import numpy as np

from bench.pins import MODELS, SRC, moonshine_dir

SR = 16000
# name: (folder, silence in seconds that flushes the last chunk). Measured: errors stop falling at these values.
SHERPA_STT = {
    "nemotron-160ms": ("sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25", 0.8),
    "nemotron-560ms": ("sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25", 1.2),
    "fastconformer-480ms": ("sherpa-onnx-nemo-streaming-fast-conformer-transducer-en-480ms-int8", 1.2),
    "fastconformer-multi": ("fastconformer-multi-en-480ms-int8", 1.2),
    "kroko": ("sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06", 1.2),
}
STT = [*SHERPA_STT, "moonshine-tiny", "moonshine-small", "moonshine-medium"]
TTS = ["pocket-native", "pocket-sherpa", "supertonic-3", "kokoro-v1.0", "kokoro-v0.19"]
EXPECTED_FAILURES = {"kokoro-v0.19"}
# Rights to use the weights commercially, from docs/licences.md. Kroko and the 480 ms fast conformer are unconfirmed.
COMMERCIAL = {"nemotron-160ms", "nemotron-560ms", "fastconformer-multi", "moonshine-tiny", "moonshine-small", "moonshine-medium",
              "pocket-native", "pocket-sherpa", "supertonic-3", "kokoro-v1.0"}


def _need(path):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    return str(path)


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

    def end(self, s):
        s.accept_waveform(SR, np.zeros(int(self.flush * SR), "float32"))
        s.input_finished()

    def run(self, streams):
        """Decode everything that is ready, batching across streams."""
        while ready := [s for s in streams if self.r.is_ready(s)]:
            self.r.decode_streams(ready)

    def text(self, s):
        return self.r.get_result(s).strip()

    def feed(self, s, x):
        self.accept(s, x)
        self.run([s])

    def finish(self, s):
        self.end(s)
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

    def finish(self, s):
        result = s.stop()
        text = " ".join(line.text.strip() for line in result.lines) if result else ""
        s.close()
        return text.strip()


def make_stt(name, threads):
    return (SherpaStt if name in SHERPA_STT else MoonshineStt)(name, threads)


def clauses(text, least=20):
    """Split at punctuation so the first clause can be spoken at once (decision 16)."""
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
    splits = False

    def __init__(self, threads, voice="marius"):
        import torch
        from pocket_tts import TTSModel

        torch.set_num_threads(threads)
        self.m = TTSModel.load_model()
        assert str(self.m.device) == "cpu"
        self.sr, self.state = self.m.sample_rate, self.m.get_state_for_audio_prompt(voice)

    def synth(self, text, emit):
        for c in self.m.generate_audio_stream(self.state, text):
            emit(c.numpy())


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
            x, sr = sf.read(SRC / "voices/0a67.wav", dtype="float32", always_2d=True)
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
        self.sr = self.t.sample_rate

    def synth(self, text, emit):
        def on_audio(samples, _progress):
            emit(np.array(samples))
            return 1

        if not len(self.t.generate(text, self.gen, callback=on_audio).samples):
            raise RuntimeError("engine returned no audio")


def make_tts(name, threads):
    return PocketNative(threads) if name == "pocket-native" else SherpaTts(name, threads)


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


@contextmanager
def native_log():
    """Collects what native code prints to stderr, which Python cannot see."""
    keep, lines = os.dup(2), []
    with tempfile.TemporaryFile() as f:
        os.dup2(f.fileno(), 2)
        try:
            yield lines
        finally:
            os.dup2(keep, 2)
            os.close(keep)
            f.seek(0)
            lines += f.read().decode(errors="replace").splitlines()
