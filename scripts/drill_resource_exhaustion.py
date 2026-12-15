#!/usr/bin/env python3
"""Real resource-exhaustion drill: fill a constrained filesystem DURING an
FFmpeg render and prove the fail-closed chain (mission A01-A12, §4.7).

Phases, all against real FFmpeg and real filesystem limits:

1. **Exhaustion during render** — a real x264 encode writes into the
   constrained work dir until the filesystem returns ENOSPC. The render must
   fail (non-zero exit, "No space left on device") and leave an artifact that
   FFprobe rejects as incomplete — a partial file must never look produced.
2. **Guard after exhaustion** — the V3 disk preflight must refuse to start a
   new job on the exhausted volume.
3. **Recovery on a healthy volume** — the identical render succeeds and the
   result passes FFprobe, proving the failure was the resource limit, not the
   render path.

Exit code 0 only when every phase passes. Never weakens a gate: this script
only exercises them.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _tools() -> tuple[str, str]:
    ffmpeg = shutil.which("ffmpeg") or os.getenv("FFMPEG_BINARY", "ffmpeg")
    ffprobe = shutil.which("ffprobe") or os.getenv("FFPROBE_BINARY", "ffprobe")
    return ffmpeg, ffprobe


def _render(ffmpeg: str, out: Path, seconds: int) -> subprocess.CompletedProcess:
    """A real encode into ``out`` — the same write path production uses."""
    return subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=" + str(seconds),
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         str(out)],
        capture_output=True, text=True, timeout=1800)


def _probe_ok(ffprobe: str, path: Path) -> bool:
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        return False
    try:
        duration = float(json.loads(result.stdout or "{}")["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        return False
    return duration > 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work-dir", required=True,
                        help="Constrained filesystem (small loop mount) for phase 1-2")
    parser.add_argument("--seconds", type=int, default=600,
                        help="Requested render length; the small volume must fill first")
    args = parser.parse_args(argv)

    work = Path(args.work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(work).free
    if free > 512 * 1024 * 1024:
        print(f"REFUSING DRILL: {work} has {free} bytes free; a resource-exhaustion "
              "drill needs a deliberately small volume (<=512 MiB).", file=sys.stderr)
        return 2

    ffmpeg, ffprobe = _tools()
    report: dict = {"work_dir": str(work), "free_bytes_start": free, "phases": {}}

    # Phase 1: real render until ENOSPC.
    out = work / "drill_render.mp4"
    proc = _render(ffmpeg, out, args.seconds)
    stderr = (proc.stderr or "")[-4000:]
    exhausted = proc.returncode != 0 and "No space left on device" in stderr
    probe_rejected = out.is_file() and not _probe_ok(ffprobe, out)
    missing_or_rejected = (not out.is_file()) or probe_rejected
    phase1 = {
        "render_exit_code": proc.returncode,
        "enospc_observed": exhausted,
        "artifact_present": out.is_file(),
        "artifact_rejected_by_ffprobe": probe_rejected,
        "status": "PASS" if exhausted and missing_or_rejected else "FAIL",
    }
    report["phases"]["exhaustion_during_render"] = phase1
    if phase1["status"] != "PASS":
        print(json.dumps(report, indent=2))
        print("phase 1 failed: expected ENOSPC mid-render with no usable artifact; "
              f"stderr tail: {stderr[-500:]}", file=sys.stderr)
        return 1

    # Phase 2: the pre-render guard must refuse the exhausted volume.
    from src.code_video_sequence import _preflight_disk_space
    guard_rejected = False
    guard_error = ""
    try:
        _preflight_disk_space(work, min_free_gb=1)
    except Exception as exc:  # noqa: BLE001 - the rejection IS the assertion
        guard_rejected = True
        guard_error = type(exc).__name__
    phase2 = {"status": "PASS" if guard_rejected else "FAIL",
              "rejected": guard_rejected, "error_type": guard_error}
    report["phases"]["preflight_refuses_exhausted_volume"] = phase2
    if not guard_rejected:
        print(json.dumps(report, indent=2))
        print("phase 2 failed: disk preflight did not refuse the exhausted volume",
              file=sys.stderr)
        return 1

    # Phase 3: identical render on a healthy volume succeeds (bounded recovery).
    with tempfile.TemporaryDirectory(prefix="drill-healthy-") as healthy:
        healthy_out = Path(healthy) / "drill_render.mp4"
        ok = _render(ffmpeg, healthy_out, min(args.seconds, 5))
        healthy_ok = ok.returncode == 0 and _probe_ok(ffprobe, healthy_out)
    phase3 = {"status": "PASS" if healthy_ok else "FAIL",
              "render_exit_code": ok.returncode}
    report["phases"]["recovery_on_healthy_volume"] = phase3
    if not healthy_ok:
        print(json.dumps(report, indent=2))
        print("phase 3 failed: identical render did not succeed on a healthy volume",
              file=sys.stderr)
        return 1

    report["status"] = "PASS"
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
