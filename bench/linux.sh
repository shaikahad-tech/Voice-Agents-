#!/bin/sh
# Copies what the test needs into a Docker volume, runs it there, and brings the results back. `sh bench/linux.sh setup` only prepares.
set -e
cd "$(dirname "$0")/.."
stt=$(sed -n 's/.*"stt": "\(.*\)",/\1/p' bench/results/capacity.json)
[ "$stt" = nemotron-560ms ] || { echo "add the model folder for $stt to this script"; exit 1; }
box="docker run --rm -i -v voice-era-work:/work -v voice-era-cache:/root/.cache -w /work"
tar cf - --exclude __pycache__ --exclude 'bench/out/full/tts' pyproject.toml uv.lock .python-version README.md voice_agent \
	bench/*.py bench/results bench/audio/clips bench/out/full models/sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25 |
	$box python:3.12-slim tar xf - -C /work
$box python:3.12-slim sh -c "pip install -q uv && uv sync -q --frozen && uv run --frozen python -c 'from pocket_tts import TTSModel; TTSModel.load_model().get_state_for_audio_prompt(\"marius\")'"
[ "$1" = setup ] && exit 0
$box -e BENCH_COMMIT="$(git rev-parse HEAD)" python:3.12-slim sh -c "pip install -q uv && uv run --frozen python -m bench.run linux"
mkdir -p bench/out
$box python:3.12-slim tar cf - bench/out/linux | tar xf -
uv run python -c "from bench import report; from bench.pins import ROOT; report.write(ROOT / 'bench/out/full')"
