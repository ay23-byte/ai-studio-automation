"""Project-scoped, zero-cost Vecteezy exports behind the production footage interface.

No scraping, remote downloads, shared stockpile, paid requests, or automatic
licence certification. The operator must attest the exact free licence and
project usage, and supply the original downloaded file and its digest.
"""
from datetime import date
import json
import os
from pathlib import Path
import shutil
import tempfile
from urllib.parse import urlsplit

PROVIDER = "Vecteezy"
LICENCE = "Vecteezy Free License"
LICENCE_URL = "https://www.vecteezy.com/licensing-agreement"


def receipt_problem(metadata):
    """Validate the durable, item-level receipt (not independent legal verification)."""
    if metadata.get("provider") != PROVIDER or metadata.get("licence") != LICENCE:
        return "provider or free licence not confirmed"
    for field in ("asset_id", "title", "project_id", "license_reference", "reviewer",
                  "attribution_text", "media_sha256"):
        if not isinstance(metadata.get(field), str) or not metadata[field].strip():
            return "missing " + field
    import re
    if not re.fullmatch(r"[0-9a-f]{64}", metadata["media_sha256"]):
        return "invalid media digest"
    if metadata.get("licence_url") != LICENCE_URL:
        return "missing official terms URL"
    try:
        url = urlsplit(metadata.get("page_url", ""))
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or not (url.hostname == "vecteezy.com" or url.hostname.endswith(".vecteezy.com"))
                or not url.path.startswith("/video/")):
            return "invalid item URL"
    except (ValueError, TypeError):
        return "invalid item URL"
    for field in ("terms_reviewed", "free_license_confirmed", "commercial_use_allowed",
                  "modification_allowed", "attribution_required", "project_usage_confirmed"):
        if metadata.get(field) is not True:
            return "unconfirmed " + field
    if metadata.get("editorial_only") is not False or metadata.get("ai_generated") is not False:
        return "editorial-only or unverified AI content not eligible"
    if "vecteezy" not in metadata["attribution_text"].lower():
        return "Vecteezy credit missing"
    try:
        date.fromisoformat(metadata["date_accessed"])
    except (ValueError, TypeError, KeyError):
        return "missing download date"
    return None


def _load_manifest(manifest, project_id, report):
    """Only the current project's already downloaded assets, not a global cache."""
    from src.motion_asset_import import admit_export
    manifest = Path(manifest).resolve(strict=True)
    if manifest.stat().st_size > 1_000_000:
        raise ValueError("project manifest is too large")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("project_id") != project_id:
        raise ValueError("manifest is not for the active project")
    rows = data.get("assets")
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("expected a bounded list of project-specific exports")
    assets = {}
    for row in rows:
        try:
            if not isinstance(row, dict) or row.get("provider") != "vecteezy":
                raise ValueError("not a Vecteezy export")
            age = (date.today() - date.fromisoformat(row["date_downloaded"])).days
            if not 0 <= age <= 30:
                raise ValueError("download is outside the project storage window")
            admitted = admit_export(row, manifest.parent)
            meta = {
                "provider": PROVIDER, "asset_id": admitted["asset_id"],
                "title": row.get("title"), "description": row.get("description", ""),
                "tags": row.get("tags", []), "creator": row.get("creator", ""),
                "page_url": admitted["source_url"], "licence": row.get("licence"),
                "licence_url": LICENCE_URL, "date_accessed": row["date_downloaded"],
                "project_id": project_id, "license_reference": admitted["license_reference"],
                "reviewer": admitted["reviewer"], "media_sha256": admitted["sha256"],
                "attribution_text": admitted["attribution"], "terms_reviewed": row.get("rights_reviewed"),
                "free_license_confirmed": row.get("free_license_confirmed"),
                "commercial_use_allowed": row.get("commercial_use_allowed"),
                "modification_allowed": row.get("modification_allowed"),
                "attribution_required": row.get("attribution_required"),
                "project_usage_confirmed": row.get("project_usage_confirmed"),
                "editorial_only": row.get("editorial_only"), "ai_generated": row.get("ai_generated"),
                "asset_type": "stock_video", "media_type": "video",
                "automated_download": False, "human_visual_inspection_required": True,
            }
            problem = receipt_problem(meta)
            if problem:
                raise ValueError(problem)
            from core.footage_validation import inspect_media
            facts = inspect_media(admitted["path"])
            if (facts.get("error") or not facts.get("has_video") or facts.get("has_audio")
                    or min(facts.get("width", 0), facts.get("height", 0)) < 720):
                raise ValueError("requires clean silent HD source footage")
            meta.update({"declared_width": facts["width"], "declared_height": facts["height"],
                         "declared_duration_seconds": facts["duration_seconds"]})
            # Item URLs are identifiers only; the downloader never follows them.
            if meta["page_url"] in assets:
                raise ValueError("duplicate item URL")
            assets[meta["page_url"]] = (Path(admitted["path"]), meta)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report.reject(PROVIDER, str(exc)[:180])
    return assets


def configured_provider(report):
    """Return (provider, local downloader) or (None, None) when not configured."""
    manifest = os.getenv("VECTEEZY_PROJECT_MANIFEST", "").strip()
    project = os.getenv("VECTEEZY_PROJECT_ID", "").strip()
    if not manifest or not project:
        return None, None
    try:
        assets = _load_manifest(manifest, project, report)
    except (OSError, ValueError, TypeError) as exc:
        report.note("Vecteezy project manifest unavailable: " + str(exc)[:180])
        return None, None
    if not assets:
        return None, None

    return local_pair(assets, PROVIDER)


def local_pair(assets, name):
    """Share the validated copy and relevance path across local providers."""
    from core.footage_engine import Provider

    def search(query):
        from core.footage_sources import _subject_relevance
        return [(url, dict(meta)) for url, (_, meta) in assets.items()
                if _subject_relevance(query, meta) >= 0.45]

    def download(url, target, metadata):
        from core.footage_validation import validate_media
        if url not in assets:
            return False
        source, original = assets[url]
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Revalidate the copied bytes: changing the imported file after discovery
        # must not change the production asset or invalidate its receipt.
        with tempfile.TemporaryDirectory(dir=target.parent, prefix="licensed-") as tmp:
            copy = Path(tmp) / ("source" + source.suffix)
            shutil.copyfile(source, copy)
            facts = validate_media(copy, min_width=720, min_height=720)
            if (not facts["ok"] or facts.get("has_audio")
                    or facts.get("sha256") != original["media_sha256"]):
                metadata["validation"] = {"ok": False, "status": "receipt_or_media_mismatch",
                                          "reason": "source changed or media validation failed"}
                return False
            metadata.update({"width": facts["width"], "height": facts["height"],
                             "duration_seconds": facts["duration_seconds"],
                             "file_size_bytes": facts["size_bytes"],
                             "media_sha256": facts["sha256"], "video_codec": facts["video_codec"],
                             "validation": {"ok": True, "status": "valid", "reason": facts["reason"]}})
            sidecar = copy.with_suffix(copy.suffix + ".source.json")
            sidecar.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(copy, target)
            os.replace(sidecar, target.with_suffix(target.suffix + ".source.json"))
        return True

    return Provider(name, search, kind="stock", min_relevance=0.45), download
