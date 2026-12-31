"""Runs a job on the user's Kaggle, where the machines are free and the Mac stays cool.

`python -m tools.kaggle_job NAME --gpu -- python -m tools.readback_check --numbers 1200 ...`
It bundles the working tree, uploads it as a private dataset version, and pushes a script kernel that runs the commands.
Speech models are fetched inside the kernel and their files checked against the same hashes the Mac uses.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from voice_agent.config import ROOT

KAGGLE = Path.home() / ".local/bin/kaggle"
USER = os.environ.get("KAGGLE_USER", "shaikahad4")
DATASET = "voice-agent-bundle"
SEND = ("voice_agent", "tools", "bench", "businesses", "knowledge", "prompts", "cost", "training")
SKIP = ("bench/audio/", "bench/out/", "bench/export/")  # recordings and results, gigabytes of them, which no job needs sent back up
TEMPLATE = '''"""Made by tools/kaggle_job.py. Everything here is SIMULATED: a Kaggle machine is not the product's server."""
import hashlib, os, platform, subprocess, sys, tarfile, time, urllib.request
from pathlib import Path

JOBS = __JOBS__
W, OUT = Path("/tmp/job"), Path("/kaggle/working")
W.mkdir(exist_ok=True)

def sh(*a, **k):
    print("+", *[str(x) for x in a], flush=True)
    subprocess.run([str(x) for x in a], check=True, **k)

def sha(p):
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

print(platform.platform(), "cpus", os.cpu_count(), flush=True)
sh("bash", "-c", "nvidia-smi -L || echo 'no GPU'; free -g | head -2")
found = list(Path("/kaggle/input").rglob("bundle.bin"))
assert len(found) == 1, found
assert sha(found[0]) == "__SHA__", "the bundle is not the one that was built"
with tarfile.open(found[0]) as t:
    t.extractall(W, filter="data")
print("commit under test", (W / "COMMIT").read_text().strip(), flush=True)
sh(sys.executable, "-m", "pip", "install", "-q", "uv")
sh("uv", "venv", "--python", "3.12", W / "venv")
P = W / "venv/bin/python"
# The versions the Mac runs, so the voice here is the voice callers hear; tokenizers below 0.23 has no get_vocab_size for pocket-tts.
sh("uv", "pip", "install", "-q", "--python", P, "pocket-tts==4.0.1", "tokenizers==0.23.3", "torch==2.16.0", "numpy==2.5.5",
   "sherpa-onnx", "onnxruntime", "scipy", "soundfile", "soxr", "--torch-backend=cpu")
sh("uv", "pip", "freeze", "--python", P)
name = "sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25"
arc = W / "m.tar.bz2"
urllib.request.urlretrieve(f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{name}.tar.bz2", arc)
assert sha(arc) == "78e2b79fcf7271553a74402a76b771b09ea40117a39566a79f52235b23db6358", "the speech model is not the one the Mac uses"
(W / "models").mkdir(parents=True, exist_ok=True)  # voice_agent/speech/engines.py looks for models beside the package, in models/
with tarfile.open(arc) as t:
    t.extractall(W / "models", filter="data")
arc.unlink()
env = {**os.environ, "PYTHONPATH": str(W), "PYTHONUNBUFFERED": "1", "HF_HOME": "/tmp/hf"}
for job in JOBS:
    args = [str(P) if job[0] == "python" else job[0], *job[1:]]
    if job[0] == "system":  # Kaggle's own Python, which has torch and transformers on the GPU
        args = [sys.executable, *job[1:]]
    t0 = time.time()
    r = subprocess.run(args, cwd=W, env=env, stderr=subprocess.STDOUT)
    print(f"JOB {job} exit {r.returncode} minutes {(time.time() - t0) / 60:.1f}", flush=True)
    if r.returncode:
        raise SystemExit(r.returncode)
for f in W.glob("out-*"):
    sh("cp", f, OUT / f.name)
print("done", flush=True)
'''


def keep(item):
    """Code, text and the business sheets. Not recordings, results or caches: they are large and no job reads them."""
    if "__pycache__" in item.name or item.name.endswith((".pcm", ".wav", ".parquet")) or (item.name + "/").startswith(SKIP):
        return None
    return item


def bundle(work: Path) -> Path:
    """The working tree as one file, so a run names exactly what it tested."""
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--short"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    (work / "COMMIT").write_text(f"{commit}{' plus uncommitted changes' if dirty else ''}\n")
    out = work / "bundle.bin"
    with tarfile.open(out, "w:gz") as t:
        t.add(work / "COMMIT", "COMMIT")
        for name in SEND:
            folder = ROOT / name
            if folder.exists():
                t.add(folder, name, filter=keep)
    return out


def wait_for_dataset(minutes=20):
    """A kernel started before its data is ready finds nothing, so wait for Kaggle to finish with the upload."""
    for _ in range(minutes * 4):
        said = subprocess.run([KAGGLE, "datasets", "status", f"{USER}/{DATASET}"], capture_output=True, text=True).stdout.lower()
        if "ready" in said:
            return
        if "error" in said:
            raise SystemExit(f"the upload failed: {said.strip()}")
        time.sleep(15)
    raise SystemExit("the upload is still not ready after 20 minutes")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("name", help="the kernel's name, which must be new each run")
    p.add_argument("--gpu", action="store_true", help="ask for a GPU. Use it only where the job is really faster on one")
    p.add_argument("--jobs", required=True, help='JSON list of commands, each a list. "python" means the job venv, "system" Kaggle\'s own')
    a = p.parse_args()
    jobs = json.loads(a.jobs)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        data, kernel = work / "dataset", work / "kernel"
        data.mkdir(), kernel.mkdir()
        made = bundle(work)
        made.replace(data / "bundle.bin")
        digest = hashlib.sha256((data / "bundle.bin").read_bytes()).hexdigest()
        data.joinpath("dataset-metadata.json").write_text(json.dumps(
            {"title": DATASET, "id": f"{USER}/{DATASET}", "licenses": [{"name": "other"}], "isPrivate": True}))
        main_py = TEMPLATE.replace("__JOBS__", repr(jobs)).replace("__SHA__", digest)
        compile(main_py, "main.py", "exec")
        kernel.joinpath("main.py").write_text(main_py)
        kernel.joinpath("kernel-metadata.json").write_text(json.dumps(
            {"id": f"{USER}/{a.name}", "title": a.name, "code_file": "main.py", "language": "python", "kernel_type": "script",
             "is_private": True, "enable_gpu": a.gpu, "enable_tpu": False, "enable_internet": True,
             "dataset_sources": [f"{USER}/{DATASET}"], "competition_sources": [], "kernel_sources": [], "model_sources": []}, indent=1))
        seen = subprocess.run([KAGGLE, "datasets", "status", f"{USER}/{DATASET}"], capture_output=True, text=True)
        first = "ready" not in seen.stdout.lower()
        up = [KAGGLE, "datasets", "create" if first else "version", "-p", data] + ([] if first else ["-m", a.name])
        subprocess.run(up + (["-r", "skip"] if first else []), check=True)
        wait_for_dataset()
        subprocess.run([KAGGLE, "kernels", "push", "-p", kernel], check=True)
    print(f"watch it with: {KAGGLE} kernels status {USER}/{a.name}")
    print(f"read it with:  {KAGGLE} kernels output {USER}/{a.name} -p <folder>")


if __name__ == "__main__":
    sys.exit(main())
