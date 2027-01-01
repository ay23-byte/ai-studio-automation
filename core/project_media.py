"""Project-local silent B-roll. The manifest never authorizes a network request."""
from datetime import date
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

# The item page and retained receipt are required even for CC0/public domain.
SOURCES = {
    "pexels": ("Pexels", "pexels.com", "Pexels License", "https://www.pexels.com/license/"),
    "esa": ("ESA Multimedia", "esa.int", "ESA written permission", None),
    "noaa": ("NOAA", "noaa.gov", "US public domain", None),
    "usgs": ("USGS", "usgs.gov", "US public domain", None),
    "smithsonian": ("Smithsonian Open Access", "si.edu", "CC0",
                     "https://creativecommons.org/publicdomain/zero/1.0/"),
}
BY_NAME = {row[0].casefold(): row for row in SOURCES.values()}


def _official(value, domain):
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and url.hostname and not url.username and not url.password
                and url.port in (None, 443) and url.path.strip("/")
                and (url.hostname == domain or url.hostname.endswith("." + domain)))
    except (ValueError, TypeError, AttributeError):
        return False


def receipt_problem(meta):
    name, domain, label, terms = BY_NAME[str(meta["provider"]).casefold()]
    for key in ("project_id", "reviewer", "asset_id", "creator", "title", "license_reference",
                "attribution_text", "media_sha256", "licence_url", "page_url"):
        if not isinstance(meta.get(key), str) or not meta[key].strip():
            return "missing " + key
    if not re.fullmatch("[a-f0-9]{64}", meta["media_sha256"]):
        return "invalid asset digest"
    if meta.get("licence") != label or not _official(meta["page_url"], domain):
        return "item page or licence mismatch"
    if name == "Pexels" and not re.match(r"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?video/[^/]+/?$",
                                         urlsplit(meta["page_url"]).path, re.I):
        return "Pexels video detail page required"
    if terms and meta["licence_url"] != terms or not terms and not _official(meta["licence_url"], domain):
        return "invalid rights URL"
    if name == "ESA Multimedia" and (not isinstance(meta.get("written_permission_ref"), str)
                                     or not meta["written_permission_ref"].strip()):
        return "ESA written permission required"
    if name in {"NOAA", "USGS"} and meta.get("federal_work_confirmed") is not True:
        return "US government authorship unconfirmed"
    if any(meta.get(k) is not True for k in ("terms_reviewed", "commercial_use_allowed",
            "modification_allowed", "project_usage_confirmed", "free_license_confirmed",
            "releases_checked", "attribution_required")):
        return "project rights, releases or credit unconfirmed"
    if any(meta.get(k) is not False for k in ("ai_generated", "editorial_only", "third_party_rights_flag")):
        return "third-party, synthetic or editorial restriction unresolved"
    try:
        if date.fromisoformat(meta["date_accessed"]) > date.today():
            return "future receipt"
    except (KeyError, ValueError, TypeError):
        return "invalid download date"
    return None


def configured_providers(report):
    from src.motion_asset_import import admit_export
    from core.footage_validation import inspect_media
    from core.vecteezy_imports import local_pair

    filename = os.getenv("STUDIO_MEDIA_MANIFEST", "").strip()
    project = os.getenv("STUDIO_MEDIA_PROJECT", "").strip()
    if not filename or not project:
        return []
    try:
        path = Path(filename).resolve(strict=True)
        if not path.is_file() or path.stat().st_size > 1_000_000:
            raise ValueError("invalid manifest size")
        data = json.loads(path.read_text(encoding="utf8"))
        if not isinstance(data, dict) or data.get("project_id") != project:
            raise ValueError("wrong project")
        rows = data.get("assets")
        if not isinstance(rows, list) or len(rows) > 200:
            raise ValueError("invalid item count")
    except (ValueError, OSError, RecursionError) as exc:
        report.note("Local media unavailable: " + str(exc)[:120])
        return []
    groups = {}
    for row in rows:
        name = "Local media"
        try:
            if not isinstance(row, dict):
                raise ValueError("invalid record")
            name, domain, _, terms = SOURCES[row["provider"]]
            if not isinstance(row.get("tags", []), list) or not all(isinstance(t, str) for t in row.get("tags", [])):
                raise ValueError("invalid tags")
            item = admit_export(row, path.parent, project_domain=domain)
            meta = dict(provider=name, project_id=project, asset_id=item["asset_id"],
                        title=row.get("title"), creator=row.get("creator"),
                        description=row.get("description", ""), tags=row.get("tags", []),
                        page_url=item["source_url"], licence=row.get("licence"),
                        licence_url=terms or row.get("licence_url"), date_accessed=row["date_downloaded"],
                        attribution_text=item["attribution"], attribution_required=True,
                        terms_reviewed=row["rights_reviewed"], media_sha256=item["sha256"],
                        media_type="video", asset_type="stock_video", automated_download=False,
                        human_visual_inspection_required=True)
            for field in ("license_reference", "reviewer", "free_license_confirmed", "modification_allowed",
                          "commercial_use_allowed", "project_usage_confirmed", "ai_generated", "editorial_only",
                          "releases_checked", "written_permission_ref", "third_party_rights_flag",
                          "federal_work_confirmed"):
                meta[field] = row.get(field)
            problem = receipt_problem(meta)
            if problem:
                raise ValueError(problem)
            facts = inspect_media(item["path"])
            if (facts.get("error") or not facts.get("has_video") or facts.get("has_audio")
                    or min(facts["width"], facts["height"]) < 720):
                raise ValueError("silent HD video required")
            meta.update(declared_width=facts["width"], declared_height=facts["height"],
                        declared_duration_seconds=facts["duration_seconds"])
            assets = groups.setdefault(name, {})
            if meta["page_url"] in assets:
                raise ValueError("duplicate page")
            assets[meta["page_url"]] = (Path(item["path"]), meta)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            report.reject(name, str(exc)[:120])
    return [local_pair(assets, name) for name, assets in groups.items()]
