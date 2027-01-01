"""Which providers' licence pages a CI runner can actually read — measured, not assumed.

The release review confirms each source asset's licence by reading its item page and its
licence page. A provider whose pages the runner cannot read forces either a human review or
the captured-record policy in ``core.licence_evidence``. Option (c) therefore prefers
providers whose pages *are* readable: the evidence is confirmed live, by the same fetcher
that will confirm it at release time.

The table below is a measurement, not a preference. It comes from
``docs/audit/licence-page-access.txt`` (run 47841960172, ubuntu-latest) and must be
re-measured before it is changed; ``scripts/check_licence_access.py`` does that.
"""
from __future__ import annotations

from core import licence_evidence

MEASURED_AT = "2026-12-07"
EVIDENCE = "docs/audit/licence-page-access.txt"
RUNNER = "ubuntu-latest (GitHub Actions)"

# ``item_page`` is the asset's own page, ``licence_page`` the terms/licence it cites.
# True = the release review's fetcher read it from a runner, False = it was refused,
# None = not measured (an unmeasured page is treated as unreadable, never as readable).
MEASUREMENTS = {
    "Wikimedia Commons": {"item_page": True, "licence_page": True,
                          "notes": "commons.wikimedia.org item page and the Creative Commons deed both read."},
    "Pixabay": {"item_page": False, "licence_page": False,
                "notes": "HTTP 403 for the item page and for /service/license-summary/, both clients."},
    "Openverse": {"item_page": False, "licence_page": True,
                  "notes": "openverse.org answers HTTP 403; the per-image Creative Commons deed reads."},
    "Coverr": {"item_page": None, "licence_page": True,
               "notes": "coverr.co/license reads; item pages not measured."},
    "NASA": {"item_page": None, "licence_page": True,
             "notes": "nasa.gov licence page read by the review fetcher (browser client saw one 429)."},
    "Library of Congress": {"item_page": None, "licence_page": True, "notes": "loc.gov read."},
    "DVIDS": {"item_page": None, "licence_page": True, "notes": "api.dvidshub.net/docs/tos read."},
    "Mixkit": {"item_page": None, "licence_page": True, "notes": "mixkit.co/license read."},
    "Internet Archive": {"item_page": None, "licence_page": None,
                         "notes": "homepage carries too little text to measure; item pages not measured."},
}


def measured(provider: str) -> dict | None:
    """The measurement for a provider name, matched case-insensitively."""
    wanted = str(provider or "").strip().lower()
    for name, entry in MEASUREMENTS.items():
        if name.lower() == wanted:
            return {**entry, "provider": name}
    return None


def has_captured_evidence_policy(provider: str) -> bool:
    """True when a captured-record policy covers this provider (see licence_evidence)."""
    wanted = str(provider or "").strip().lower()
    return any(policy["provider"].lower() == wanted for policy in licence_evidence.PROVIDERS.values())


def settles_live(provider: str) -> bool:
    """True when the review can read both pages it needs, with nothing else involved."""
    entry = measured(provider)
    return bool(entry and entry.get("item_page") is True and entry.get("licence_page") is True)


def known_refused(provider: str) -> bool:
    """True when a page the review needs was measured as refused by a runner."""
    entry = measured(provider) or {}
    return entry.get("item_page") is False or entry.get("licence_page") is False


def rank(provider: str) -> tuple:
    """Sort key: how well the release review can settle this provider's rights.

    0  every page measured readable — live evidence, nothing else involved
    1  nothing measured as refused (partly measured, or not measured yet)
    2  a page is refused, but a captured-record policy covers the provider
    3  a page is refused and no policy covers it — needs a human
    """
    if settles_live(provider):
        tier = 0
    elif not known_refused(provider):
        tier = 1
    elif has_captured_evidence_policy(provider):
        tier = 2
    else:
        tier = 3
    return tier, str(provider or "").lower()


def order(providers) -> list:
    """The same providers, most settleable first. Stable for equal ranks."""
    return sorted(providers, key=lambda provider: rank(provider))


def note(provider: str) -> str:
    """One line for logs and documents: why this provider is where it is."""
    entry = measured(provider)
    if not entry:
        return f"{provider}: licence access not measured; treated as unreadable at release time."
    pages = ", ".join(f"{page}={'readable' if entry.get(page) is True else 'blocked' if entry.get(page) is False else 'unmeasured'}"
                      for page in ("item_page", "licence_page"))
    suffix = " — settled by captured-record policy" if has_captured_evidence_policy(provider) else ""
    return f"{provider}: {pages} (measured {MEASURED_AT}){suffix}"
