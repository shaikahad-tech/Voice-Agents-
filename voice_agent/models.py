"""Fetches the speech models a server needs, once. After that everything loads offline. `python -m voice_agent.models`."""

import hashlib
import tarfile
import urllib.request

from voice_agent.config import ROOT
from voice_agent.speech.engines import MODELS, SHERPA_STT
from voice_agent.speech.pool import SpeechConfig

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models"
SHA256 = {
    "nemotron-160ms": "0ae73a41cd51599dc7cac9ac083d9d35de53d762ca45923505fde47a3751814b",
    "nemotron-560ms": "78e2b79fcf7271553a74402a76b771b09ea40117a39566a79f52235b23db6358",
}


def fetch_stt(name):
    folder = SHERPA_STT[name][0]
    if (MODELS / folder / "tokens.txt").exists():
        return
    MODELS.mkdir(exist_ok=True)
    archive = MODELS / f"{folder}.tar.bz2"
    print(f"fetching {folder} (about 470 MB)", flush=True)
    urllib.request.urlretrieve(f"{RELEASES}/{archive.name}", archive)
    with open(archive, "rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA256[name]:
            archive.unlink()
            raise SystemExit(f"{archive.name} does not match its checksum; it was deleted")
    with tarfile.open(archive) as t:
        t.extractall(MODELS, filter="data")
    archive.unlink()


def fetch_pocket(voice):
    """Kyutai's package keeps its weights and voice in the Hugging Face cache, at revisions it pins itself."""
    from pocket_tts import TTSModel

    TTSModel.load_model().get_state_for_audio_prompt(voice)


def main():
    cfg = SpeechConfig.from_capacity(ROOT / "bench/results/capacity.json")
    if cfg.stt not in SHA256 or cfg.tts != "pocket-native":
        raise SystemExit(f"no download is set up for {cfg.stt} and {cfg.tts}")
    fetch_stt(cfg.stt)
    fetch_pocket(cfg.voice)
    print("speech models are ready")


if __name__ == "__main__":
    main()
