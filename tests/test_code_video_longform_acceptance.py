"""Opt-in real five-minute render and checkpoint recovery acceptance."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from core.ffmpeg_utils import ffmpeg_bin, tools_available, probe_streams
from core.review_contract import decode_check
from src.code_video_sequence import assemble, _cache_trusted


@pytest.mark.skipif(os.environ.get("STUDIO_LONGFORM_ACCEPTANCE") != "1",
                    reason="Explicit opt-in for expensive five-minute render")
def test_five_minute_interrupted_documentary(tmp_path):
    pytest.importorskip("PIL")
    assert all(tools_available().values()), "FFmpeg and FFprobe required"
    audio = tmp_path / "narration.wav"
    subprocess.run([ffmpeg_bin(), "-v", "error", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=300", str(audio)],
                   check=True, timeout=60)
    scenes = [dict(kind="bars", title=f"Chapter {i+1}",
                   labels=["A", "B"], values=[i+1, 2], seconds=60)
              for i in range(5)]
    spec = tmp_path / "scenes.json"
    spec.write_text(json.dumps(scenes), encoding="utf-8")
    cache, output = tmp_path / "cache", tmp_path / "film.mp4"
    program = """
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
    result = subprocess.run(
        [sys.executable, "-c", program, str(spec), str(audio),
         str(output), str(cache)],
        cwd=Path(__file__).resolve().parents[1], timeout=1000, check=False)
    assert result.returncode == 23
    assert not output.exists()
    clips = list(cache.glob("*.mp4"))
    assert len(clips) == 1
    first = clips[0]
    assert _cache_trusted(first, 60, False)
    timestamp = first.stat().st_mtime_ns
    assemble(scenes, audio, output, cache)
    assert first.stat().st_mtime_ns == timestamp
    assert len(list(cache.glob("*.mp4"))) == 5
    assert all(_cache_trusted(p, 60, False) for p in cache.glob("*.mp4"))
    info = probe_streams(output)
    assert info["has_video"] and info["has_audio"]
    assert abs(info["duration_seconds"] - 300) <= .12
    assert decode_check(output, duration_seconds=300)["decoded"] is True
