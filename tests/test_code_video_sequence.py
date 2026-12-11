import subprocess
import pytest
from core.ffmpeg_utils import ffmpeg_bin, tools_available, probe_streams
from src.code_video_sequence import plan, assemble

def scene(kind="wave"):
    return dict(kind=kind,title="Science",labels=["A"],values=[2],seconds=2)

def test_frame_allocation():
    result=plan([scene(),scene(),scene()], 7.13)
    assert sum(round(s["seconds"]*24) for s in result)==round(7.13*24)

def test_reject_impossible_timing():
    with pytest.raises(ValueError):
        plan([scene(),scene()],1)

@pytest.mark.parametrize("vertical",[False,True])
def test_real_narrated_sequence(tmp_path,vertical):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    audio=tmp_path/"narration.wav"
    subprocess.run([ffmpeg_bin(),"-v","error","-f","lavfi","-i","sine=frequency=440:duration=2",str(audio)],check=True,timeout=30)
    cache=tmp_path/"cache"
    output=tmp_path/"final.mp4"
    assemble([scene(),scene("bars")],audio,output,cache,vertical=vertical)
    info=probe_streams(output)
    assert info["has_audio"] and info["has_video"]
    assert abs(info["duration_seconds"]-2)<.12
    assert (info["width"],info["height"])==((1080,1920) if vertical else (1920,1080))
    before={p.name:p.stat().st_mtime_ns for p in cache.glob("*.mp4")}
    assert len(before)==2
    assemble([scene(),scene("bars")],audio,output,cache,vertical=vertical)
    assert before=={p.name:p.stat().st_mtime_ns for p in cache.glob("*.mp4")}
