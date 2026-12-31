"""Import channel-exported curves. Only aggregate drop rates are persisted."""
import argparse
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.studio_feedback import retention_profile, ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, help="JSON mapping format to videos with id and retention ratios")
    parser.add_argument("--output", type=Path, default=ROOT / "retention_feedback.json")
    args = parser.parse_args()
    data = json.loads(args.source.read_text(encoding="utf-8"))
    if not data or set(data) - {"documentary", "shorts"}:
        parser.error("Expected documentary or shorts")
    profiles = {kind: retention_profile(rows) for kind, rows in data.items()}
    temp = args.output.with_suffix(".json.tmp")
    temp.write_text(json.dumps(profiles, indent=2) + "\n", encoding="utf-8")
    temp.replace(args.output)


if __name__ == "__main__":
    main()
