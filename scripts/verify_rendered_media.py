"""Verify a review render contains the media timeline recorded by the renderer."""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ffmpeg_utils import ffprobe_bin
from core.news_short_evidence import NEWS_FPS, verify_news_narrations, verify_news_render_outputs, verify_news_visuals


def verify(manifest_path):
    manifest_path = Path(manifest_path)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    video = manifest_path.parent / "review_short.mp4"
    verify_news_render_outputs(data, manifest_path.parent)
    visual = data.get("visual_renderer")
    visual = visual if isinstance(visual, dict) else {}
    segments = visual.get("segments") or []
    scenes = [{"asset_path": item.get("asset_path"), "asset_type": item.get("asset_type")}
              for item in segments if isinstance(item, dict)]
    verify_news_visuals(scenes, visual)
    shots = data.get("shots") or []
    if not isinstance(shots, list) or len(shots) != len(segments) or not all(isinstance(shot, dict) for shot in shots):
        raise ValueError("News shot and visual segment counts do not match.")
    verify_news_narrations([{"say": shot.get("narration")} for shot in shots], data, manifest_path.parent)
    # Diagram stage 7 (independent QA), editing-defect gate for the news
    # pipeline: frozen segments and flash frames block the review package.
    # The news pipeline is review-only; its bounded repair is a fresh
    # dispatch with re-drawn providers, never a silent acceptance.
    from core.editing_defect_qa import scan as scan_editing_defects
    defect_report = scan_editing_defects(video)
    (manifest_path.parent / "editing_defect_qa.json").write_text(
        json.dumps(defect_report, indent=2, sort_keys=True), encoding="utf-8")
    if defect_report["status"] != "PASS":
        raise ValueError("Editing-defect QA failed: " + "; ".join(defect_report["issues"]))
    probe = subprocess.check_output([
        ffprobe_bin(), "-v", "error", "-show_entries",
        "stream=codec_type,width,height,avg_frame_rate,nb_frames:format=duration",
        "-of", "json", str(video)
    ], text=True, timeout=120)
    info = json.loads(probe)
    stream = next((x for x in info.get("streams", []) if x.get("codec_type") == "video"), None)
    if not stream or int(stream.get("width", 0)) != 1080 or int(stream.get("height", 0)) != 1920:
        raise ValueError("Review MP4 is not 1080x1920.")
    try:
        frames = int(stream["nb_frames"])
        numerator, denominator = map(int, stream["avg_frame_rate"].split("/"))
        duration = float((info.get("format") or {}).get("duration") or 0)
        if (not math.isfinite(duration) or duration <= 0 or denominator <= 0
                or numerator != NEWS_FPS * denominator or frames != visual["total_frames"]):
            raise ValueError("invalid duration, frame rate or frame count")
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Rendered video does not match the recorded frame timeline.") from exc
    return {"video": str(video), "duration_seconds": duration,
            "resolution": "1080x1920", "rendered_source_segments": len(segments),
            "source_hashes_verified": True, "provenance_hashes_verified": True,
            "narration_evidence_verified": True, "visual_frame_count_verified": True,
            "notice": "File identity checks do not prove spoken words, rights or visual relevance; human review is required."}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest")
    args = parser.parse_args()
    result = verify(args.manifest)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
