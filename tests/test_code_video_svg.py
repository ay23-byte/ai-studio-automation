import xml.etree.ElementTree as ET
import pytest
from src.code_video_svg import frame_svg

def scene():
    return dict(kind="bars",title="A & B",labels=["<test>"],values=[3],seconds=4)

def test_svg_motion_and_xml():
    first=frame_svg(scene(),0)
    last=frame_svg(scene(),1,vertical=True)
    assert ET.fromstring(first).attrib["width"]=="1920"
    assert ET.fromstring(last).attrib["width"]=="1080"
    assert "&lt;test&gt;" in last
    assert first!=frame_svg(scene(),1)

def test_invalid_progress():
    with pytest.raises(ValueError):
        frame_svg(scene(),float("nan"))
