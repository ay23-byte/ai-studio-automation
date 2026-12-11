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
