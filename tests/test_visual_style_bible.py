"""Tests for the dynamic Visual Style Bible & editorial design system."""
import pytest

from core.visual_style_bible import (
    THEMES,
    contrast_ratio,
    ease_in_out_cubic,
    ease_out_back,
    ease_out_cubic,
    ease_out_expo,
    ease_out_quint,
    render_background,
    resolve_style_bible,
)


def test_all_themes_meet_wcag_aa_body_contrast():
    for theme_id, theme in THEMES.items():
        ratio = contrast_ratio(theme["ink"], theme["bg"])
        assert ratio >= 7.0, f"{theme_id} ink/bg contrast too low: {ratio:.2f}"
        panel_ratio = contrast_ratio(theme["ink"], theme["panel"])
        assert panel_ratio >= 6.5, f"{theme_id} ink/panel contrast too low: {panel_ratio:.2f}"


def test_topic_resolution_selects_appropriate_dynamic_themes():
    assert resolve_style_bible("The Silk Road Dynasty", "history")["theme_id"] == "vintage_archival_paper"
    assert resolve_style_bible("How Quantum Computers Work", "science")["theme_id"] == "science_blueprint"
    assert resolve_style_bible("Global GDP Growth and Trade Tariffs", "economics")["theme_id"] == "economic_ledger"
    assert resolve_style_bible("James Webb Deep Space Discoveries", "science")["theme_id"] == "space_cosmos"
    assert resolve_style_bible("Japan Industrial Rebirth", "history")["theme_id"] == "dark_cinematic_editorial"
    assert resolve_style_bible("Breaking Summit Update", pipeline="news")["theme_id"] == "editorial_newsroom"


def test_brand_color_override_respects_contrast_guard():
    # Readable override applies; unreadable dark-on-dark override is ignored.
    good = resolve_style_bible("Test", style_override="dark_cinematic_editorial", brand_colors=["#ff8844"])
    assert good["palette_hex"]["accent"] == "#ff8844"
    bad = resolve_style_bible("Test", style_override="dark_cinematic_editorial", brand_colors=["#101014"])
    assert bad["palette_hex"]["accent"] == resolve_style_bible("Test", style_override="dark_cinematic_editorial")["palette_hex"]["accent"]


def test_easing_functions_are_deterministic_and_bounded_at_endpoints():
    for fn in (ease_out_cubic, ease_out_quint, ease_in_out_cubic, ease_out_expo, ease_out_back):
        assert fn(0.0) == pytest.approx(0.0, abs=1e-6)
        assert fn(1.0) == pytest.approx(1.0, abs=1e-6)
        assert fn(-0.5) == pytest.approx(0.0, abs=1e-6)
        assert fn(1.5) == pytest.approx(1.0, abs=1e-6)


@pytest.mark.parametrize("theme_id", list(THEMES.keys()))
def test_procedural_background_renders_both_aspects(theme_id):
    style = resolve_style_bible("Demo", style_override=theme_id)
    land = render_background(style, (640, 360))
    port = render_background(style, (360, 640))
    assert land.size == (640, 360) and land.mode == "RGB"
    assert port.size == (360, 640) and port.mode == "RGB"
