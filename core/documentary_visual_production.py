"""Stage 3 documentary visual routing and shot-level acceptance contracts.

This module is deliberately deterministic and offline-safe. It selects the visual
medium from editorial metadata; it does not invent assets, source records, chart
values, map boundaries, or animation renders.
"""
from __future__ import annotations

import re
from collections import Counter

ROUTES = {
    "map": ("map", "Geographic claims require a dated, geographically grounded map."),
    "chart": ("sourced_data_graphic", "Charts require structured, source-linked numeric values."),
    "timeline": ("verified_timeline", "Timeline events and dates must come from verified claims."),
    "document": ("source_page_capture", "Show the actual captured source; never fabricate document text."),
    "archival": ("verified_archival_media", "Use identifiable dated archival items with item-level rights metadata."),
    "diagram": ("manim_or_explainer", "Use Manim for equations and mechanisms; otherwise a labelled explainer graphic."),
    "location": ("real_location_footage", "Prefer footage of the named real place and time context."),
    "person": ("verified_person_media", "Use attributable photographs or footage; do not synthesize testimony."),
    "interview": ("verified_interview", "Only genuine recorded interviews are acceptable."),
    "presenter": ("presenter_accent", "Presenter footage is an accent, never the primary coverage."),
    "ai_reconstruction": ("disclosed_reconstruction", "Label reconstruction visibly; never imply it is evidence."),
    "stock": ("subject_specific_footage", "Stock is acceptable only when it depicts the exact narrated subject."),
}
_PLACEHOLDER = re.compile(
    r"\b(?:placeholder|lorem ipsum|insert (?:image|video|footage)|stock footage|"
    r"search (?:query|keyword)|visual goes here|coming soon)\b", re.I
)
_ALLOWED_ROUTES = {value[0] for value in ROUTES.values()}

# Deterministic salvage for prompts that embed build instructions instead of a
# scene: remove exactly the banned constructs, then re-validate. A prompt that
# is ONLY placeholder text (or still matches after cleaning) keeps failing
# closed. (run29 died on a storyboard prompt containing one of these phrases.)
_PLACEHOLDER_FIXES = (
    (re.compile(r"\bsearch\s+(?:queries|query|keywords|keyword)\b\s*[:\-\u2013]?\s*", re.I), ""),
    (re.compile(r"\bstock\s+footage\b", re.I), "footage"),
    (re.compile(r"\binsert\s+(?:an?\s+)?(?:image|video|footage)(?:\s+of)?\b\s*", re.I), ""),
    (re.compile(r"\bvisual\s+goes\s+here\b\s*[:\-\u2013]?\s*", re.I), ""),
    (re.compile(r"\bcoming\s+soon\b\s*[:\-\u2013]?\s*", re.I), ""),
    (re.compile(r"\bplaceholder\s+(?:image|video|footage)?\s*(?:for)?\s*", re.I), ""),
)


def clean_visual_prompt(prompt) -> str:
    """Remove placeholder/search-instruction phrases from a visual prompt.

    Returns the cleaned text (whitespace-normalised); constructs that carry no
    scene content (lorem ipsum) are left in place so the caller's validation
    still rejects them.
    """
    text = str(prompt or "")
    for pattern, replacement in _PLACEHOLDER_FIXES:
        text = pattern.sub(replacement, text)
    return " ".join(text.split())


