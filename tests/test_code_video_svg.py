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

@pytest.mark.parametrize("kind",["line","chart","text","diagram"])
def test_new_kinds_render_valid_escaped_animated_svg(kind):
    # §6.4: line charts, text panels and diagrams render as safe,
    # animated, XML-escaped SVG without external resources.
    s=dict(kind=kind,title="A & B",labels=["<one>","two"],values=[1,2],seconds=4)
    svg=frame_svg(s,1)
    root=ET.fromstring(svg)
    assert root.attrib["width"]=="1920"
    assert "&lt;one&gt;" in svg
    assert "http" not in svg.replace('xmlns="http://www.w3.org/2000/svg"', "")
    assert frame_svg(s,0)!=svg
