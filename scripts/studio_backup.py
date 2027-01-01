"""Create, verify or restore a local studio recovery archive."""

import argparse
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    operations = parser.add_subparsers(dest="command", required=True)
    for command in ("create", "verify", "restore"):
        entry = operations.add_parser(command)
        entry.add_argument("archive", type=Path)
        if command == "restore":
            entry.add_argument("destination", type=Path, help="A new directory for an isolated restore.")
    args = parser.parse_args()
    from core import studio_backup

    try:
        if args.command == "create":
            result = studio_backup.create_archive(args.archive)
        elif args.command == "verify":
            result = studio_backup.verify_archive(args.archive)
        else:
            result = studio_backup.restore_archive(args.archive, args.destination)
    except (OSError, ValueError, zipfile.BadZipFile, sqlite3.DatabaseError) as exc:
        print(f"Recovery operation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
