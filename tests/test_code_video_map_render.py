import xml.etree.ElementTree as ET
import pytest
from src.code_video_map import frame_svg
from src.code_video_svg_render import render_map
from core.ffmpeg_utils import probe_streams, tools_available

def spec():
    return {"title":"Example","source":"https://example.org","seconds":1,
            "points":[{"label":str(i),"lat":i,"lon":i} for i in range(12)]}

def test_landscape_legend():
    root=ET.fromstring(frame_svg(spec(),1))
    for node in root.findall("{http://www.w3.org/2000/svg}text"):
        assert 0<=float(node.attrib["y"])<1080

def _require_cairosvg():
    # cairocffi raises OSError (not ImportError) when libcairo is absent.
    try:
        import cairosvg  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"cairosvg unavailable: {exc}")

def test_map_video(tmp_path):
    _require_cairosvg()
    if not all(tools_available().values()):
        pytest.skip("FFmpeg unavailable")
    output=render_map(spec(),tmp_path/"map.mp4")
    info=probe_streams(output)
    assert info["has_video"] and not info["has_audio"]
    assert (info["width"],info["height"])==(1920,1080)
    assert abs(info["duration_seconds"]-1)<.12

def test_portrait_legend_stays_inside_frame():
    from src.code_video_map import frame_svg
    root=ET.fromstring(frame_svg(spec(),1,vertical=True))
    # Numbered pin annotations also begin with digits. Only legend entries
    # include a period after the item number.
    texts=[node for node in root.findall("{http://www.w3.org/2000/svg}text")
           if node.text and any(node.text.startswith(f"{i}. ") for i in range(1,13))]
    assert len(texts)==12
    # Legend text is inset 12 pixels from its 80-pixel card margin.
    cards = [node for node in root.findall("{http://www.w3.org/2000/svg}rect")
             if node.attrib.get("fill") == "#304c69"]
    assert len(cards) == len(texts)
    for node, card in zip(texts, cards):
        x, y = float(node.attrib["x"]), float(node.attrib["y"])
        cx, cy = float(card.attrib["x"]), float(card.attrib["y"])
        cw, ch = float(card.attrib["width"]), float(card.attrib["height"])
        assert 0 <= cx < cx + cw <= 1080
        assert 0 <= cy < cy + ch <= 1920
        assert x == cx + 12
        assert cy < y < cy + ch

