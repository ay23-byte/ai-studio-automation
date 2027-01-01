"""Helpers shared by the three review-package builders.

The builders (``scripts/package_longform_review.py``,
``scripts/package_standard_short_review.py`` and
``scripts/package_daily_news_review.py``) translate what a pipeline recorded
into the shared manifest.  They translate; they never invent evidence: a
missing source URL stays missing, an unknown origin stays ``unknown``, and a
prompt that was not retained is recorded as absent.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from core import review_contract as contract
from core import licence_evidence

VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
#: Actual engine identifiers emitted by the production ``core.voice`` adapter.
#: A new adapter must be reviewed and added deliberately; an unknown label is not
#: evidence of a production voice. Even an allowed label is not proof of speech.
PRODUCTION_NARRATOR_ENGINES = {"edge", "nvidia_magpie", "chatterbox"}
ROBOTIC_ENGINES = {"espeak", "espeak-ng", "tone", "silence"}


def require_dedicated_output(root: Path, *inputs: Path) -> None:
    """Never remove an input, its containing directory, or a filesystem root."""
    root = Path(root).resolve()
    if root == root.parent:
        raise ValueError("The filesystem root cannot be a review package.")
    for item in inputs:
        if item is not None:
            source = Path(item).resolve()
            if root == source or root in source.parents:
                raise ValueError("output_dir must be a dedicated package directory, not an input or its parent.")


@contextmanager
def package_build_lock(root: Path):
    """Serialize builders with each other and with all shared-package releases."""
    from core.upload_guard import ReviewPackageBusy, review_package_lock
    try:
        with review_package_lock(root):
            yield
    except ReviewPackageBusy as exc:
        raise ValueError(str(exc)) from exc


def _check_replaceable_package(root: Path) -> None:
    """Refuse to discard an unrecognised directory or release-recovery evidence."""
    from core.upload_guard import RELEASE_EVIDENCE_NAMES
    evidence = [name for name in RELEASE_EVIDENCE_NAMES if (root / name).exists() or (root / name).is_symlink()]
    if evidence:
        raise ValueError("The existing review package contains release recovery evidence "
                         f"({', '.join(evidence)}); preserve it and build into a new directory.")
    if root.exists() and not root.is_dir():
        raise ValueError("The package output is not a directory; preserve it and choose a new directory.")
    if root.is_dir() and any(root.iterdir()) and not (root / contract.MANIFEST_NAME).is_file():
        raise ValueError("The output is a nonempty unrecognised directory; preserve it and choose a new directory.")


def reset_package_root(root: Path) -> None:
    """Replace a previous package only while holding ``review_package_lock``."""
    root = Path(root)
    _check_replaceable_package(root)
    if root.exists():
        shutil.rmtree(root)
    (root / "qa").mkdir(parents=True)


@contextmanager
def staged_package(root: Path):
    """Build beside the destination and preserve its previous bytes on failure.

    The caller must hold the destination's package lock throughout. Renames are
    local filesystem operations, not a distributed transaction or a guarantee
    against sudden power loss; a crash may leave a named backup to recover.
    """
    root = Path(root).resolve()
    root.parent.mkdir(parents=True, exist_ok=True)
    _check_replaceable_package(root)
    stage = Path(tempfile.mkdtemp(prefix=f".{root.name}.staging-", dir=root.parent))
    backup = None
    try:
        yield stage
        _check_replaceable_package(root)
        if root.exists():
            backup = Path(tempfile.mkdtemp(prefix=f".{root.name}.backup-", dir=root.parent))
            backup.rmdir()
            os.replace(root, backup)
        try:
            os.replace(stage, root)
        except BaseException:
            if backup is not None and not root.exists():
                os.replace(backup, root)
                backup = None
            raise
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
            backup = None
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def load_json(path, default=None):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {} if default is None else default
    return value if isinstance(value, dict) else ({} if default is None else default)


def load_sidecar(media_path) -> dict:
    """Read a regular ``<file>.source.json`` without following symlinked evidence."""
    media_path = Path(media_path)
    sidecar = media_path.with_suffix(media_path.suffix + ".source.json")
    return {} if sidecar.is_symlink() else load_json(sidecar)


def asset_type_of(path) -> str:
    return "video" if Path(path).suffix.lower() in VIDEO_SUFFIXES else "image"


def describe_asset(metadata: dict, *, prompt: str = "", licence_row: dict | None = None) -> tuple[dict, dict]:
    """Map an acquisition record to ``(provenance, rights)`` for the manifest.

    ``prompt`` is used only for AI-generated assets, and only when it is the
    real prompt.  ``licence_row`` is an optional ``licenses.csv`` row.
    """
    metadata = metadata if isinstance(metadata, dict) else {}
    row = licence_row if isinstance(licence_row, dict) else {}
    provider = str(metadata.get("provider") or row.get("source") or "").strip()
    kind = str(metadata.get("asset_type") or "").lower()
    source_url = str(metadata.get("page_url") or metadata.get("source_url") or metadata.get("url")
                     or row.get("url") or "").strip()
    is_ai = bool(metadata.get("ai_generated")) or "ai_generated" in kind or provider.lower() == "pollinations"
    is_graphic = not is_ai and ("programmatic_graphic" in kind or "project_graphic" in kind)
    provenance = {
        "provider": provider or None,
        "title": str(metadata.get("title") or "").strip() or None,
        "creator": str(metadata.get("creator") or metadata.get("author") or row.get("author") or "").strip() or None,
        "source_url": source_url or None,
        "download_url": str(metadata.get("download_url") or metadata.get("media_url") or "").strip() or None,
        "date_accessed": metadata.get("date_accessed") or row.get("date_accessed") or None,
    }
    if is_ai:
        provenance["origin"] = "ai_generated"
        provenance["prompt"] = str(metadata.get("prompt") or prompt or "").strip() or None
        provenance["model"] = metadata.get("model") or None
    elif is_graphic:
        provenance["origin"] = "project_graphic"
        provenance["fallback"] = bool(metadata.get("fallback"))
        provenance["graphic_kind"] = metadata.get("graphic_kind") or metadata.get("fallback_kind") or None
    elif provider and source_url:
        provenance["origin"] = "source"
    else:
        provenance["origin"] = "unknown"
    licence = str(metadata.get("licence") or metadata.get("license") or row.get("licence") or "").strip()
    rights = {
        "status": "unreviewed",
        "license": licence or None,
        "license_url": str(metadata.get("licence_url") or metadata.get("license_url")
                           or row.get("licence_url") or "").strip() or None,
        "attribution": str(metadata.get("attribution_text") or metadata.get("attribution")
                           or row.get("attribution_text") or "").strip() or None,
        "usage_scope": metadata.get("usage_scope") or None,
        "licence_document_ref": metadata.get("licence_document_ref") or None,
    }
    # Evidence the licence policy needs for particular sources: the dated public-domain
    # basis of a Library of Congress item, and the operator's confirmation of a Mixkit
    # licence. Recorded only when the build recorded it; a reviewer cannot add it.
    if metadata.get("rights_basis"):
        rights["rights_basis"] = str(metadata["rights_basis"])[:600]
    if metadata.get("terms_reviewed") is True:
        rights["terms_reviewed"] = True
    from core.project_media import BY_NAME
    if provider == "Vecteezy" or provider.casefold() in BY_NAME:
        # Keep the exact project-scoped receipt bound to the review manifest.
        # The generic attribution/URL fields alone cannot prove free-use scope.
        for field in ("asset_id", "title", "project_id", "license_reference", "reviewer",
                      "media_sha256", "page_url", "licence_url", "date_accessed",
                      "attribution_text", "free_license_confirmed", "commercial_use_allowed",
                      "modification_allowed", "attribution_required", "project_usage_confirmed",
                      "editorial_only", "ai_generated", "creator", "releases_checked",
                      "third_party_rights_flag", "written_permission_ref", "federal_work_confirmed"):
            if field in metadata:
                rights[field] = metadata[field]
    # Some providers refuse the release runner's request for their licence page. For those,
    # the build's own provider record is captured and hashed into the manifest, so the
    # review can confirm the licence it recorded without reading a page it cannot reach.
    captured = licence_evidence.capture({**metadata, "provider": provider, "licence": licence,
                                         "licence_url": rights.get("license_url"),
                                         "page_url": source_url})
    if captured:
        rights["captured_evidence"] = captured
    return provenance, rights


def copy_into(source, root, relative) -> str:
    """Copy ``source`` to ``root/relative`` and return the POSIX relative path."""
    target = contract.inside(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    if Path(source).resolve() != target:
        shutil.copy2(source, target)
    return Path(relative).as_posix()


def write_qa(root, name: str, status: str, details, **extra) -> None:
    if name not in contract.QA_FILES:
        raise ValueError(f"Unknown QA report: {name}")
    if status not in {"PASS", "REVIEW", "FAIL"}:
        raise ValueError(f"Invalid QA status: {status}")
    if isinstance(details, str):
        details = [details]
    contract.write_json(Path(root) / contract.QA_FILES[name],
                        {"status": status, "details": [item for item in details if item], **extra})


def technical_report(root, mode: str, video_path, extra_failures=()) -> tuple[str, list]:
    """Probe, profile-check and fully decode the packaged MP4."""
    status, details, _failures = technical_findings(root, mode, video_path, extra_failures)
    return status, details


def technical_findings(root, mode: str, video_path, extra_failures=()) -> tuple[str, list, list]:
    """As ``technical_report``, and also the failing checks on their own.

    The third value is stored in ``qa/technical.json`` as ``failures`` so that a blocked package
    names what failed instead of only saying that the report is FAIL.
    """
    failures = [str(item) for item in extra_failures if item]
    details = []
    try:
        probe = contract.probe_video(video_path)
    except contract.ContractError as exc:
        return "FAIL", [str(exc)] + failures, [str(exc)] + failures
    details.append(f"{probe['width']}x{probe['height']}, {probe['duration_seconds']} s, {probe['fps']} fps, "
                   f"{probe['video_codec']}/{probe['audio_codec']}, {probe['audio_channels']} audio channel(s).")
    failures.extend(contract.profile_problems(mode, probe))
    decoded = contract.decode_check(video_path, probe["duration_seconds"])
    if decoded["decoded"]:
        details.append(decoded["detail"])
    else:
        failures.append(decoded["detail"])
    return ("FAIL" if failures else "PASS"), details + failures, failures


def narration_from_report(report: dict) -> dict:
    """Describe the actual engine recorded by a synthesis report."""
    if not isinstance(report, dict) or not report:
        return {}
    requested, actual = report.get("requested_engine"), report.get("actual_engine")
    reason = report.get("fallback_reason")
    return {
        "provider": actual, "requested_provider": requested, "voice": report.get("voice"),
        "language": report.get("language"), "speech_seconds": report.get("speech_seconds"),
        "fallback_used": bool(reason or (requested and actual and requested != actual)),
        "fallback_reason": str(reason)[:700] if reason else None,
    }


def narration_metadata(build_dir) -> dict:
    """What actually spoke the narration, including any fallback."""
    return narration_from_report(load_json(Path(build_dir) / "narration_synthesis_report.json"))


def audio_status(build_dir, narration: dict | None = None, *, metering_report=None) -> tuple[str, list]:
    """Audio QA: metering can fail the package; it can never approve it."""
    report = (load_json(Path(build_dir) / "audio_quality_report.json")
              if metering_report is None else metering_report)
    narration = narration if narration is not None else narration_metadata(build_dir)
    details, status = [], "REVIEW"
    if report:
        measured = str(report.get("status") or "").upper()
        details.append(f"Automated audio metering: {measured or 'no status'}.")
        for issue in (report.get("issues") or [])[:8]:
            details.append(str(issue.get("message") if isinstance(issue, dict) else issue)[:300])
        if measured not in {"PASS", "REVIEW"}:
            status = "FAIL"
    else:
        status = "FAIL"
        details.append("No automated audio metering report was produced for this build.")
    if narration and str(narration.get("provider") or "").strip():
        details.append(f"Narration engine: {narration.get('provider')} (requested {narration.get('requested_provider')}), "
                       f"voice {narration.get('voice')}, language {narration.get('language')}.")
        engine = str(narration.get("provider") or "").strip().lower()
        if engine in ROBOTIC_ENGINES:
            status = "FAIL"
            if narration.get("fallback_used"):
                details.append("The configured narrator was unavailable and a robotic fallback voice was substituted "
                               f"({narration.get('fallback_reason') or 'no reason recorded'}). This is not a "
                               "publishable narration; rebuild when the voice provider is available.")
            else:
                details.append(f"The declared narrator is {engine}, not a production speech voice; rebuild it.")
        elif engine not in PRODUCTION_NARRATOR_ENGINES:
            status = "FAIL"
            details.append(f"The declared narration engine {engine!r} is not a recognised production adapter; rebuild it.")
        elif narration.get("fallback_used"):
            details.append("A fallback voice provider was used: " + str(narration.get("fallback_reason") or ""))
    else:
        status = "FAIL"
        details.append("The narration provider is missing; an unknown voice cannot be certified.")
    details.append("A human must listen to the complete narration and mix.")
    return status, details


def script_metadata(script: dict) -> dict:
    generation = script.get("generation") if isinstance(script.get("generation"), dict) else {}
    return {"provider": generation.get("provider"), "model": generation.get("model"),
            "fallback_used": bool(generation.get("fallback_used")),
            "attempted_models": generation.get("attempted_models") or []}


def publish_metadata(title, description, tags) -> dict:
    """Title, description and tags the release will use (fixed at build time)."""
    clean_tags = [str(tag).strip() for tag in (tags or []) if isinstance(tag, (str, int)) and str(tag).strip()]
    return {"title": " ".join(str(title or "").split())[:100],
            "description": contract.fit_description(str(description or "").strip()),
            "tags": clean_tags[:30]}
