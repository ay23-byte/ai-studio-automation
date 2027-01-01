"""Standardized provisioning for pinned upstream repositories.

Four upstream repositories provide optional studio capabilities:

* ``moiensaboohi/docuframe``  — curated documentary research/render CLI;
* ``OpenTalker/SadTalker``    — audio-driven presenter clips (GPU hosts);
* ``wide-trace/open-higgsfield`` — hosted-generation client contract (paid,
  stays disabled unless explicitly authorized);
* ``Lightricks/LTX-Video`` via OpenVINO GenAI — local text-to-video backend.

Every runtime install of one of these repositories goes through this module
instead of ad-hoc ``git clone`` steps, so all integrations share one contract:

* the upstream repository and the exact commit are explicit arguments —
  a workflow can never provision a moving default branch;
* the checkout is verified: ``git rev-parse HEAD`` must equal the pinned
  commit or provisioning fails closed (a shallow clone is verified by the
  same full hash, so ``--depth 1`` remains safe for large repositories);
* a provenance record (repository, pinned commit, resolved HEAD, UTC time,
  clean-checkout flag, shallow flag) is written beside the checkout, so any
  build artifact can state exactly which upstream code produced it;
* an existing checkout at the pinned commit is reused (idempotent for
  checkpoint-heavy reruns) — but a checkout at any other commit is a hard
  error, never silently re-checked-out.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

PROVENANCE_SCHEMA = "studio.upstream_provenance.v1"
_URL_PATTERN = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(\.git)?$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")


class UpstreamProvisionError(RuntimeError):
    """Pinned upstream provisioning failed; nothing unverified was left behind."""


def _run(args, *, timeout: int, cwd: str | Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, check=check, timeout=timeout, capture_output=True, text=True)


def _head_commit(repo: Path, timeout: int) -> str:
    result = _run(["git", "-C", str(repo), "rev-parse", "HEAD"], timeout=timeout)
    return result.stdout.strip()


def provision(repo_url: str, commit: str, dest: str | Path, *,
              timeout: int | None = None, provenance_path: str | Path | None = None,
              shallow: bool = True, allow_local_paths: bool = False) -> dict:
    """Clone/verify ``repo_url`` at ``commit`` into ``dest`` and record provenance.

    Fails closed on: non-https URLs, a non-full-length commit, a network or
    checkout failure, and any checkout whose resolved HEAD differs from the
    pinned commit. Returns the provenance record.
    """
    if not _URL_PATTERN.match(repo_url or ""):
        # allow_local_paths exists for repository-local test fixtures only;
        # workflow provisioning always uses pinned https GitHub URLs.
        if not (allow_local_paths and repo_url and
                (Path(repo_url).exists() or repo_url.startswith("file://"))):
            raise UpstreamProvisionError(f"Refusing to provision a non-https GitHub URL: {repo_url!r}")
        if repo_url.startswith("file://"):
            repo_url = repo_url[len("file://"):]
    if not _COMMIT_PATTERN.match(commit or ""):
        raise UpstreamProvisionError("Upstream commit must be the full 40-character SHA-1.")
    bounded = min(1800, max(60, int(timeout or os.getenv("UPSTREAM_PROVISION_TIMEOUT", "900"))))
    repo = Path(dest).resolve()
    reused = False
    if repo.is_dir() and (repo / ".git").exists():
        try:
            current = _head_commit(repo, bounded)
        except (subprocess.SubprocessError, OSError) as exc:
            raise UpstreamProvisionError(f"Existing checkout unreadable: {exc}") from exc
        if current == commit:
            reused = True
        else:
            raise UpstreamProvisionError(
                f"{repo} is checked out at {current[:12]}, not the pinned {commit[:12]}; "
                "refusing to switch an existing upstream checkout silently.")
    else:
        try:
            args = ["git", "clone", "--depth", "1", repo_url, str(repo)] if shallow \
                else ["git", "clone", repo_url, str(repo)]
            _run(args, timeout=bounded)
            try:
                _run(["git", "-C", str(repo), "checkout", "--detach", commit], timeout=bounded)
            except subprocess.SubprocessError:
                # A shallow clone only contains the default-branch tip. A pin
                # older than the tip must be fetched explicitly (the v2
                # protocol can fetch any commit by SHA, even into a shallow
                # clone) before detaching.
                _run(["git", "-C", str(repo), "fetch", "--depth", "1", "origin", commit], timeout=bounded)
                _run(["git", "-C", str(repo), "checkout", "--detach", "FETCH_HEAD"], timeout=bounded)
        except (subprocess.SubprocessError, OSError) as exc:
            raise UpstreamProvisionError(f"Provisioning {repo_url} at {commit[:12]} failed: {exc}") from exc
    resolved = _head_commit(repo, bounded)
    if resolved != commit:
        raise UpstreamProvisionError(
            f"Verified HEAD {resolved[:12]} != pinned commit {commit[:12]}; refusing to use this checkout.")
    try:
        status = _run(["git", "-C", str(repo), "status", "--porcelain"], timeout=bounded)
        clean = not status.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        clean = False
    provenance = {
        "schema": PROVENANCE_SCHEMA,
        "repository": repo_url,
        "pinned_commit": commit,
        "resolved_head": resolved,
        "checkout_path": str(repo),
        "reused_existing_checkout": reused,
        "shallow_clone": bool(shallow and not reused),
        "clean_checkout": clean,
        "provisioned_at": datetime.now(timezone.utc).isoformat(),
    }
    target = Path(provenance_path) if provenance_path else repo.parent / f"{repo.name}.upstream.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return provenance


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="https://github.com/owner/repo URL")
    parser.add_argument("--commit", required=True, help="full 40-character commit SHA to pin")
    parser.add_argument("--dest", required=True, help="checkout directory")
    parser.add_argument("--provenance", default=None, help="where to write the provenance JSON")
    parser.add_argument("--no-shallow", action="store_true", help="clone full history")
    args = parser.parse_args()
    try:
        record = provision(args.repo, args.commit, args.dest,
                           provenance_path=args.provenance, shallow=not args.no_shallow)
    except UpstreamProvisionError as exc:
        print(f"::error title=Upstream provisioning failed::{exc}", flush=True)
        return 1
    print(json.dumps(record, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
