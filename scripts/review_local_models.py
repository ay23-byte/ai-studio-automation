"""Run one optional CPU model against a completed render, without publishing."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("job", type=Path)
    parser.add_argument("--model", choices=("asr", "whisperx", "ocr", "clip", "silero"), required=True)
    args = parser.parse_args()
    os.environ.update(STUDIO_REVIEW_MODELS=args.model, HF_HUB_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", ORT_DISABLE_TELEMETRY="1")
    from core.local_evidence import inspect

    root = args.job / "model_reviews" / args.model
    root.mkdir(parents=True, exist_ok=True)
    target = root / "local_model_review.json"
    target.unlink(missing_ok=True)
    rows = []
    if args.model in ("clip", "ocr"):
        rows = json.loads((args.job / "scene_timing.json").read_text(encoding="utf8"))
    if args.model == "asr":
        report = json.loads((args.job / "narration_synthesis_report.json").read_text(encoding="utf8"))
        os.environ["STUDIO_ASR_LANGUAGE"] = report["language"]
    if args.model in ("whisperx", "asr"):
        (root / "voice_timings.json").write_bytes((args.job / "voice_timings.json").read_bytes())
    inspect(args.video, root, ((row["start"], row["duration"], row["say"]) for row in rows),
            captions=args.job / "subs.ass")
    print(f"Uncertified evidence written to {target}")


if __name__ == "__main__":
    main()
