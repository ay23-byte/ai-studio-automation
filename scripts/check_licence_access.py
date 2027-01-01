#!/usr/bin/env python3
"""Re-measure which providers' licence pages a machine can read.

``core/licence_access.py`` decides which provider is tried first when a Short needs real
material, so its table must be a measurement rather than an assumption. Run this from the
machine that will run the release review (a GitHub Actions runner), paste the table into
``docs/audit/licence-page-access.txt`` with its date and run URL, and update
``MEASUREMENTS`` if anything changed.

It only reads public pages: no API keys, no uploads.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests  # noqa: E402

from core.documentary_research_engine import fetch_source_page  # noqa: E402
from core.licence_access import MEASUREMENTS  # noqa: E402

BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/125.0 Safari/537.36")

# One item page and one licence/terms page per provider: the two URLs the release review
# reads for that provider's assets.
PAGES = [
    ("Wikimedia Commons", "item page", "https://commons.wikimedia.org/wiki/File:Dam.jpg"),
    ("Wikimedia Commons", "licence page", "https://creativecommons.org/licenses/by/4.0/"),
    ("Pixabay", "item page", "https://pixabay.com/videos/id-308076/"),
    ("Pixabay", "licence page", "https://pixabay.com/service/license-summary/"),
    ("Openverse", "item page", "https://openverse.org/"),
    ("Openverse", "licence page", "https://creativecommons.org/publicdomain/zero/1.0/"),
    ("Coverr", "licence page", "https://coverr.co/license"),
    ("NASA", "licence page", "https://www.nasa.gov/nasa-brand-center/images-and-media/"),
    ("Library of Congress", "licence page", "https://www.loc.gov/"),
    ("DVIDS", "licence page", "https://api.dvidshub.net/docs/tos"),
    ("Mixkit", "licence page", "https://mixkit.co/license/"),
    ("Internet Archive", "item page", "https://archive.org/details/prelinger"),
]


def probe_review(url: str) -> str:
    """What the release review gets: its own fetcher, its own client."""
    try:
        page = fetch_source_page(url)
    except Exception as exc:  # noqa: BLE001 - the failure mode is the measurement
        return f"REFUSED: {str(exc)[:120]}"
    return f"read {page.get('text_chars', len(page.get('text') or ''))} chars"


def probe_browser(url: str) -> str:
    """A browser-like client, to separate bot filtering from an unreachable site."""
    try:
        response = requests.get(url, headers={"User-Agent": BROWSER_UA}, timeout=(10, 30))
        kind = response.headers.get("content-type", "").split(";")[0]
        return f"{response.status_code} {kind} {len(response.content)} B"
    except Exception as exc:  # noqa: BLE001
        return f"ERROR {type(exc).__name__}: {str(exc)[:100]}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="restrict to one provider name")
    args = parser.parse_args(argv)
    print("| provider | page | url | review fetcher | browser-like client |")
    print("|---|---|---|---|---|")
    for provider, kind, url in PAGES:
        if args.only and args.only.lower() not in provider.lower():
            continue
        print(f"| {provider} | {kind} | {url} | {probe_review(url)} | {probe_browser(url)} |")
    print()
    print("Recorded policies:")
    for name, entry in MEASUREMENTS.items():
        print(f"- {name}: item_page={entry.get('item_page')} licence_page={entry.get('licence_page')}"
              f" — {entry.get('notes')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
