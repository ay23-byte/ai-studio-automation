"""Bind a rendered source visual and its provenance to local review evidence.

SHA-256 detects a file changing after it was recorded; it does not authenticate
an editor who can rewrite both files and records, establish rights, or prove a
visual matches its narration. Human review of the final video remains required.
"""
from __future__ import annotations

import re
from pathlib import Path

from core.review_contract import read_json, sha256_file

_SHA256 = re.compile(r"[0-9a-f]{64}")


def snapshot_visual(path, *, require_sidecar: bool = False) -> dict:
    """Capture nonempty regular media and optional non-symlinked source metadata."""
    media = Path(path)
    if media.is_symlink():
        raise ValueError(f"Visual media must not be a symbolic link: {media.name}")
    if not media.is_file() or media.stat().st_size == 0:
        raise FileNotFoundError(f"Visual media is missing or empty: {media.name}")
    sidecar = media.with_suffix(media.suffix + ".source.json")
    if sidecar.is_symlink():
        raise ValueError(f"Visual provenance must not be a symbolic link: {sidecar.name}")
    if sidecar.exists() and not sidecar.is_file():
        raise ValueError(f"Visual provenance is not a regular file: {sidecar.name}")
    if require_sidecar and not sidecar.is_file():
        raise FileNotFoundError(f"Visual provenance sidecar is missing: {sidecar.name}")
    return {"media_sha256": sha256_file(media),
            "sidecar_sha256": sha256_file(sidecar) if sidecar.is_file() else None}


def verify_visual(path, evidence, *, label: str = "visual", require_sidecar: bool = False) -> dict:
    """Reject changed, missing, unrecorded or legacy unhashed media/sidecars."""
    current = snapshot_visual(path, require_sidecar=require_sidecar)
    if (not isinstance(evidence, dict) or not isinstance(evidence.get("media_sha256"), str)
            or not _SHA256.fullmatch(evidence["media_sha256"]) or "sidecar_sha256" not in evidence):
        raise ValueError(f"{label} lacks verified visual and provenance hashes; rebuild it.")
    source_hash = evidence["sidecar_sha256"]
    if source_hash is not None and (not isinstance(source_hash, str) or not _SHA256.fullmatch(source_hash)):
        raise ValueError(f"{label} has an invalid provenance hash; rebuild it.")
    if require_sidecar and source_hash is None:
        raise ValueError(f"{label} has no recorded provenance hash; rebuild it.")
    if current["media_sha256"] != evidence["media_sha256"]:
        raise ValueError(f"{label} media changed after it was recorded.")
    if current["sidecar_sha256"] != source_hash:
        raise ValueError(f"{label} provenance is missing, changed or was not recorded.")
    return current


def documentary_render_identity(video, captions, visual_report, licences, credits) -> dict:
    """Link a completed documentary to its pre-render visual and rights dossier."""
    return {
        "schema_version": 1,
        "status": "complete",
        "video_sha256": sha256_file(video),
        "captions_sha256": sha256_file(captions),
        "visual_report_sha256": sha256_file(visual_report),
        "licences_sha256": sha256_file(licences),
        "credits_sha256": sha256_file(credits),
    }


def verify_documentary_render_identity(identity_path, video, captions, visual_report, licences, credits) -> dict:
    """Reject a legacy, interrupted or mismatched documentary render record."""
    try:
        expected = read_json(identity_path, what="documentary render identity")
        current = documentary_render_identity(video, captions, visual_report, licences, credits)
    except (OSError, ValueError) as exc:
        raise ValueError("The documentary render identity is missing or invalid; rebuild it.") from exc
    if expected != current:
        raise ValueError("The documentary render, captions or visual/rights dossier changed or lack a verified render identity; rebuild it.")
    return current
