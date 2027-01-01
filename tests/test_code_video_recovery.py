import pytest
from src.code_video_recovery import recover_clip

def test_retry(tmp_path):
    target=tmp_path/"clip.mp4"
    calls=[]
    def produce(path):
        calls.append(path)
        path.write_bytes(b"bad" if len(calls)==1 else b"good")
    recover_clip(target,produce,lambda p:p.read_bytes()==b"good",index=0)
    assert len(calls)==2
    assert target.read_bytes()==b"good"

def test_failure_preserves_cache(tmp_path):
    target=tmp_path/"clip.mp4"
    target.write_bytes(b"old")
    def produce(path):
        path.write_bytes(b"partial")
        raise RuntimeError("render failed")
    with pytest.raises(RuntimeError,match="Scene 3 failed after 2 attempts"):
        recover_clip(target,produce,lambda p:True,index=2)
    assert target.read_bytes()==b"old"
    assert list(tmp_path.iterdir())==[target]


def test_abrupt_process_exit_preserves_cache_and_allows_retry(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"previous-valid-cache")
    root = Path(__file__).resolve().parents[1]
    program = """
import os
import sys
from pathlib import Path
from src.code_video_recovery import recover_clip

def produce(candidate):
    candidate.write_bytes(b'incomplete-render')
    os._exit(23)

recover_clip(Path(sys.argv[1]), produce, lambda p: True, index=0)
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(target)],
        cwd=root, timeout=20, check=False)
    assert result.returncode == 23
    assert target.read_bytes() == b"previous-valid-cache"
    recover_clip(target, lambda p: p.write_bytes(b"new-valid-cache"),
                 lambda p: p.read_bytes() == b"new-valid-cache", index=0)
    assert target.read_bytes() == b"new-valid-cache"
