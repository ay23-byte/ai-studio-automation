"""Rights evidence captured at build time, for providers whose pages refuse the runner.

The rendered release review reads each source asset's rights page to confirm the licence
the build recorded. Some providers answer HTTP 403 to CI runners, so that confirmation is
impossible from the release job even though the build obtained the asset from the
provider's own API hours earlier (run 47817243073: every Pixabay page, including
``/service/license-summary/``, answered 403 to the release runner).

This module defines the one accepted substitute: the provider's own API record for that
exact asset, captured by the build, hashed, and covered by the manifest fingerprint. It is
deliberately narrow — a record is accepted only when every one of these holds:

* the provider has a policy here, and the record's licence label and licence URL are the
  policy's exactly;
* the record names the provider, the item's public page and the date it was accessed;
* that page is a real item page, not a search-result page;
* the record's SHA-256 matches its own canonical JSON;
* the manifest fingerprint still matches, so the record was not edited after the build.

Everything else stays unverifiable, and an unverifiable rights page keeps the asset
unpassed, so an unattended release is still refused. A captured record is a statement by
the provider about the licence at build time; it is not a live reading of the licence page,
and it cannot detect a provider changing its terms afterwards. The receipt records every
URL that was settled this way.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date

from core.review_contract import is_http_url, looks_like_search_url

POLICY_VERSION = "provider-api-record/1"

# One entry per provider whose licence pages a CI runner cannot read. Adding a provider is
# a rights decision, not a convenience: the rationale must say what evidence replaces the
# page, and nothing is added here without a review of that provider's terms.
PROVIDERS = {
    "pixabay": {
        "provider": "Pixabay",
        "licence": "Pixabay Content License",
        "terms_url": "https://pixabay.com/service/license-summary/",
        "rationale": "pixabay.com answers HTTP 403 to CI runners (measured on run 47817243073), "
                     "so the licence page cannot be read at review time. The build records the "
                     "provider's API response for the exact item (page URL, contributor, licence "
                     "label and date accessed); that record is hashed into the manifest.",
    },
}

FIELDS = ("page_url", "provider", "licence", "terms_url", "asset_id", "creator", "date_accessed")


def policy_for(provider, licence) -> dict | None:
    """The policy covering this provider and licence label, or None."""
    wanted = _clean(provider).lower()
    label = _clean(licence).lower()
    for policy in PROVIDERS.values():
        if policy["provider"].lower() == wanted and policy["licence"].lower() == label:
            return policy
    return None


def _clean(value) -> str:
    return " ".join(str(value or "").split())


def record_digest(record: dict) -> str:
    """SHA-256 of the record's own canonical JSON, excluding the digest field."""
    payload = {key: value for key, value in record.items() if key != "record_sha256"}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def capture(metadata: dict) -> dict | None:
    """Build the captured record for one asset, or None when no policy applies.

    ``metadata`` is the build's own acquisition record (``<media>.source.json``). Only the
    fields listed in ``FIELDS`` are kept, so the manifest does not grow with provider noise.
    """
    metadata = metadata if isinstance(metadata, dict) else {}
    provider = _clean(metadata.get("provider"))
    licence = _clean(metadata.get("licence") or metadata.get("license"))
    policy = policy_for(provider, licence)
    if policy is None:
        return None
    terms_url = _clean(metadata.get("licence_url") or metadata.get("license_url"))
    page_url = _clean(metadata.get("page_url") or metadata.get("source_url"))
    accessed = _clean(metadata.get("date_accessed"))[:10]
    if terms_url != policy["terms_url"] or not _item_page(page_url):
        return None
    if not _iso_date(accessed):
        return None
    record = {
        "policy": POLICY_VERSION,
        "provider": policy["provider"],
        "licence": policy["licence"],
        "terms_url": policy["terms_url"],
        "page_url": page_url,
        "asset_id": _clean(metadata.get("asset_id")) or None,
        "creator": _clean(metadata.get("creator") or metadata.get("user")) or None,
        "date_accessed": accessed,
    }
    record["record_sha256"] = record_digest(record)
    return record


def _item_page(url: str) -> bool:
    try:
        return bool(is_http_url(url)) and not looks_like_search_url(url)
    except Exception:  # pragma: no cover - defensive: a malformed URL is simply not evidence
        return False


def _iso_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
        return True
    except (TypeError, ValueError):
        return False


def verify(record, *, url: str | None = None) -> tuple[bool, str]:
    """Why this captured record is (not) acceptable evidence for a rights page."""
    if not isinstance(record, dict):
        return False, "no captured provider record"
    if record.get("policy") != POLICY_VERSION:
        return False, f"unknown evidence policy {record.get('policy')!r}"
    policy = policy_for(record.get("provider"), record.get("licence"))
    if policy is None:
        return False, "the provider or licence in the record has no accepted policy"
    if record.get("terms_url") != policy["terms_url"]:
        return False, "the record cites a different licence page than the policy"
    if not _item_page(str(record.get("page_url") or "")):
        return False, "the record does not name an item page"
    if not _iso_date(str(record.get("date_accessed") or "")[:10]):
        return False, "the record has no access date"
    if record.get("record_sha256") != record_digest(record):
        return False, "the record does not match its own digest"
    if url is not None and url not in {record.get("page_url"), record.get("terms_url")}:
        return False, "the record does not cover this rights page"
    return True, f"{policy['provider']} provider record captured {record.get('date_accessed')}"


def summary_text(record: dict) -> str:
    """The evidence as text, for the reviewer that would otherwise read the page."""
    return (f"Provider record captured at build ({record.get('date_accessed')}).\n"
            f"Provider: {record.get('provider')}\n"
            f"Item: {record.get('page_url')}\n"
            f"Licence: {record.get('licence')} ({record.get('terms_url')})\n"
            "The provider answers HTTP 403 to CI runners, so this record stands in for the "
            "licence page; it is hashed into the package manifest.\n")
