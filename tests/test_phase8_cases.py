"""Phase 8 acceptance fixtures: every case generates valid production inputs.

These tests pin the contracts the phase8-acceptance workflow relies on:
Shorts reviewed scripts load through the unified controller (Hinglish
included), and Daily News packets/drafts pass the real asset-preparation
validator. No rendering happens here.
"""
import importlib.util
import json
from pathlib import Path

import pytest

from scripts import phase8_cases as cases


def _load(name):
    spec = importlib.util.spec_from_file_location(name, Path("scripts") / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("duration", cases.DURATIONS)
@pytest.mark.parametrize("language", cases.LANGUAGES)
def test_shorts_case_loads_through_controller(tmp_path, duration, language):
    from src import studio_controller as controller

    out = tmp_path / "case"
    summary = cases.shorts_case(duration, language, out)
    assert summary["case"] == cases.case_id("SH", duration, language)
    low, high = cases.WORD_BANDS[("SH", duration, language)]
    assert low <= summary["words"] <= high
    script = json.loads((out / "reviewed_script.json").read_text(encoding="utf-8"))
    assert 4 <= len(script["scenes"]) <= 6
    assert all(scene["say"].strip() for scene in script["scenes"])
    # The controller requires output_destination inside the workspace; the CI
    # workflow generates under build/, while this test generates under tmp.
    request = json.loads((out / "request.json").read_text(encoding="utf-8"))
    request["output_destination"] = "build/phase8"
    (out / "request.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    _root, _request, plan = controller.load_production_request(out / "request.json")
    assert plan["production_mode"] == "general_educational_short"
    assert plan["invocable"] is True


@pytest.mark.parametrize("duration", cases.DURATIONS)
@pytest.mark.parametrize("language", cases.LANGUAGES)
def test_news_case_passes_asset_prep_validation(tmp_path, duration, language):
    prep = _load("prepare_news_short_assets")

    out = tmp_path / "input-news"
    summary = cases.news_case(duration, language, out)
    assert summary["case"] == cases.case_id("NW", duration, language)
    low, high = cases.WORD_BANDS[("NW", duration, language)]
    assert low <= summary["words"] <= high
    packet = json.loads((out / "reviewed_story.json").read_text(encoding="utf-8"))
    draft = json.loads((out / "shorts_script_draft.json").read_text(encoding="utf-8"))
    prep.validate_draft(packet, draft)  # the real production validator; must not raise
    assert packet["language"] == language
    assert draft["language"] == language


def test_case_ids_are_unique():
    ids = [cases.case_id(suite, duration, language)
           for suite in ("SH", "NW")
           for duration in cases.DURATIONS
           for language in cases.LANGUAGES]
    assert len(ids) == len(set(ids)) == 12
