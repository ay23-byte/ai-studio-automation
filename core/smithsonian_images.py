"""Optional Smithsonian Open Access fallback for documentary still images.

Accept only item-level CC0 media, not CC0 catalogue metadata alone. Historical
identity, context, and rights still require the normal downstream reviews.
"""
from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image
from core.visual_consistency import MIN_SOURCE_WIDTH

API = "https://api.si.edu/openaccess/api/v1.0/search"
CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
_HEADERS = {"User-Agent": "AIStudioDocumentary/1.0 (Smithsonian Open Access)"}


def _smithsonian_url(value):
    try:
        row = urlsplit(str(value or ""))
        host = (row.hostname or "").lower()
        return (row.scheme == "https" and (host == "si.edu" or host.endswith(".si.edu"))
                and not row.username and not row.password and row.port in (None, 443))
    except ValueError:
        return False


def _candidates(query, rows, used_ids, min_relevance):
    from core.archival_images import _relevance
    candidates = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        content = row.get("content") or {}
        record = content.get("descriptiveNonRepeating") or {}
        page = record.get("record_link") or ""
        title = str(row.get("title") or "")[:500]
        identity = str(row.get("id") or record.get("record_ID") or "")
        if not identity or not title or not _smithsonian_url(page):
            continue
        score = _relevance(query, title, "")
        if score < min_relevance:
            continue
        media = (record.get("online_media") or {}).get("media") or []
        for item in media:
            if not isinstance(item, dict) or item.get("type") != "Images":
                continue
            if (item.get("usage") or {}).get("access") != "CC0":
                continue
            url = item.get("content") or ""
            asset_id = "smithsonian:" + identity + ":" + str(item.get("idsId") or url)
            if asset_id in used_ids or not _smithsonian_url(url):
                continue
            candidates.append((score, url, {"provider": "Smithsonian Open Access", "asset_id": asset_id,
                "title": title, "creator": str(row.get("unitCode") or "Smithsonian collection"),
                "page_url": page, "licence": "CC0 1.0", "licence_url": CC0,
                "query": query, "relevance_score": round(score, 3), "date_accessed": date.today().isoformat(),
                "asset_type": "archival_still_candidate", "archival_authenticity_status": "pending_human_verification",
                "licence_status": "Explicit Smithsonian media-level CC0; inspect item context and restrictions",
                "attribution_text": f"{title} — Smithsonian Institution; CC0; {page}",
                "human_visual_inspection_required": True, "human_rights_review_required": True}))
    return sorted(candidates, key=lambda row: row[0], reverse=True)


def fetch_smithsonian_image(query, path, used_ids=None, min_relevance=0.30):
    key = os.getenv("SMITHSONIAN_API_KEY", "").strip()
    if not key:
        return False
    used_ids = used_ids if used_ids is not None else set()
    try:
        response = requests.get(API, params={"api_key": key, "q": query, "rows": 15},
                                headers=_HEADERS, timeout=(4, 10), allow_redirects=False)
        response.raise_for_status()
        if response.status_code != 200:
            return False
        rows = response.json().get("response", {}).get("rows", [])
        candidates = _candidates(query, rows[:15], used_ids, float(min_relevance))
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        # The exception may contain the API key in its URL.
        print("  Smithsonian search unavailable; no asset accepted.")
        return False

    from core.downloads import fetch
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    sidecar = target.with_suffix(target.suffix + ".source.json")
    for _, url, metadata in candidates[:5]:
        temp = target.with_name(target.name + ".download")
        sidecar_temp = sidecar.with_name(sidecar.name + ".tmp")
        try:
            fetch(url, temp, kind="image", headers=_HEADERS, max_mb=40)
            with Image.open(temp) as image:
                image.verify()
            with Image.open(temp) as image:
                width, height = image.size
                if width < MIN_SOURCE_WIDTH or height < 400:
                    raise ValueError("image below visual quality floor")
            metadata.update(width=width, height=height)
            sidecar_temp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(target)
            sidecar_temp.replace(sidecar)
            used_ids.add(metadata["asset_id"])
            return True
        except Exception:
            temp.unlink(missing_ok=True)
            sidecar_temp.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            sidecar.unlink(missing_ok=True)
    return False
