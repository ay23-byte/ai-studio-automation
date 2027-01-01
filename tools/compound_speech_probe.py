"""D-02 offline comparison. Requires cached stock Chatterbox and local Whisper."""
import argparse
import hashlib
from importlib import metadata, util
import json
import os
from pathlib import Path
import random
import tempfile

from core.spoken_numbers import expand_number_compounds
from src.narration_phrase_qa import inspect_phrases

AUTHORED = "Caesium-one-thirty-three atoms vibrate at a staggering rate."
SEED = 133


def cases() -> dict[str, str]:
    candidate = expand_number_compounds(AUTHORED)
    return {"baseline": AUTHORED, "candidate": candidate,
            "dropped": candidate.replace(" one thirty three", ""),
            "changed": candidate.replace("one thirty three", "one thirty four")}


def qualifies(candidate: dict, dropped: dict, changed: dict) -> bool:
    for report, expected in ((candidate, "PASS"), (dropped, "REVIEW"), (changed, "REVIEW")):
        rows = report.get("phrases", [])
        if (report.get("engine") != "local_faster_whisper" or report.get("status") != expected
                or len(rows) != 1 or rows[0].get("status") != expected):
            return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--whisper", type=Path, required=True)
    args = parser.parse_args()
    missing = [name for name in ("chatterbox", "faster_whisper", "torch", "torchaudio")
               if util.find_spec(name) is None]
    if not (args.whisper / "model.bin").is_file():
        missing.append("local Whisper model.bin")
    if missing:
        print("BLOCKED. Provision the speech host with " + ", ".join(missing))
        return 2
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CHATTERBOX_DEVICE="cpu",
                      CHATTERBOX_REFERENCE_AUDIO_PATH="", CHATTERBOX_REFERENCE_REQUIRED="0")
    import numpy as np
    import torch
    from core.audio_quality import inspect_narration
    from core.voice import _get_chatterbox, _synth_chatterbox

    _get_chatterbox()
    root = Path("build")
    root.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="compound-", dir=root))
    with (args.whisper / "model.bin").open("rb") as stream:
        model_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    reports, quality = {}, {}
    for label, text in cases().items():
        random.seed(SEED)
        torch.manual_seed(SEED)
        np.random.seed(SEED)
        audio = run / f"{label}.wav"
        _synth_chatterbox(text, "english", audio)
        quality[label] = inspect_narration(audio)["status"]
        reports[label] = inspect_phrases(
            [{"audio": str(audio), "expected": AUTHORED}], args.whisper, "english")
    passed = (qualifies(reports["candidate"], reports["dropped"], reports["changed"])
              and all(value == "PASS" for value in quality.values()))
    evidence = dict(seed=SEED, inputs=cases(), reports=reports, quality=quality,
                    whisper_sha256=model_hash, production_certified=False,
                    versions={k: metadata.version(k) for k in ("torch", "chatterbox-tts", "faster-whisper")},
                    status="PASS" if passed else "REVIEW")
    tmp = run / "report.tmp"
    tmp.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    tmp.replace(run / "report.json")
    print(evidence["status"], run / "report.json")
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
