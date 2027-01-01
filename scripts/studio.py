#!/usr/bin/env python3
"""Unified AI Studio CLI (mission §5.6).

One entry point for environment diagnostics, production planning,
execution, resume, status, validation, quality inspection, packaging and
approval verification.  Users select content type, language, duration and
production mode through the structured production request — never by
editing source code.

Examples:
    python3 scripts/studio.py diagnostics
    python3 scripts/studio.py plan    request.json
    python3 scripts/studio.py validate request.json
    python3 scripts/studio.py check   request.json
    python3 scripts/studio.py run     request.json
    python3 scripts/studio.py resume  request.json
    python3 scripts/studio.py status  out/
    python3 scripts/studio.py quality out/final.mp4
    python3 scripts/studio.py package out/
    python3 scripts/studio.py approval-verify out/publishing_package.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import studio_controller as controller


def _emit(result) -> None:
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _status_from_dir(directory: Path) -> dict:
    if not directory.is_dir():
        raise ValueError(f"Not a directory: {directory}")
    states = sorted(directory.glob("studio_state*.json"))
    stages = directory / "studio_stages.json"
    result = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in states} if states else {"status": "NOT_STARTED"}
    if stages.is_file():
        result["studio_stages.json"] = json.loads(stages.read_text(encoding="utf-8"))
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="studio", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("diagnostics", "plan", "validate", "check",
                                            "run", "resume", "status", "quality",
                                            "package", "approval-verify"))
    parser.add_argument("target", nargs="?", help="Request spec, media file, build "
                        "directory or publishing package depending on the command")
    parser.add_argument("--approve-stills", action="store_true",
                        help="Opt in to still approval when a run needs it")
    args = parser.parse_args(argv)

    try:
        if args.command == "diagnostics":
            _emit(controller.diagnostics())
            return 0
        if args.target is None:
            parser.error(f"{args.command} requires a target path")
        target = Path(args.target)
        if args.command == "plan":
            _root, request, plan = controller.load_production_request(target)
            _emit(plan)
            return 0
        if args.command in ("validate", "check", "run", "resume", "quality"):
            argv = [args.command, str(target)]
            if args.approve_stills:
                argv.append("--approve-stills")
            controller.main(argv)
            return 0
        if args.command == "status":
            _emit(_status_from_dir(target if target.is_dir() else target.parent))
            return 0
        if args.command == "package":
            _emit(controller.build_package(target))
            return 0
        if args.command == "approval-verify":
            _emit(controller.verify_approval(target))
            return 0
    except (ValueError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        _emit({"status": "ERROR", "error": str(exc), "command": args.command})
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
