"""Isolated ASR worker, called only by narration_qwen_asr."""
import contextlib
import json
import os
from pathlib import Path
import sys

# Running as a file avoids importing the production environment's packages.
from narration_qwen_asr import QWEN_ID, QWEN_REVISION

def main():
    model_path = Path(sys.argv[1]).resolve()
    mode=sys.argv[2]
    if mode not in {"auto","Hindi","English"}:
        raise ValueError("Unsupported fixed decoder language")
    language=None if mode=="auto" else mode
    if model_path.name != QWEN_REVISION or not model_path.is_dir():
        raise ValueError("Pinned snapshot required")
    with contextlib.redirect_stdout(sys.stderr):
        import torch
        from qwen_asr import Qwen3ASRModel
        torch.set_num_threads(min(4, os.cpu_count() or 1))
        torch.set_num_interop_threads(1)
        model = Qwen3ASRModel.from_pretrained(str(model_path), dtype=torch.bfloat16,
                    device_map="cpu", max_inference_batch_size=1, max_new_tokens=192,
                    attn_implementation="eager")
    print(json.dumps({"ready": QWEN_ID, "language": mode}), flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        if not isinstance(request, dict) or not {"audio"} <= set(request) <= {"audio", "language"} \
                or not isinstance(request["audio"], str):
            raise ValueError("Only an audio path is permitted")
        # Per-request decode language from a fixed allowlist only: route by
        # the phrase's script, never by its words.
        requested = request.get("language")
        if requested is not None and requested not in {"Hindi", "English"}:
            raise ValueError("Unsupported per-request decoder language")
        audio=Path(request["audio"])
        if not audio.is_file() or audio.stat().st_size > 64*1024*1024:
            raise ValueError("Missing or oversized ASR audio")
        with contextlib.redirect_stdout(sys.stderr):
            result = model.transcribe(audio=str(audio), language=requested or language)[0]
        print(json.dumps({"text": result.text, "language": result.language},
                         ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
