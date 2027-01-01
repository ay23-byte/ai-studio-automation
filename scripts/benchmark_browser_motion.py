"""Render the same vertical comparison via each installed engine on Linux."""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = {
    "visual_type": "comparison",
    "comparison_spec": {
        "title": "The echo returns",
        "left": {"label": "Outward", "value": 170, "suffix": " m"},
        "right": {"label": "Round trip", "value": 340, "suffix": " m"},
        "kicker": "SOUND  /  DISTANCE",
    },
}


def run_case(directory, driver):
    sys.path.insert(0, str(ROOT))
    from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin
    from core.graphic_scenes import render_graphic_scene

    os.environ["STUDIO_MOTION_ENGINE"] = driver
    clip = render_graphic_scene(SPEC, 3, directory, driver, vertical=True)
    if not clip:
        raise RuntimeError(f"{driver} failed to render")
    meta = json.loads(clip.with_suffix(".mp4.source.json").read_text(encoding="utf8"))
    if meta.get("motion_engine", "native") != driver:
        raise RuntimeError(f"{driver} did not run. Fallback excluded from benchmark")
    probe = json.loads(subprocess.check_output([
        ffprobe_bin(), "-v", "error", "-show_streams", "-of", "json", str(clip)
    ], timeout=30))["streams"][0]
    if (probe["width"], probe["height"], probe["nb_frames"], probe["avg_frame_rate"]) != (1080, 1920, "90", "30/1"):
        raise RuntimeError("Unexpected frame count, size or rate")
    result = subprocess.check_output([
        ffmpeg_bin(), "-v", "error", "-xerror", "-i", str(clip), "-vf", "scale=96:160",
        "-f", "framemd5", "-"
    ], timeout=90)
    hashes = {line.split(b",")[-1] for line in result.splitlines() if not line.startswith(b"#")}
    if len(hashes) < 10:
        raise RuntimeError("Too few distinct decoded frames")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case", choices=["native", "motion-canvas", "hyperframes"])
    args = parser.parse_args()
    if args.case:
        run_case(args.output, args.case)
        return
    import resource
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for driver in ("native", "motion-canvas", "hyperframes"):
        start = time.monotonic()
        child = subprocess.Popen([sys.executable, __file__, str(args.output), "--case", driver])
        _, status, usage = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
        results.append({"engine": driver, "returncode": child.returncode,
                        "wall_seconds": round(time.monotonic()-start, 2),
                        "cpu_seconds": round(usage.ru_utime+usage.ru_stime, 2),
                        "peak_process_rss_mib": round(usage.ru_maxrss/1024, 1)})
        (args.output / "results.json").write_text(json.dumps(results, indent=2), encoding="utf8")
    if any(row["returncode"] for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
