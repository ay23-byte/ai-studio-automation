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
