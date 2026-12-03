"""Release a reviewed news Short privately through the shared review contract.

The old one-field ``approved_private_upload`` JSON was not tied to a video or
metadata and is no longer sufficient. Supply decisions exported from the
review package and explicitly confirm the private upload. This command never
publishes or schedules a video.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import review_contract as contract
from scripts.release_review_package import release_package


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", help="JSON metadata; it must match the reviewed manifest")
    parser.add_argument("approval", help="Complete decisions exported from the review dashboard")
    parser.add_argument("--video", default="output/daily_news/rendered/review_short.mp4")
    parser.add_argument("--qa", default="output/daily_news/rendered/technical_qa.json")
    parser.add_argument("--package-dir", required=True, help="The exact shared review package")
    parser.add_argument("--source-run-id", help="Numeric source build run id, if built by GitHub Actions")
    parser.add_argument("--confirm-private-upload", action="store_true")
    args = parser.parse_args(argv)
    if not args.confirm_private_upload:
        raise ValueError("Explicit --confirm-private-upload is required; nothing was uploaded.")
    video = Path(args.video)
    if not video.is_file():
        raise FileNotFoundError(video)
    qa = json.loads(Path(args.qa).read_text(encoding="utf-8"))
    if qa.get("status") != "PASS":
        raise ValueError("Technical QA must PASS before upload.")
    requested = json.loads(Path(args.metadata).read_text(encoding="utf-8"))
    reviewed = contract.approved_publish_metadata(contract.read_manifest(args.package_dir))
    for key in ("title", "description", "tags"):
        if requested.get(key) != reviewed[key]:
            raise ValueError(f"The supplied {key} differs from the reviewed package.")
    for key in ("category_id", "contains_synthetic"):
        if key in requested and requested[key] != reviewed[key]:
            raise ValueError(f"The supplied {key} differs from the reviewed package.")
    digest = contract.sha256_file(video)
    report = release_package(args.package_dir, args.approval, digest, True,
                             expected_mode="daily_news", source_run_id=args.source_run_id)
    result = report["upload"]
    print(json.dumps({"video_id": result["video_id"], "url": result["url"],
                      "privacy": result["privacy_status_read_back"],
                      "privacy_verified": report["outcome"] == "uploaded_private_verified",
                      "scheduled": False, "public_publish_performed": False}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
