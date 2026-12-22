"""Pinned inputs. fetch() downloads what is missing and stops on a hash mismatch."""

import hashlib
import subprocess
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS, SRC = ROOT / "models", ROOT / "bench/audio/src"
K2 = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
HF = "https://huggingface.co"
ARCHIVES = {
    "asr-models/sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25": "0ae73a41cd51599dc7cac9ac083d9d35de53d762ca45923505fde47a3751814b",
    "asr-models/sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25": "78e2b79fcf7271553a74402a76b771b09ea40117a39566a79f52235b23db6358",
    "asr-models/sherpa-onnx-nemo-streaming-fast-conformer-transducer-en-480ms-int8": "da93061cbf7b708b6b65976f70b29f519be29df750d8cdcabf98c65645930f13",
    "asr-models/sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06": "c8676e5ff9ac2a85296e53ee0fd4d5fb1db6770e7a7647166eeafe349ade6834",
    "tts-models/sherpa-onnx-pocket-tts-int8-2026-01-26": "f4da7c7bd465f7b91e89191487fe90504396a51d6f0bcf94d0787633e2657293",
    "tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11": "82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427",
    "tts-models/kokoro-int8-en-v0_19": "c9f0dd393615805b0bab050c340834d5e684e732aec91c0e860cd30e982c08bd",
    "tts-models/kokoro-int8-multi-lang-v1_0": "72c347230107ef8a31098ec4d468a605244beef5f1ed00db97efa13518800653",
}
VOICES = f"{HF}/kyutai/tts-voices/resolve/323332d33f997de8394f24a193e1a76df720e01a/voice-donations"
FILES = {
    SRC / "cv/part0.parquet": (f"{HF}/datasets/WillHeld/india_accent_cv/resolve/536a87197f1ebe18f844352c0601fc4c740cfe96/data/train-00000-of-00034.parquet", "9f777c68b876af23f7a7baccfa8f98f66dd92cd44bb498d0fca69929b9b07cce"),
    SRC / "digits/test.parquet": (f"{HF}/datasets/gradient-queen/spoken-digits-indian-english/resolve/084980e72b42f2e0f6410db320aaad003ae58844/data/test-00000-of-00001.parquet", "a681b17928e1571002d85f3c748e5ae5b30091e22c6a210f29a042cd7dbeb77a"),
    SRC / "noise/s.zip": ("https://zenodo.org/api/records/1227121/files/STRAFFIC_16k.zip/content", "2df9b444afb3b789df92d96cb6f58a50653cdbbbe7e7e74fcd9de2af6385fbea"),
    SRC / "voices/0a67.wav": (f"{VOICES}/0a67_enhanced.wav", "f3d11f89eb6ee77ca0ab1ceed734755d0fff3d2791050cb4fe20428e0f6a76b3"),
}
# Built locally by bench/export/fastconformer.sh from huggingface.co/nvidia/stt_en_fastconformer_hybrid_large_streaming_multi
# at ae98143333690bd7ced4bc8ec16769bcb8918374. A rebuild may differ in bytes, so a new hash needs a new full run.
FASTCONFORMER = (MODELS / "fastconformer-multi-en-480ms-int8/encoder.int8.onnx", "2166872dae59f6b2ddc024fc0c9385b493ebd5956f25266efc4a5c6d49d83788")
MOONSHINE = {"tiny": "TINY_STREAMING", "small": "SMALL_STREAMING", "medium": "MEDIUM_STREAMING"}


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _get(url, path, digest):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        print("fetching", url)
        part = path.with_suffix(".part")
        urllib.request.urlretrieve(url, part)
        part.rename(path)
    if sha256(path) != digest:
        raise SystemExit(f"hash mismatch: {path}")


def moonshine_dir(size):
    return MODELS / f"moonshine/download.moonshine.ai/model/{size}-streaming-en/quantized_26_11_02"


def fetch():
    for path, (url, digest) in FILES.items():
        _get(url, path, digest)
    if not (SRC / "noise/STRAFFIC/ch01.wav").exists():
        with zipfile.ZipFile(SRC / "noise/s.zip") as z:
            z.extract("STRAFFIC/ch01.wav", SRC / "noise")
    for name, digest in ARCHIVES.items():
        if not (MODELS / Path(name).name).exists():
            archive = MODELS / f"{Path(name).name}.tar.bz2"
            _get(f"{K2}/{name}.tar.bz2", archive, digest)
            with tarfile.open(archive) as t:
                t.extractall(MODELS, filter="data")
            archive.unlink()
    path, digest = FASTCONFORMER
    if not path.exists():
        raise SystemExit("run bench/export/fastconformer.sh first")
    if sha256(path) != digest:
        raise SystemExit(f"hash mismatch: {path}")
    import moonshine_voice as m

    for size, arch in MOONSHINE.items():
        if not moonshine_dir(size).exists():
            m.get_model_for_language("en", m.ModelArch[arch], cache_root=MODELS / "moonshine")


def versions():
    out = subprocess.run(["uv", "pip", "freeze"], capture_output=True, text=True, cwd=ROOT).stdout.split()
    return [v for v in out if v.startswith(("sherpa", "moonshine", "pocket", "torch=", "numpy=", "onnx"))]
