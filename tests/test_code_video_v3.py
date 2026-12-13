import pytest
from core.code_video_v3 import validate, frame

def scene():
    return dict(kind="wave",title="Wave",labels=["frequency"],values=[2],seconds=2)

@pytest.mark.parametrize("key,value",[("kind","python"),("seconds",float("nan")),("seconds",100),("values",[True]),("title",""),("labels",["a","b"])])
def test_reject_invalid(key,value):
    s=scene()
    s[key]=value
    with pytest.raises(ValueError):
        validate(s)

def test_extra_field_rejected():
    with pytest.raises(ValueError):
        validate(dict(scene(),command="anything"))

@pytest.mark.parametrize("kind",["wave","bars","timeline","orbit"])
def test_motion(kind):
    pytest.importorskip("PIL")
    s=dict(scene(),kind=kind)
    validate(s)
    assert frame(s,0,(640,360)).tobytes()!=frame(s,.25,(640,360)).tobytes()

@pytest.mark.parametrize("kind",["line","chart","text","diagram"])
def test_new_kind_motion(kind):
    # §6.4: line charts, text explanations and diagrams animate and validate.
    pytest.importorskip("PIL")
    s=dict(scene(),kind=kind,labels=["Alpha","Beta","Gamma"],values=[1,2,3])
    validate(s)
    assert frame(s,0,(640,360)).tobytes()!=frame(s,1,(640,360)).tobytes()

def test_real_render_line_and_text(tmp_path):
    from core.code_video_v3 import render
    from core.ffmpeg_utils import probe_streams, tools_available
    if not all(tools_available().values()):
        pytest.skip("FFmpeg/FFprobe unavailable")
    for kind in ("line", "text"):
        s=dict(scene(),kind=kind,labels=["Alpha","Beta","Gamma"],
               values=[1,2,3],seconds=1)
        target=render(s,tmp_path/f"{kind}.mp4")
        info=probe_streams(target)
        assert info["has_video"] and not info["has_audio"]
        assert abs(info["duration_seconds"]-1)<0.15
