import pytest

from core.documentary_visual_production import route_visual_beat, validate_visual_production


def test_routes_science_mechanism_to_animation():
    result = route_visual_beat({
        "visual_type": "diagram", "subject": "Lorentz force on a moving charge",
        "narration_anchor": "The magnetic field bends the charged particle.",
        "claim_refs": ["C-12"],
    }, "physics")
    assert result["production_route"] == "manim_or_explainer"
    assert result["requires_original_animation"] is True
    assert result["no_silent_generic_fallback"] is True


def test_archival_route_requires_item_level_provenance_and_rights():
    result = route_visual_beat({"visual_type": "archival", "subject": "1940s Kolkata street"})
    assert result["production_route"] == "verified_archival_media"
    assert "source_page_url" in result["asset_requirements"]
    assert "rights_statement" in result["asset_requirements"]


def test_map_and_chart_are_not_allowed_to_invent_evidence():
    map_result = route_visual_beat({"visual_type": "map", "subject": "1947 partition borders"})
    chart_result = route_visual_beat({"visual_type": "chart", "subject": "annual temperature anomalies"})
    assert "time_period_or_current_date" in map_result["asset_requirements"]
    assert "structured_source_values" in chart_result["asset_requirements"]


def test_placeholder_prompts_are_rejected():
    with pytest.raises(ValueError, match="placeholder"):
        route_visual_beat({"visual_type": "stock", "visual_prompt": "Insert footage here"})


def test_placeholder_prompts_with_scene_content_are_cleaned_not_killed():
    from core.documentary_visual_production import clean_visual_prompt
    cleaned = route_visual_beat({
        "visual_type": "stock",
        "visual_prompt": "stock footage of the 1990 Hubble deployment from Shuttle Discovery",
    })
    assert "stock footage" not in cleaned["visual_prompt"]
    assert "footage of the 1990 Hubble deployment" in cleaned["visual_prompt"]

    searched = route_visual_beat({
        "visual_type": "stock",
        "visual_prompt": "Search query: Hubble Space Telescope servicing mission repair",
    })
    assert "search query" not in searched["visual_prompt"].lower()
    assert "Hubble Space Telescope servicing mission repair" in searched["visual_prompt"]

    # Garbage-only prompts still fail closed (no scene content to salvage).
    with pytest.raises(ValueError, match="placeholder"):
        route_visual_beat({"visual_type": "stock", "visual_prompt": "lorem ipsum dolor sit amet"})
    assert clean_visual_prompt("A placeholder image for the mirror diagram") == "A for the mirror diagram" or \
        "placeholder" not in clean_visual_prompt("A placeholder image for the mirror diagram").lower()


def test_generic_empty_visual_is_rejected():
    with pytest.raises(ValueError, match="specific subject"):
        route_visual_beat({"visual_type": "stock"})


def test_valid_footage_record_passes_metadata_gate():
    shot = {"shot_id": "s1", "visual_type": "location", "subject": "Chandrayaan launch pad",
            "narration_anchor": "The rocket stood on the launch pad."}
    asset = {"provider": "NASA", "asset_id": "nasa-1", "page_url": "https://example.org/item/1",
             "title": "Launch pad", "licence": "NASA Media Usage Guidelines",
             "creator": "NASA", "sha256": "a" * 64}
    report = validate_visual_production([shot], {"s1": [asset]})
    assert report["status"] == "PASS"
    assert report["summary"]["coverage_ratio"] == 1.0


def test_missing_asset_fails_shot_coverage():
    report = validate_visual_production([{"shot_id": "s1", "visual_type": "location", "subject": "launch"}])
    assert report["status"] == "FAIL"
    assert report["shots"][0]["status"] == "FAIL"
    assert any(issue["code"] == "missing_asset" for issue in report["issues"])


def test_archival_asset_without_rights_fails_closed():
    shot = {"shot_id": "archive-1", "visual_type": "archival", "subject": "historical factory",
            "narration_anchor": "Factories expanded during the war."}
    asset = {"provider": "Internet Archive", "page_url": "https://example.org/item/2",
             "creator": "Unknown"}
    report = validate_visual_production([shot], {"archive-1": [asset]})
    assert report["status"] == "FAIL"
    assert any(issue["code"] == "incomplete_rights_record" for issue in report["issues"])


def test_unknown_claim_reference_is_reported():
    shot = {"shot_id": "s1", "visual_type": "location", "subject": "test",
            "claim_refs": ["C-999"], "narration_anchor": "A test sentence."}
    asset = {"provider": "Commons", "page_url": "https://example.org/asset"}
    report = validate_visual_production([shot], {"s1": [asset]}, known_claim_ids={"C-1"})
    assert any(issue["code"] == "unknown_claim_refs" for issue in report["issues"])


def test_duplicate_assets_are_reported_without_hiding_coverage():
    shots = [
        {"shot_id": "s1", "visual_type": "location", "subject": "one", "narration_anchor": "One."},
        {"shot_id": "s2", "visual_type": "location", "subject": "two", "narration_anchor": "Two."},
    ]
    asset = {"provider": "Commons", "page_url": "https://example.org/asset", "sha256": "b" * 64}
    report = validate_visual_production(shots, {"s1": [asset], "s2": [asset]})
    assert report["summary"]["duplicate_asset_hash_count"] == 1
    assert report["status"] == "REVIEW"


def test_ai_reconstruction_requires_visible_disclosure():
    shot = {"shot_id": "s1", "visual_type": "ai_reconstruction", "subject": "ancient city",
            "narration_anchor": "The city was built beside the river."}
    asset = {"provider": "local_generator", "page_url": "generated-locally://asset", "title": "Reconstruction"}
    report = validate_visual_production([shot], {"s1": [asset]})
    assert any(issue["code"] == "undisclosed_reconstruction" for issue in report["issues"])
