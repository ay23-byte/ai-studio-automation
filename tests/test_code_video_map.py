import xml.etree.ElementTree as ET
import pytest
from src.code_video_map import frame_svg,validate

def spec():
    return {"title":"Example route","source":"https://example.org/map","seconds":4,"points":[{"label":"A & B","lat":10,"lon":20},{"label":"C","lat":30,"lon":40}]}

def test_progress():
    a=frame_svg(spec(),0)
    b=frame_svg(spec(),1)
    ET.fromstring(b)
    assert a!=b
    assert "A &amp; B" in b
    assert "example.org" in b

def test_bad_coordinates():
    s=spec()
    s["points"][0]["lat"]=91
    with pytest.raises(ValueError):
        validate(s)

def test_final_destination_is_readable_before_clip_ends():
    s=spec()
    assert "2. C" not in frame_svg(s,0.25)
    assert "2. C" in frame_svg(s,0.75)
    assert frame_svg(s,0.75)==frame_svg(s,1)
