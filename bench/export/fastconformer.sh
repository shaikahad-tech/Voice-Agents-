#!/bin/sh
# Builds models/fastconformer-multi-en-480ms-int8 from NVIDIA's CC-BY-4.0 checkpoint, in a throwaway environment.
# fastconformer_multi.py is sherpa-onnx's scripts/nemo/fast-conformer-hybrid-transducer-ctc/export-onnx-transducer.py (Apache-2.0)
# with the model name and the 480 ms look-ahead changed.
set -e
root=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
cd "$work"
uv venv -q --python 3.12 v
uv pip install -q --python v/bin/python 'nemo_toolkit[asr]==3.0.0' 'torch==2.8.0' 'torchaudio==2.8.0' onnx onnxruntime onnxscript
HF_HOME="$work/hf" v/bin/python "$root/bench/export/fastconformer_multi.py" --model 480
out="$root/models/fastconformer-multi-en-480ms-int8"
mkdir -p "$out"
cp encoder.int8.onnx decoder.int8.onnx joiner.int8.onnx tokens.txt "$out/"
echo "built $out; the working folder $work can be deleted"
