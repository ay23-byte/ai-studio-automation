"""Real media checkpoint recovery after abrupt sequence interruption."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from core.ffmpeg_utils import ffmpeg_bin, tools_available, probe_streams
from core.review_contract import decode_check
from src.code_video_sequence import assemble, _cache_trusted


def test_real_media_resume_after_interruption(tmp_path):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    audio = tmp_path / "narration.wav"
    subprocess.run([ffmpeg_bin(), "-v", "error", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=2", str(audio)],
                   check=True, timeout=30)
    scenes = [
        dict(kind="wave", title="First", labels=["A"], values=[2], seconds=1),
        dict(kind="bars", title="Second", labels=["B"], values=[3], seconds=1),
    ]
    spec = tmp_path / "scenes.json"
    spec.write_text(json.dumps(scenes), encoding="utf-8")
    cache = tmp_path / "cache"
    output = tmp_path / "final.mp4"
    program = """
import json
import os
import sys
from pathlib import Path
from src import code_video_sequence as sequence
seal = sequence._seal_cache
def interrupt_after_checkpoint(clip):
    seal(clip)
    os._exit(23)
sequence._seal_cache = interrupt_after_checkpoint
sequence.assemble(json.loads(Path(sys.argv[1]).read_text()),
                  sys.argv[2], sys.argv[3], sys.argv[4])
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(spec), str(audio),
         str(output), str(cache)],
        cwd=Path(__file__).resolve().parents[1], timeout=180, check=False)
    assert result.returncode == 23
    assert not output.exists()
    clips = list(cache.glob("*.mp4"))
    assert len(clips) == 1
    completed = clips[0]
    assert _cache_trusted(completed, 1, False)
    original = completed.read_bytes()
    timestamp = completed.stat().st_mtime_ns
    assemble(scenes, audio, output, cache)
    assert completed.read_bytes() == original
    assert completed.stat().st_mtime_ns == timestamp
    assert len(list(cache.glob("*.mp4"))) == 2
    info = probe_streams(output)
    assert info["has_audio"] and info["has_video"]
    assert abs(info["duration_seconds"] - 2) < .12
    assert decode_check(output, duration_seconds=2)["decoded"] is True
