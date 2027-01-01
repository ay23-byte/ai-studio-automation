import pytest
from core.ffmpeg_utils import probe_streams,tools_available
from src.code_video_svg_render import render_svg

def _require_cairosvg():
    # cairocffi raises OSError (not ImportError) when libcairo is absent.
    try:
        import cairosvg  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"cairosvg unavailable: {exc}")

def test_svg_video(tmp_path):
    _require_cairosvg()
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    scene=dict(kind="bars",title="Illustration",labels=["A"],values=[2],seconds=1)
    target=render_svg(scene,tmp_path/"clip.mp4",vertical=True)
    info=probe_streams(target)
    assert info["has_video"] and not info["has_audio"]
    assert (info["width"],info["height"])==(1080,1920)
    assert abs(info["duration_seconds"]-1)<.12

@pytest.mark.parametrize("kind",["line","text","diagram"])
def test_svg_video_new_kinds(tmp_path,kind):
    # §6.4: the new SVG kinds must encode to real playable media too.
    _require_cairosvg()
    if not all(tools_available().values()):
        pytest.skip("FFmpeg required")
    scene=dict(kind=kind,title="Vector graphic",labels=["Alpha","Beta"],
               values=[1,2],seconds=1)
    target=render_svg(scene,tmp_path/f"{kind}.mp4",vertical=True)
    info=probe_streams(target)
    assert info["has_video"] and not info["has_audio"]
    assert (info["width"],info["height"])==(1080,1920)
    assert abs(info["duration_seconds"]-1)<.12
