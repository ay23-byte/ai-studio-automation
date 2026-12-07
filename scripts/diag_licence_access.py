#!/usr/bin/env python3
"""TEMPORARY diagnostic: can a CI runner read each provider's licence page?

Option (c) — source daily Shorts from providers whose licence pages a CI runner can read —
needs the measurements first. This probes, from the runner, the exact URLs the release
review fetches for each provider, using the review's own fetcher and a plain browser-like
client, and prints a table. Delete this file with its workflow once the report is read.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests  # noqa: E402

from core.documentary_research_engine import fetch_source_page  # noqa: E402

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/125.0 Safari/537.36")

URLS = [
    ("Pixabay", "licence page", "https://pixabay.com/service/license-summary/"),
    ("Pixabay", "item page", "https://pixabay.com/videos/id-308076/"),
    ("Coverr", "licence page", "https://coverr.co/license"),
    ("Openverse", "site", "https://openverse.org/"),
    ("Creative Commons", "CC BY 4.0 deed", "https://creativecommons.org/licenses/by/4.0/"),
    ("Creative Commons", "CC0 deed", "https://creativecommons.org/publicdomain/zero/1.0/"),
    ("Wikimedia Commons", "item page", "https://commons.wikimedia.org/wiki/File:Dam.jpg"),
    ("NASA", "licence page", "https://www.nasa.gov/nasa-brand-center/images-and-media/"),
    ("Library of Congress", "site", "https://www.loc.gov/"),
    ("Internet Archive", "site", "https://archive.org/"),
    ("DVIDS", "terms", "https://api.dvidshub.net/docs/tos"),
    ("Mixkit", "licence page", "https://mixkit.co/license/"),
]


def probe_review(url: str) -> str:
    """What the release review itself gets: its own fetcher, its own client."""
    try:
        text = fetch_source_page(url)
        return f"read {len(text)} chars"
    except Exception as exc:  # noqa: BLE001 - the failure mode is the measurement
        return f"REFUSED: {str(exc)[:120]}"


def probe_browser(url: str) -> str:
    """What a browser-like client gets, to separate bot filtering from unavailability."""
    try:
        response = requests.get(url, headers={"User-Agent": UA}, timeout=(10, 30), allow_redirects=True)
        kind = response.headers.get("content-type", "").split(";")[0]
        return f"{response.status_code} {kind} {len(response.content)} B"
    except Exception as exc:  # noqa: BLE001
        return f"ERROR {type(exc).__name__}: {str(exc)[:100]}"


def main() -> int:
    print("| provider | page | url | review fetcher | browser-like client |")
    print("|---|---|---|---|---|")
    for provider, kind, url in URLS:
        print(f"| {provider} | {kind} | {url} | {probe_review(url)} | {probe_browser(url)} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
