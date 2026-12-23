"""The product's own engines, with the little the benchmark adds: closing a stream after one utterance, and reading native logs."""

import os
import tempfile
from contextlib import contextmanager

from voice_agent.speech import engines as product
from voice_agent.speech.engines import SHERPA_STT, SR, clauses, trim_lead  # noqa: F401

STT = [*SHERPA_STT, "moonshine-tiny", "moonshine-small", "moonshine-medium"]
TTS = ["pocket-native", "pocket-sherpa", "supertonic-3", "kokoro-v1.0", "kokoro-v0.19"]
EXPECTED_FAILURES = {"kokoro-v0.19"}
# Rights to use the weights commercially, from docs/licences.md. Kroko and the 480 ms fast conformer are unconfirmed.
COMMERCIAL = {"nemotron-160ms", "nemotron-560ms", "fastconformer-multi", "moonshine-tiny", "moonshine-small", "moonshine-medium",
              "pocket-native", "pocket-sherpa", "supertonic-3", "kokoro-v1.0"}


class SherpaStt(product.SherpaStt):
    def end(self, s):
        self.flush_silence(s)
        s.input_finished()

    def finish(self, s):
        self.end(s)
        self.run([s])
        return self.text(s)


class MoonshineStt(product.MoonshineStt):
    def finish(self, s):
        result = s.stop()
        text = " ".join(line.text.strip() for line in result.lines) if result else ""
        s.close()
        return text.strip()


def make_stt(name, threads):
    return (SherpaStt if name in SHERPA_STT else MoonshineStt)(name, threads)


def make_tts(name, threads):
    e = product.make_tts(name, threads)
    e.sr = e.rate
    return e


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
