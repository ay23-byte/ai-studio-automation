"""Offline admission of licensed motion assets; references are never renderable."""
from pathlib import Path
from hashlib import sha256
from urllib.parse import urlsplit
import re

PROVIDERS = {"vecteezy", "swishy", "animos"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm"}

def admit_export(record, root, *, project_domain=None):
    """Validate a local export and its reviewer-supplied rights receipt.

    Receipt is an attestation, not independent proof of license validity.
    No network access, purchases, scraping or publishing.
    """
    provider = record.get("provider")
    if project_domain is not None:
        from core.project_media import SOURCES
        if provider not in SOURCES or SOURCES[provider][1] != project_domain:
            raise ValueError("Unknown project source")
    elif provider not in PROVIDERS:
        raise ValueError("Unsupported renderable asset provider")
    for key in ("asset_id", "source_url", "license_reference", "reviewer", "sha256"):
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise ValueError("Missing asset receipt field: " + key)
    url = urlsplit(record["source_url"])
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("Invalid source URL")
    domains = {"vecteezy": "vecteezy.com", "swishy": "swishy.ai", "animos": "animos.app"}
    domain = project_domain or domains[provider]
    if url.hostname != domain and not url.hostname.endswith("." + domain):
        raise ValueError("Source URL does not match provider")
    if record.get("rights_reviewed") is not True or record.get("commercial_use_allowed") is not True:
        raise ValueError("Rights not approved for production")
    if record.get("attribution_required") is not False:
        if record.get("attribution_required") is not True or not str(record.get("attribution", "")).strip():
            raise ValueError("Attribution obligation unresolved")
    digest = record["sha256"]
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Invalid asset digest")
    root = Path(root).resolve(strict=True)
    relative = Path(record["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Asset path escapes import root")
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES:
        raise ValueError("Unsupported or unsafe export path")
    h = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    if h.hexdigest() != digest:
        raise ValueError("Asset digest mismatch")
    return {"path": str(path), "provider": provider, "sha256": digest,
            "asset_id": record["asset_id"], "source_url": record["source_url"],
            "license_reference": record["license_reference"],
            "reviewer": record["reviewer"], "attribution": record.get("attribution", ""),
            "status": "REVIEW", "reason": "Media and editorial validation still required"}

def inspiration_reference(url, notes):
    """Keep Pinterest references separate from production assets."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"pinterest.com", "www.pinterest.com", "pin.it"} or parsed.username or parsed.password:
        raise ValueError("Invalid Pinterest reference")
    if not isinstance(notes, str) or not notes.strip():
        raise ValueError("Design notes required")
    return {"source_url": url, "design_notes": notes, "renderable": False}
