import pytest
from core.ffmpeg_utils import probe_streams,tools_available
from src.code_video_svg_render import render_svg

def test_svg_video(tmp_path):
    pytest.importorskip("cairosvg")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    scene=dict(kind="bars",title="Illustration",labels=["A"],values=[2],seconds=1)
    target=render_svg(scene,tmp_path/"clip.mp4",vertical=True)
    info=probe_streams(target)
    assert info["has_video"] and not info["has_audio"]
    assert (info["width"],info["height"])==(1080,1920)
    assert abs(info["duration_seconds"]-1)<.12
