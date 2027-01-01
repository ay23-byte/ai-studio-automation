"""Deterministic per-scene visual relevance (Phase 7: visual relevance).

The paid-model path for "every scene relevant" is semantic vision screening;
it stays optional and off by default (extra model usage, zero-expenditure
policy). This module provides the free, honest, automated half:

* every scene's chosen asset (from the shorts asset manifest) is scored for
  subject relevance against the scene's own search brief (keywords + visual
  prompt + spoken line) using the same token rules the retrieval layer ranked
  candidates with (``core.footage_sources._subject_relevance`` semantics —
  generic footage words never count as subject matches);
* a locally generated fallback card is relevant by construction (it is drawn
  from the scene's own text) and is recorded as such, never as a provider hit;
* the aggregate report is written in the scorecard's ``semantic_qa`` shape so
  the ``visual_relevance_storytelling`` category is *measured* by a declared
  deterministic method instead of staying unmeasured — the ``method`` field
  says exactly what was measured (metadata/brief overlap at selection
  evidence level), and human review remains mandatory for true visual
  judgement.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPORT_SCHEMA = "studio.visual_relevance_report.v1"
METHOD = "deterministic_subject_overlap_v1"

_TOKEN_SPLIT = re.compile(r"[^\w]+", re.UNICODE)
# Same semantics as footage_sources: words that describe the *kind* of footage
# never count as a subject match.
_GENERIC_QUERY_WORDS = frozenset({
    "archival", "archive", "archives", "newsreel", "newsreels", "historical", "historic", "history",
    "film", "films", "footage", "period", "old", "vintage", "genuine", "authentic", "real",
    "stock", "clip", "clips", "video", "image", "photo", "scene", "shot",
})
STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "in", "on", "at", "to", "for", "with", "from", "by",
    "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these", "those",
    "how", "what", "why", "when", "into", "about", "as", "his", "her", "their",
})
MIN_SUBJECT_OVERLAP = 1


def _tokens(text) -> set[str]:
    words = {word.casefold() for word in _TOKEN_SPLIT.split(str(text or "")) if word.strip()}
    return {word for word in words if len(word) > 1} - STOPWORDS


def scene_brief_tokens(scene: dict) -> set[str]:
    """Subject tokens of the scene: visual prompt, keywords and the spoken line."""
    parts = [scene.get("image"), " ".join(scene.get("keywords") or []), scene.get("say")]
    tokens: set[str] = set()
    for part in parts:
        tokens |= _tokens(part)
    return tokens - _GENERIC_QUERY_WORDS


def asset_tokens(metadata: dict) -> set[str]:
    """Subject tokens of the chosen asset's recorded metadata."""
    tokens: set[str] = set()
    for field in ("title", "description", "tags", "creator", "asset_title"):
        value = metadata.get(field)
        if isinstance(value, list):
            value = " ".join(str(item) for item in value)
        tokens |= _tokens(value)
    return tokens - _GENERIC_QUERY_WORDS


def score_scene(scene: dict, asset: dict | None) -> dict:
    """Score one scene's asset relevance; returns the per-scene evidence row."""
    brief = scene_brief_tokens(scene)
    asset_type = str((asset or {}).get("asset_type") or "").casefold()
    acquired_via = str((asset or {}).get("acquired_via") or (asset or {}).get("provider") or "").casefold()
    if not brief:
        return {"scene": (asset or {}).get("scene"), "relevant": False,
                "method": METHOD, "reason": "scene brief has no subject tokens"}
    if "fallback" in acquired_via or "explainer" in acquired_via or "card" in asset_type:
        # Drawn from this scene's own text: relevant by construction, recorded
        # honestly as a local fallback (the fallback-share gate limits usage).
        return {"scene": (asset or {}).get("scene"), "relevant": True,
                "method": "fallback_card_from_scene_text",
                "subject_overlap": None, "brief_tokens": sorted(brief)[:12]}
    found = asset_tokens((asset or {}).get("metadata") or {})
    overlap = sorted(brief & found)
    relevant = len(overlap) >= MIN_SUBJECT_OVERLAP
    return {"scene": (asset or {}).get("scene"), "relevant": relevant, "method": METHOD,
            "subject_overlap": overlap[:8],
            "brief_tokens": sorted(brief)[:12], "asset_tokens": sorted(found)[:12],
            "reason": "" if relevant else "no subject token of the scene brief appears in the asset metadata"}


def report(scenes: list[dict], assets: list[dict | None]) -> dict:
    """Build the scorecard-shaped relevance report for all scenes."""
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Expected a non-empty scene list")
    if not isinstance(assets, list) or len(assets) != len(scenes):
        raise ValueError("Exactly one asset record per scene is required")
    rows = [score_scene(scene, asset) for scene, asset in zip(scenes, assets)]
    passed = sum(1 for row in rows if row["relevant"])
    return {
        "schema": REPORT_SCHEMA,
        "method": METHOD,
        "shot_count": len(scenes),
        "pass_count": passed,
        "relevant": passed,
        "pass_ratio": round(passed / len(scenes), 4),
        "rows": rows,
        "notice": ("Deterministic brief/asset overlap measured at selection-evidence level; "
                   "not semantic vision screening. Human review remains mandatory before release."),
    }


def build_report_from_manifest(build_dir: str | Path, scenes: list[dict]) -> dict:
    """Score scenes against the shorts asset manifest and each asset's sidecar.

    The manifest records per-scene provenance; the richer retrieval metadata
    (title/description/tags) lives in the asset's ``.source.json`` sidecar and
    is read from there — the same fields the retrieval layer ranked with.
    """
    root = Path(build_dir)
    manifest = json.loads((root / "asset_manifest.json").read_text(encoding="utf-8"))
    entries = manifest.get("assets") if isinstance(manifest, dict) else None
    if not isinstance(entries, list) or len(entries) != len(scenes):
        raise ValueError("Asset manifest does not cover every scene exactly once")
    ordered = sorted(entries, key=lambda item: int(item.get("scene") or 0))
    assets = []
    for entry in ordered:
        metadata = {}
        file_path = root / str(entry.get("file") or "")
        if entry.get("file") and file_path.is_file():
            sidecar = file_path.with_suffix(file_path.suffix + ".source.json")
            try:
                loaded = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}
                if isinstance(loaded, dict):
                    metadata = loaded
            except (OSError, ValueError):
                metadata = {}
        assets.append({
            "scene": entry.get("scene"),
            "asset_type": entry.get("asset_type") or "",
            "acquired_via": "fallback" if entry.get("fallback_card") else (entry.get("acquired_via") or ""),
            "provider": entry.get("provider") or "",
            "metadata": {**metadata,
                         "creator": entry.get("creator") or metadata.get("creator"),
                         "title": metadata.get("title")},
        })
    return report(scenes, assets)


def write_report(build_dir: str | Path, scenes: list[dict]) -> dict:
    """Score, persist (scorecard-loader-compatible name) and return the report."""
    result = build_report_from_manifest(build_dir, scenes)
    path = Path(build_dir) / "semantic_qa.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
