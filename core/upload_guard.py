"""Fail-closed local intent records for private uploads.

A resumable upload may reach YouTube before the client receives its ID. The
intent is atomically written *before* the network call. An unfinished intent
must be reconciled; a missing marker or API uncertainty never authorises a blind
retry. These records survive ordinary process termination on the same storage;
they are not a distributed lock, a power-loss durability guarantee or shared
state for independent machines or ephemeral GitHub runners.
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from core.review_contract import write_json

# Preserve these local records even when an upload never returned an ID.
RELEASE_EVIDENCE_NAMES = ("upload_intent.json", ".private-release.lock", "release_report.json",
                          "release_report.md", "youtube-upload-result.json")


class UploadReconciliationRequired(RuntimeError):
    """A previous upload may exist; inspect YouTube before trying again."""


class ReviewPackageBusy(RuntimeError):
    """A local package is being built or used by a release."""


@contextmanager
def review_package_lock(package_dir: Path):
    """Lock a package outside its replaceable directory, without extra dependencies.

    All package builders and release readers sharing this path must use this
    lock. Never unlink the lock file: a process holding the old inode would no
    longer exclude another process. OS locks are released on process exit. They
    do not coordinate independent filesystems or deleted/recreated parents.
    """
    root = Path(package_dir).resolve()
    if root == root.parent:
        raise ValueError("The filesystem root cannot be a review package.")
    root.parent.mkdir(parents=True, exist_ok=True)
    lock_path = root.parent / f".{root.name}.review-package.lock"
    with lock_path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ReviewPackageBusy("Another build or release of this review package is already in progress.") from exc
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ReviewPackageBusy("Another build or release of this review package is already in progress.") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def job_lock(build_root: Path, job_id: int):
    """One local lock for upload, public approval, scheduling and thumbnail edits."""
    if type(job_id) is not int or job_id < 1:
        raise ValueError("A positive integer job ID is required.")
    from filelock import FileLock
    directory = Path(build_root) / ".upload-locks"
    directory.mkdir(parents=True, exist_ok=True)
    return FileLock(str(directory / f"job-{job_id}.lock"), timeout=0)


class UploadIntent:
    def __init__(self, build_dir: Path, marker: str, video_sha256: str):
        self.path = Path(build_dir) / "upload_intent.json"
        self.marker = marker
        self.digest = video_sha256

    def _write(self, status: str, video_id: str | None = None) -> None:
        write_json(self.path, {"schema_version": 1, "status": status, "marker": self.marker,
                               "video_sha256": self.digest, "youtube_id": video_id,
                               "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})

    def begin(self, find_existing) -> str | None:
        """Record intent, or return the known remote ID after a safe reconciliation."""
        if self.path.exists() or self.path.is_symlink():
            try:
                previous = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise UploadReconciliationRequired("The earlier upload intent is unreadable; inspect YouTube before retrying.") from exc
            if isinstance(previous, dict) and previous.get("status") == "bookkeeping_pending":
                raise UploadReconciliationRequired(
                    "Private upload exists but local records are incomplete. Reconcile before retrying.")
            if (not isinstance(previous, dict) or previous.get("schema_version") != 1
                    or previous.get("status") not in {"pending", "unknown", "unverified", "verified"}):
                raise UploadReconciliationRequired("The earlier upload intent is invalid; inspect YouTube before retrying.")
            if previous.get("marker") != self.marker or previous.get("video_sha256") != self.digest:
                raise UploadReconciliationRequired("A previous upload intent has different content or marker; inspect YouTube before retrying.")
            expected = previous.get("youtube_id")
            existing = find_existing(self.marker)  # API errors propagate; never upload on uncertainty
            if not existing or (expected and str(existing) != str(expected)):
                raise UploadReconciliationRequired(
                    "The earlier upload outcome is unresolved; inspect the channel and reconcile it before retrying"
                    + (f" (known video ID: {expected})." if expected else "."))
            self._write("unverified", str(existing))
            return str(existing)
        self._write("pending")
        return None

    def unverified(self, video_id: str | None) -> None:
        self._write("unverified" if video_id else "unknown", str(video_id) if video_id else None)

    @contextmanager
    def bookkeeping(self, video_id: str):
        """Only mark success after every required local record has been saved."""
        try:
            self._write("bookkeeping_pending", str(video_id))
            yield
            self.verified(video_id)
        except Exception as exc:
            raise UploadReconciliationRequired(
                "A private upload exists but local records could not be saved. "
                "Reconcile the upload intent with the channel before retrying."
            ) from exc

    def verified(self, video_id: str) -> None:
        self._write("verified", str(video_id))
