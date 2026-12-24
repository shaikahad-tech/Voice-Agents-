"""An independent witness for clips made by tools.readback_check: Whisper, on a GPU where there is one.

`python -m tools.second_ear clips.npz heard.jsonl`. It measures the product; it is not part of it, so it may use any machine.
"""

import json
import sys
from pathlib import Path

import numpy as np
import soxr
import torch
from transformers import pipeline

RATE = 24000
MODEL = "openai/whisper-large-v3-turbo"


def main(clips: Path, out: Path):
    data = np.load(clips)
    order = sorted(data.files, key=int)
    where = "cuda:0" if torch.cuda.is_available() else "cpu"
    print(f"{len(order)} clips, {MODEL} on {where}", flush=True)
    asr = pipeline("automatic-speech-recognition", model=MODEL, device=where,
                   torch_dtype=torch.float16 if where != "cpu" else torch.float32)
    said = asr([{"raw": soxr.resample(data[k].astype("float32"), RATE, 16000), "sampling_rate": 16000} for k in order],
               batch_size=16, generate_kwargs={"language": "en", "task": "transcribe"})
    out.write_text("".join(json.dumps({"text": s["text"]}) + "\n" for s in said))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
