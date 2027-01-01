"""Opt-in real long-form render and checkpoint recovery acceptance.

Runs only when STUDIO_LONGFORM_ACCEPTANCE=1. Duration defaults to 5 minutes and
can be set with STUDIO_LONGFORM_MINUTES in {5,10,15,20,30}. Artifacts/report are
copied to STUDIO_ACCEPTANCE_ARTIFACT_DIR when that env var is set.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from core.ffmpeg_utils import ffmpeg_bin, probe_streams, tools_available
from core.review_contract import decode_check
from src.code_video_sequence import _cache_trusted, assemble


def _minutes():
    raw = os.environ.get("STUDIO_LONGFORM_MINUTES", "5").strip() or "5"
    minutes = int(raw)
    if minutes not in {5, 10, 15, 20, 30}:
        raise AssertionError(f"Unsupported STUDIO_LONGFORM_MINUTES={raw!r}; expected 5/10/15/20/30")
    return minutes


def _write_report(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


@pytest.mark.skipif(os.environ.get("STUDIO_LONGFORM_ACCEPTANCE") != "1",
                    reason="Explicit opt-in for expensive long-form render")
def test_five_minute_interrupted_documentary(tmp_path):
    """Default 5-minute acceptance; STUDIO_LONGFORM_MINUTES selects 10/15/20/30."""
    pytest.importorskip("PIL")
    assert all(tools_available().values()), "FFmpeg and FFprobe required"

    minutes = _minutes()
    duration_seconds = minutes * 60
    scene_seconds = 60
    scene_count = minutes
    artifact_dir = os.environ.get("STUDIO_ACCEPTANCE_ARTIFACT_DIR")
    artifact_dir = Path(artifact_dir) if artifact_dir else None
    if artifact_dir:
        artifact_dir.mkdir(parents=True, exist_ok=True)

    audio = tmp_path / "narration.wav"
    subprocess.run([ffmpeg_bin(), "-v", "error", "-f", "lavfi",
                    "-i", f"sine=frequency=440:duration={duration_seconds}", str(audio)],
                   check=True, timeout=max(120, duration_seconds // 2))

    scenes = [dict(kind="bars", title=f"Chapter {i+1}",
                   labels=["A", "B"], values=[i + 1, (i % 4) + 2], seconds=scene_seconds)
              for i in range(scene_count)]
    spec = tmp_path / "scenes.json"
    spec.write_text(json.dumps(scenes), encoding="utf-8")
    cache, output = tmp_path / "cache", tmp_path / "film.mp4"

    # Simulate abrupt process termination after the first scene cache is sealed.
    program = r"""
import json, os, sys
from pathlib import Path
from src import code_video_sequence as sequence
seal = sequence._seal_cache
def checkpoint(clip):
    seal(clip)
    os._exit(23)
sequence._seal_cache = checkpoint
sequence.assemble(json.loads(Path(sys.argv[1]).read_text()),
                  sys.argv[2], sys.argv[3], sys.argv[4])
"""
    interrupted = subprocess.run(
        [sys.executable, "-c", program, str(spec), str(audio), str(output), str(cache)],
        cwd=Path(__file__).resolve().parents[1],
        timeout=max(600, duration_seconds * 4),
        check=False,
        capture_output=True,
        text=True,
    )
    assert interrupted.returncode == 23, (
        f"Expected abrupt interruption exit 23, got {interrupted.returncode}.\n"
        f"stdout:\n{interrupted.stdout[-2000:]}\n"
        f"stderr:\n{interrupted.stderr[-2000:]}"
    )
    assert not output.exists(), "Interrupted run must not publish a final output"

    clips = sorted(cache.glob("*.mp4"))
    assert len(clips) == 1, f"Expected exactly one sealed checkpoint clip, found {len(clips)}"
    first = clips[0]
    assert _cache_trusted(first, scene_seconds, False), "Interrupted clip cache receipt must be trusted"
    timestamp = first.stat().st_mtime_ns
    size = first.stat().st_size
    sha_before = hashlib.sha256(first.read_bytes()).hexdigest()

    # Resume: should reuse the first clip and render remaining clips.
    assemble(scenes, audio, output, cache)

    assert first.stat().st_mtime_ns == timestamp, "Resumed run must reuse the first sealed clip"
    assert first.stat().st_size == size, "Resumed run must not rewrite the first sealed clip"
    sha_after = hashlib.sha256(first.read_bytes()).hexdigest()
    assert sha_before == sha_after, "Resumed run changed cached clip bytes"

    all_clips = sorted(cache.glob("*.mp4"))
    assert len(all_clips) == scene_count, f"Expected {scene_count} cached clips, found {len(all_clips)}"
    assert all(_cache_trusted(p, scene_seconds, False) for p in all_clips), "All cached clips must be trusted"

    info = probe_streams(output)
    assert info["has_video"] and info["has_audio"]
    assert abs(info["duration_seconds"] - duration_seconds) <= 0.5
    decode = decode_check(output, duration_seconds=duration_seconds)
    assert decode["decoded"] is True, decode

    report = {
        "status": "PASS",
        "test": "test_five_minute_interrupted_documentary",
        "duration_seconds": duration_seconds,
        "duration_minutes": minutes,
        "scene_count": scene_count,
        "scene_seconds": scene_seconds,
        "interrupted_exit_code": interrupted.returncode,
        "interrupted_resume_passed": True,
        "cache_reused_first_clip": True,
        "cached_clip_count": len(all_clips),
        "cache_first_clip_sha256": sha_after,
        "output_path": str(output),
        "output_bytes": output.stat().st_size,
        "probe": {
            "duration_seconds": info.get("duration_seconds"),
            "width": info.get("width"),
            "height": info.get("height"),
            "video_codec": info.get("video_codec"),
            "audio_codec": info.get("audio_codec"),
        },
        "decode_passed": decode.get("decoded") is True,
        "decode_detail": decode.get("detail"),
    }

    if artifact_dir:
        shutil.copy2(output, artifact_dir / f"longform_{minutes}min_resume.mp4")
        shutil.copy2(first, artifact_dir / "first_scene_reused.mp4")
        (artifact_dir / "interrupted_stdout.log").write_text(interrupted.stdout[-10000:], encoding="utf-8")
        (artifact_dir / "interrupted_stderr.log").write_text(interrupted.stderr[-10000:], encoding="utf-8")
        report["output_path"] = str((artifact_dir / f"longform_{minutes}min_resume.mp4").resolve())
        _write_report(artifact_dir / "longform_acceptance_report.json", report)

    # Also emit report next to output for local runs.
    _write_report(tmp_path / "longform_acceptance_report.json", report)
