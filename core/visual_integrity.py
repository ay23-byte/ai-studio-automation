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


def script_narration(script, kind: str) -> str:
    """Reconstruct exactly the text passed to the standard pipeline's voice stage."""
    if kind == "documentary":
        key, field = "sections", "narration"
    elif kind == "standard_short":
        key, field = "scenes", "say"
    else:
        raise ValueError("Unknown render kind for narration identity.")
    rows = script.get(key) if isinstance(script, dict) else None
    if (not isinstance(rows, list) or not rows or
            any(not isinstance(row, dict) or not isinstance(row.get(field), str)
                or not row[field].strip() for row in rows)):
        raise ValueError(f"The {kind} script has missing narration; rebuild it.")
    return " ".join(row[field] for row in rows)


def _validate_render_narration(kind, script, voice, report):
    """Check the script, synthesis evidence and WAV before recording a render."""
    from core.edit_rhythm import voice_breaks
    from core.narration_integrity import narration_identity, regular_file
    from core.voice import _speech_chunks

    script_data = read_json(regular_file(script, "Render script"), what="render script")
    text = script_narration(script_data, kind)
    report_data = read_json(regular_file(report, "Narration synthesis report"), what="narration synthesis report")
    language = report_data.get("language")
    if not isinstance(language, str) or not language.strip():
        raise ValueError("Narration synthesis report is missing its language.")
    # Chunking must reproduce the synthesis-time segmentation from recorded
    # evidence, not ambient env: packaging runs without the build step's
    # TTS_ENGINE, which formerly recomputed an unsplit phrase count and
    # rejected every verified Edge Indic render (probes above).
    recorded_engine = report_data.get("actual_engine")
    matrix_split = (str(recorded_engine).strip().lower() == "edge"
                    if isinstance(recorded_engine, str) and recorded_engine.strip() else None)
    narration_identity(voice, report, text, label="Render narration", language=language,
                       phrase_count=len(_speech_chunks(text, language=language,
                                                       breaks=voice_breaks(script_data, kind),
                                                       matrix_split=matrix_split)))


def _render_identity(kind, version, inputs):
    from core.narration_integrity import regular_file

    _validate_render_narration(kind, inputs["script_sha256"], inputs["voice_sha256"],
                               inputs["narration_report_sha256"])
    return {"schema_version": version, "kind": kind, "status": "complete",
            **{key: sha256_file(regular_file(path, key.replace("_sha256", "")))
               for key, path in inputs.items()}}


def documentary_render_identity(video, captions, visual_report, licences, credits,
                                voice, narration_report, script, voice_timings) -> dict:
    """Bind a documentary to its script, screened narration and visual dossier."""
    return _render_identity("documentary", 2, {
        "video_sha256": video, "captions_sha256": captions, "visual_report_sha256": visual_report,
        "licences_sha256": licences, "credits_sha256": credits, "voice_sha256": voice,
        "narration_report_sha256": narration_report, "script_sha256": script,
        "voice_timings_sha256": voice_timings,
    })


def shorts_render_identity(video, captions, asset_manifest, licences, credits, voice,
                           narration_report, script, voice_timings, scene_timing) -> dict:
    """Bind a standard Short to its script, screened narration and visual dossier."""
    return _render_identity("standard_short", 1, {
        "video_sha256": video, "captions_sha256": captions, "asset_manifest_sha256": asset_manifest,
        "licences_sha256": licences, "credits_sha256": credits, "voice_sha256": voice,
        "narration_report_sha256": narration_report, "script_sha256": script,
        "voice_timings_sha256": voice_timings, "scene_timing_sha256": scene_timing,
    })


def _verify_render_identity(identity_path, kind, make_identity, *args):
    from core.narration_integrity import regular_file

    try:
        expected = read_json(regular_file(identity_path, f"{kind} render identity"), what=f"{kind} render identity")
        current = make_identity(*args)
    except (OSError, ValueError, TypeError) as exc:
        detail = " ".join(str(exc).split())[:200]
        raise ValueError(f"The {kind} render identity or its inputs are missing or invalid; rebuild it. "
                         f"(cause: {type(exc).__name__}: {detail})") from exc
    if expected != current:
        raise ValueError(f"The {kind} render or its narration, script, captions or visual/rights evidence "
                         "changed or lacks a verified render identity; rebuild it.")
    return current


def verify_documentary_render_identity(identity_path, video, captions, visual_report, licences, credits,
                                       voice, narration_report, script, voice_timings) -> dict:
    """Reject a legacy, interrupted or mismatched documentary render record."""
    return _verify_render_identity(identity_path, "documentary", documentary_render_identity,
                                   video, captions, visual_report, licences, credits,
                                   voice, narration_report, script, voice_timings)


def verify_shorts_render_identity(identity_path, video, captions, asset_manifest, licences, credits,
                                  voice, narration_report, script, voice_timings, scene_timing) -> dict:
    """Reject an unbound, interrupted or mismatched standard Short render."""
    return _verify_render_identity(identity_path, "standard Short", shorts_render_identity,
                                   video, captions, asset_manifest, licences, credits,
                                   voice, narration_report, script, voice_timings, scene_timing)