def _list(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def route_visual_beat(beat: dict, category: str = "general") -> dict:
    """Attach an explicit medium, rationale and evidence contract to one storyboard beat."""
    if not isinstance(beat, dict):
        raise ValueError("A visual beat must be an object.")
    item = dict(beat)
    kind = str(item.get("visual_type") or "stock").strip().lower()
    if kind not in ROUTES:
        kind = "stock"
    route, rationale = ROUTES[kind]
    category = str(category or "general").strip().lower()
    anchor = str(item.get("narration_anchor") or item.get("anchor") or "").strip()
    claims = _list(item.get("claim_refs"))
    prompt = str(item.get("visual_prompt") or item.get("prompt") or item.get("description") or "").strip()
    subject = str(item.get("subject") or "").strip()
    if not prompt and not subject:
        raise ValueError("Visual beat needs a specific subject or visual prompt; generic filler is not allowed.")
    if _PLACEHOLDER.search(prompt):
        cleaned = clean_visual_prompt(prompt)
        salvageable = (not _PLACEHOLDER.search(cleaned)
                       and len(cleaned.split()) >= 3 and len(cleaned) >= 12)
        if not salvageable:
            raise ValueError("Visual prompt contains placeholder or search-query text.")
        print(f"NOTE: visual prompt cleaned of placeholder/search-query text: "
              f"{prompt!r} -> {cleaned!r}")
        prompt = cleaned
    # The routed beat must carry the validated (and, if salvaged, cleaned)
    # prompt downstream — not the original build-instruction text.
    item["visual_prompt"] = prompt
    requirements = ["narration_anchor", "visual_subject"]
    if kind in {"archival", "document", "chart", "map", "timeline", "person", "interview"}:
        requirements.extend(["source_page_url", "creator_or_holding_institution", "rights_statement"])
    if kind == "chart":
        requirements.append("structured_source_values")
    if kind == "map":
        requirements.append("time_period_or_current_date")
    if kind == "ai_reconstruction":
        requirements.append("visible_reconstruction_disclosure")
    item.update({
        "visual_type": kind,
        "production_route": route,
        "route_rationale": rationale,
        "production_category": category,
        "narration_anchor": anchor,
        "claim_refs": claims,
        "asset_requirements": requirements,
        "requires_original_animation": route == "manim_or_explainer",
        "requires_disclosure": kind == "ai_reconstruction",
        "fallback_policy": "needs_manual_review",
        "no_silent_generic_fallback": True,
    })
    return item


def validate_visual_production(shot_plan: list[dict], assets_by_shot: dict[str, list[dict]] | None = None,
                               *, known_claim_ids: set[str] | None = None) -> dict:
    """Audit shot coverage, source metadata, rights, duplicates and special evidence rules.

    This is a deterministic pre-edit audit. It cannot prove that pixels depict the
    narration, that a source is authentic, or that a rights statement is legally valid.
    """
    assets_by_shot = assets_by_shot or {}
    known_claim_ids = set(known_claim_ids or ())
    rows, issues, hashes = [], [], Counter()
    for index, shot in enumerate(shot_plan or [], 1):
        if not isinstance(shot, dict):
            issues.append({"level": "error", "shot": index, "code": "invalid_shot", "message": "Shot must be an object."})
            continue
        sid = str(shot.get("shot_id") or f"shot_{index:04d}")
        kind = str(shot.get("visual_type") or "stock").lower()
        routed = route_visual_beat(shot, shot.get("category", "general"))
        assets = assets_by_shot.get(sid) or []
        shot_issues = []
        anchor = str(shot.get("narration_anchor") or shot.get("anchor") or "").strip()
        if not anchor:
            shot_issues.append(("review", "missing_narration_anchor", "No explicit narration anchor; timing falls back to approximate section distribution."))
        if known_claim_ids:
            unknown = sorted(set(_list(shot.get("claim_refs"))) - known_claim_ids)
            if unknown:
                shot_issues.append(("error", "unknown_claim_refs", "Unknown claim references: " + ", ".join(unknown)))
        if not assets:
            shot_issues.append(("error", "missing_asset", "No acquired visual asset is attached to this shot."))
        for asset_index, asset in enumerate(assets, 1):
            if not isinstance(asset, dict):
                shot_issues.append(("error", "invalid_asset_record", f"Asset {asset_index} metadata must be an object."))
                continue
            asset_id = str(asset.get("asset_id") or asset.get("id") or f"{sid}:{asset_index}")
            page = str(asset.get("page_url") or asset.get("source_page_url") or "").strip()
            creator = str(asset.get("creator") or asset.get("creator_or_holding_institution") or "").strip()
            licence = str(asset.get("licence") or asset.get("rights_statement") or "").strip()
            provider = str(asset.get("provider") or "").strip()
            if not provider or not page:
                shot_issues.append(("error", "missing_provenance", f"Asset {asset_id} lacks provider or item/source page URL."))
            if kind in {"archival", "document", "chart", "map", "timeline", "person", "interview"}:
                if not creator or not licence:
                    shot_issues.append(("error", "incomplete_rights_record", f"Evidence-sensitive asset {asset_id} lacks creator/holding institution or rights statement."))
            if kind == "chart" and not (asset.get("source_values") or shot.get("chart_spec")):
                shot_issues.append(("error", "chart_without_source_values", f"Chart asset {asset_id} has no structured sourced values."))
            if kind == "ai_reconstruction" and not (asset.get("disclosure") or shot.get("disclosure")):
                shot_issues.append(("error", "undisclosed_reconstruction", f"Reconstruction asset {asset_id} is not explicitly disclosed."))
            digest = str(asset.get("sha256") or asset.get("content_hash") or "").strip().lower()
            if digest:
                hashes[digest] += 1
            if _PLACEHOLDER.search(str(asset.get("title") or asset.get("description") or "")):
                shot_issues.append(("error", "placeholder_asset", f"Asset {asset_id} appears to be a placeholder."))
        rows.append({
            "shot_id": sid, "visual_type": kind, "production_route": routed["production_route"],
            "asset_count": len(assets), "narration_anchor_present": bool(anchor),
            "claim_refs": _list(shot.get("claim_refs")),
            "status": "FAIL" if any(level == "error" for level, _, _ in shot_issues) else ("REVIEW" if shot_issues else "PASS"),
            "issues": [{"level": level, "code": code, "message": message} for level, code, message in shot_issues],
        })
        for level, code, message in shot_issues:
            issues.append({"level": level, "shot_id": sid, "code": code, "message": message})
    duplicate_hashes = sorted(digest for digest, count in hashes.items() if count > 1)
    for digest in duplicate_hashes:
        issues.append({"level": "warning", "code": "reused_asset", "message": f"Asset content hash {digest[:16]}… is used more than once."})
    summary = {
        "shot_count": len(rows),
        "covered_shots": sum(row["asset_count"] > 0 for row in rows),
        "coverage_ratio": round(sum(row["asset_count"] > 0 for row in rows) / max(1, len(rows)), 4),
        "pass_count": sum(row["status"] == "PASS" for row in rows),
        "review_count": sum(row["status"] == "REVIEW" for row in rows),
        "fail_count": sum(row["status"] == "FAIL" for row in rows),
        "duplicate_asset_hash_count": len(duplicate_hashes),
    }
    report = {
        "schema_version": 1, "stage": "documentary_visual_production",
        "status": "FAIL" if summary["fail_count"] else ("REVIEW" if summary["review_count"] or duplicate_hashes else "PASS"),
        "summary": summary, "shots": rows, "issues": issues,
        "limitations": [
            "Metadata checks do not prove that footage visually matches the narration.",
            "Automated checks do not prove archival authenticity, factual accuracy or legal rights.",
            "Semantic screening and human editorial inspection remain required before release.",
        ],
        "release_authorized": False,
    }
    return report
