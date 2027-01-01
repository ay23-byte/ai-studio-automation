"""Approved external-service registry (V3 API-001).

Every external service the studio may call must have an entry here. An entry records where the
service may be reached, which environment variable names hold its credential (names only, never
values), the terms that were reviewed, and whether the service is paid.

Enabling a service needs more than an entry. ``enablement_blockers`` lists what is still missing:

* ``terms_url`` and ``terms_reviewed_on`` must be set, so the use has been checked against terms.
* ``base_url`` must be pinned, so an endpoint is never guessed.
* A paid service is never enabled by default.

This module validates and reports. It never reads or prints credential values.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Mapping

from core import provider_runtime as pr

REGISTRY_PATH = Path(__file__).resolve().parents[1] / "config" / "providers" / "approved_services.json"
PERMITTED_USES = frozenset({"documented_public_api", "authorized_account", "explicit_test_authorization"})
_SERVICE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{2,39}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,80}$")
_REQUIRED = ("service_id", "display_name", "provider_ids", "base_url", "auth_env", "cost_class",
             "terms_url", "terms_reviewed_on", "permitted_use", "enabled_by_default")


def _https_url(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("https://") and " " not in value and len(value) < 300


def validate_entry(entry: Mapping[str, Any], known_provider_ids: set[str] | None = None) -> list[str]:
    """Return a list of problems with one registry entry. An empty list means the entry is well formed."""
    problems: list[str] = []
    missing = [key for key in _REQUIRED if key not in entry]
    if missing:
        return [f"missing field(s): {', '.join(missing)}"]
    sid = entry["service_id"]
    if not isinstance(sid, str) or not _SERVICE_ID.fullmatch(sid):
        problems.append("service_id must be lowercase letters, digits and hyphens (3-40 characters)")
    providers = entry["provider_ids"]
    if not isinstance(providers, list) or not providers:
        problems.append("provider_ids must be a non-empty list")
    elif known_provider_ids is not None:
        unknown = [p for p in providers if p not in known_provider_ids]
        if unknown:
            problems.append(f"provider_ids not in the provider registry: {', '.join(map(str, unknown))}")
    if entry["base_url"] is not None and not _https_url(entry["base_url"]):
        problems.append("base_url must be null or an https URL")
    auth = entry["auth_env"]
    if not isinstance(auth, list) or not all(isinstance(n, str) and _ENV_NAME.fullmatch(n) for n in auth):
        problems.append("auth_env must list environment variable NAMES only (uppercase)")
    if entry["cost_class"] not in pr.COST_CLASSES:
        problems.append(f"cost_class must be one of {sorted(pr.COST_CLASSES)}")
    if entry["terms_url"] is not None and not _https_url(entry["terms_url"]):
        problems.append("terms_url must be null or an https URL")
    reviewed = entry["terms_reviewed_on"]
    if reviewed is not None:
        try:
            dt.date.fromisoformat(str(reviewed))
        except ValueError:
            problems.append("terms_reviewed_on must be an ISO date or null")
    if entry["permitted_use"] not in PERMITTED_USES:
        problems.append(f"permitted_use must be one of {sorted(PERMITTED_USES)}")
    if not isinstance(entry["enabled_by_default"], bool):
        problems.append("enabled_by_default must be a boolean")
    elif entry["enabled_by_default"] and (entry["cost_class"] in pr.PAID_COST_CLASSES
                                          or entry["terms_url"] is None or entry["base_url"] is None):
        problems.append("only an entry with verified terms and a pinned endpoint, and no paid cost, "
                        "may be enabled by default")
    return problems


def enablement_blockers(entry: Mapping[str, Any]) -> list[str]:
    """What still prevents this service from being used. Empty only when every gate is met."""
    blockers: list[str] = []
    if entry.get("terms_url") is None or entry.get("terms_reviewed_on") is None:
        blockers.append("terms not verified")
    if entry.get("base_url") is None:
        blockers.append("endpoint not pinned")
    if entry.get("cost_class") in pr.PAID_COST_CLASSES:
        blockers.append("paid service: requires explicit authorization")
    return blockers


def load_registry(path: Path | str = REGISTRY_PATH, known_provider_ids: set[str] | None = None) -> list[dict]:
    """Load and validate the registry. Raises ``ValueError`` listing every problem."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, list):
        raise ValueError("approved_services.json must contain a 'services' list")
    problems: list[str] = []
    seen: set[str] = set()
    for entry in services:
        if not isinstance(entry, dict):
            problems.append("every service must be an object")
            continue
        sid = str(entry.get("service_id", "?"))
        if sid in seen:
            problems.append(f"{sid}: duplicate service_id")
        seen.add(sid)
        problems.extend(f"{sid}: {p}" for p in validate_entry(entry, known_provider_ids))
    if problems:
        raise ValueError("invalid approved service registry: " + "; ".join(problems))
    return services
