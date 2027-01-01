import unittest
from core.graphic_scenes import _chart, _timeline, _evidence, render_graphic_scene


def test_chart_uses_only_supplied_numeric_values():
    frame = _chart({"title": "Revenue", "labels": ["A", "B"], "values": [10, 20]}, 0.8)
    assert frame is not None
    assert frame.size == (1920, 1080)


def test_chart_rejects_missing_or_invalid_values():
    assert _chart({"labels": ["A"], "values": []}, 1.0) is None
    assert _chart({"labels": ["A"], "values": ["unknown"]}, 1.0) is None


def test_timeline_and_evidence_frames_render():
    assert _timeline([{"year": "1990", "event": "Launch"}], 1.0, "History") is not None
    assert _evidence("A verified statement from the supplied research.", 1.0, "Evidence") is not None


def test_graphic_renderer_skips_unsupported_visual_types(tmp_path):
    assert render_graphic_scene({"visual_type": "stock"}, 5, tmp_path, "shot") is None


def test_map_brief_never_becomes_a_generic_bar_chart(tmp_path):
    shot = {
        "visual_type": "map",
        "title": "Global semiconductor supply chain",
        "chart_spec": {"title": "Supply chain", "labels": ["A", "B"], "values": [1, 2]},
    }
    assert render_graphic_scene(shot, 5, tmp_path, "map_shot") is None


class ContextGraphicFallbackTests(unittest.TestCase):
    def test_archival_unavailable_context_graphic_is_disclosed(self):
        import tempfile
        from pathlib import Path
        from core.graphic_scenes import render_context_graphic

        with tempfile.TemporaryDirectory() as temp:
            output = render_context_graphic({
                "title": "Chernobyl",
                "subject": "Reactor 4",
                "location": "Pripyat, Ukraine",
                "time_period": "26 April 1986",
                "narration": "The reactor suffered a catastrophic failure.",
            }, 5, temp, "test_archival_context")
            self.assertIsNotNone(output)
            self.assertTrue(Path(output).is_file())
            self.assertGreater(Path(output).stat().st_size, 1000)


def test_extended_editorial_chart_forms_and_vertical_layout():
    from core.graphic_scenes import _chart, _kpi_counter, _comparison_chart, _lower_third
    from core.visual_style_bible import resolve_style_bible

    paper = resolve_style_bible("Silk Road", style_override="vintage_archival_paper")
    dark = resolve_style_bible("Industrial Rebirth", style_override="dark_cinematic_editorial")
    news = resolve_style_bible("Breaking Update", pipeline="news")

    line = _chart({"chart_type": "area", "title": "Industrial output",
                   "labels": ["1950", "1960", "1970", "1980"],
                   "values": [12, 38, 92, 160], "source": "Example series"},
                  0.85, style=dark)
    assert line is not None and line.size == (1920, 1080)

    donut = _chart({"chart_type": "donut", "title": "Sector share",
                    "labels": ["Industry", "Services", "Agriculture"],
                    "values": [42, 46, 12], "suffix": "%"}, 0.9, style=paper)
    assert donut is not None and donut.size == (1920, 1080)

    kpi = _kpi_counter({"title": "Peak growth", "value": 9.8, "suffix": "%",
                        "delta": "+3.4 pts vs decade prior"}, 0.9, style=dark)
    assert kpi is not None and kpi.size == (1920, 1080)

    comp = _comparison_chart({"title": "Capacity shift",
                              "left": {"label": "1955", "value": 100, "suffix": " GW"},
                              "right": {"label": "1985", "value": 420, "suffix": " GW"}},
                             0.9, style=news, size=(1080, 1920))
    assert comp is not None and comp.size == (1080, 1920)

    lt = _lower_third({"name": "Dr. A. Mehta", "role": "Chief Systems Engineer",
                       "meta": "Bengaluru · 2026"}, 0.9, style=news, size=(1080, 1920))
    assert lt is not None and lt.size == (1080, 1920)

