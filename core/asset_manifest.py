"""Per-video asset provenance for Shorts (documentaries already had a register).

Root cause addressed: Shorts recorded nothing about where each visual came
from, so there was no licence/attribution evidence and no rights QA at all.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from core.review_contract import inside, sha256_file


def _sidecar(path: Path) -> dict:
    sidecar = path.with_suffix(path.suffix + ".source.json")
    if sidecar.is_symlink() or not sidecar.is_file():
        return {}
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_shorts_asset_manifest(build_dir, scenes, media) -> dict:
    """Write ``asset_manifest.json``, ``licenses.csv`` and ``credits.txt``."""
    from core.asset_licensing import build_licence_register

    root = Path(build_dir)
    timeline, assets = [], []
    for index, item in enumerate(media):
        path = Path(item["path"])
        if path.is_symlink():
            raise ValueError("A Short visual must not be a symbolic link.")
        # Keep the exact nested output chosen by the renderer. Basenames can
        # collide or point at an older file, giving a reviewer the wrong image.
        try:
            relative = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError as exc:
            raise ValueError("A Short visual must be inside its build directory.") from exc
        sidecar = path.with_suffix(path.suffix + ".source.json")
        if sidecar.is_symlink():
            raise ValueError("A Short visual provenance sidecar must not be a symbolic link.")
        metadata = _sidecar(path)
        timeline.append({"_media": {"path": str(path), "type": item.get("type")},
                         "_start": float(index * 1000)})  # distinct scenes, not reuse
        assets.append({
            "scene": index + 1,
            "file": relative,
            "sha256": sha256_file(path),
            "source_sha256": sha256_file(sidecar) if sidecar.is_file() else None,
            "media_type": item.get("type"),
            "acquired_via": item.get("provider") or "unknown",
            "provider": metadata.get("provider") or "Unknown source",
            "asset_type": metadata.get("asset_type") or item.get("type"),
            "licence": metadata.get("licence") or metadata.get("license") or "",
            "licence_url": metadata.get("licence_url") or metadata.get("license_url") or "",
            "source_url": metadata.get("page_url") or metadata.get("url") or "",
            "creator": metadata.get("creator") or metadata.get("author") or metadata.get("user") or "",
            "ai_generated": bool(metadata.get("ai_generated")
                                 or "ai_generated" in str(metadata.get("asset_type") or "").lower()),
            "fallback_card": metadata.get("fallback_kind") == "local_explainer_card",
            "provenance_recorded": bool(metadata),
            "narration": str((scenes[index] if index < len(scenes) else {}).get("say") or "")[:240],
        })
    register = build_licence_register(timeline, root)
    manifest = {
        "asset_count": len(assets),
        "assets": assets,
        "ai_generated_count": sum(1 for a in assets if a["ai_generated"]),
        "fallback_card_count": sum(1 for a in assets if a["fallback_card"]),
        "without_provenance": [a["file"] for a in assets if not a["provenance_recorded"]],
        "licence_register": {key: register[key] for key in
                             ("asset_count", "eligible_pending_human_review", "blocked_count",
                              "blocked_assets", "publication_ready", "notice")},
        "contains_synthetic_media": any(a["ai_generated"] for a in assets),
    }
    (root / "asset_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def verified_shorts_media(build_dir, scene_count: int) -> list[Path]:
    """Resolve and hash-check the media and source records recorded for a render.

    Legacy basename-only manifests cannot prove what was rendered and must be
    rebuilt. These hashes detect changes, not malicious rewriting of both the
    manifest and files. Source rights and the finished video still need review.
    """
    root = Path(build_dir).resolve()
    try:
        manifest = json.loads((root / "asset_manifest.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError("The Short asset manifest is missing or invalid; exact visuals cannot be reviewed.") from exc
    rows = manifest.get("assets") if isinstance(manifest, dict) else None
    if not isinstance(rows, list):
        raise ValueError("The Short asset manifest has no assets list; exact visuals cannot be reviewed.")
    table = {}
    for row in rows:
        if not isinstance(row, dict) or not str(row.get("scene") or "").isdigit():
            raise ValueError("The Short asset manifest contains an invalid scene entry.")
        scene, name = int(row["scene"]), str(row.get("file") or "").strip()
        if scene < 1 or scene in table or not name:
            raise ValueError("The Short asset manifest has a missing or duplicate scene visual.")
        path = inside(root, name)  # refuses absolute paths, traversal and escaping symlinks
        table[scene] = (path, row)
    if set(table) != set(range(1, scene_count + 1)):
        raise ValueError("The Short asset manifest does not match the script's exact scene count.")
    missing = [scene for scene, (path, _) in table.items() if not path.is_file() or path.stat().st_size == 0]
    if missing:
        raise FileNotFoundError("The rendered visual is missing for scene(s): "
                                + ", ".join(str(item) for item in sorted(missing)))
    result = []
    for scene in range(1, scene_count + 1):
        path, row = table[scene]
        digest = row.get("sha256")
        source_digest = row.get("source_sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or "source_sha256" not in row:
            raise ValueError(f"Scene {scene} lacks verified visual and source hashes; rebuild the Short.")
        if sha256_file(path) != digest:
            raise ValueError(f"The rendered visual for scene {scene} changed after it was recorded.")
        sidecar = path.with_suffix(path.suffix + ".source.json")
        if sidecar.is_symlink():
            raise ValueError(f"The provenance for scene {scene} is a symbolic link.")
        if source_digest is None:
            if sidecar.exists():
                raise ValueError(f"Unrecorded provenance appeared for scene {scene}.")
        elif (not isinstance(source_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", source_digest)
              or not sidecar.is_file() or sha256_file(sidecar) != source_digest):
            raise ValueError(f"The recorded provenance for scene {scene} is missing or changed.")
        result.append(path)
    return result
