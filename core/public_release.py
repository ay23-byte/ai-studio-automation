"""Explicit, version- and metadata-bound public scheduling for local jobs.

An approval is a local human decision, not authentication. Run the dashboard on
an access-controlled local machine; this module does not make Streamlit safe to
expose on the public internet. The remote snapshot is checked immediately before
scheduling. YouTube does not provide an original-file checksum, so the upload is
bound using the SHA-256 marker written during the reviewed private upload.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core import config, db

SCHEMA_VERSION = 1
APPROVAL_FILE = "public_release_approval.json"


class PublicApprovalRequired(RuntimeError):
    """A public action has no valid human approval for the current video."""


def _utc(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise PublicApprovalRequired("Choose a timezone-aware public release time.")
    moment = value.astimezone(timezone.utc)
    if moment <= datetime.now(timezone.utc) + timedelta(minutes=15):
        raise PublicApprovalRequired("The public release time must be at least 15 minutes away.")
    return moment.isoformat(timespec="seconds")


def _digest(value: dict[str, Any]) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _job(job_id: int) -> tuple[dict, Path]:
    if type(job_id) is not int or job_id < 1:
        raise PublicApprovalRequired("A valid local video job is required.")
    row = db.get_video(job_id)
    if not row or not row.get("youtube_id") or not row.get("video_path"):
        raise PublicApprovalRequired("The job has no rendered video and verified private upload.")
    if row.get("scheduled_at"):
        raise PublicApprovalRequired("This job is already scheduled; review it on YouTube.")
    return row, Path(config.BUILD_DIR) / f"job_{job_id}"


def prepare(job_id: int, publish_at: datetime, *, youtube=None) -> dict[str, Any]:
    """Read the exact local file, private-upload receipt and current remote metadata."""
    from core import local_review, review_contract, uploader

    planned = _utc(publish_at)
    row, build_dir = _job(job_id)
    video = Path(str(row["video_path"]))
    if not video.is_file():
        raise PublicApprovalRequired("The reviewed video file is missing.")
    digest = review_contract.sha256_file(video)
    review = local_review.review_status(row, build_dir)
    if not review.get("ok") or review.get("video_sha256") != digest:
        raise PublicApprovalRequired("The current file does not have an exact-file human review.")
    try:
        receipt = json.loads((build_dir / "upload_result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublicApprovalRequired("A verified private upload receipt is missing or invalid.") from exc
    if (not isinstance(receipt, dict) or receipt.get("status") != "uploaded"
            or receipt.get("privacy_verified") is not True
            or receipt.get("youtube_id") != row["youtube_id"]):
        raise PublicApprovalRequired("The private upload receipt is not verified for this YouTube video.")
    receipt_digest = receipt.get("video_sha256")
    if not isinstance(receipt_digest, str) or receipt_digest.lower() != digest:
        raise PublicApprovalRequired("The private upload receipt lacks the current reviewed video hash.")

    yt = youtube or uploader.build("youtube", "v3", credentials=uploader._creds(), cache_discovery=False)
    channel = uploader.verify_channel(yt, force=True)
    if not channel.get("verified") or not channel.get("id"):
        raise PublicApprovalRequired("The connected YouTube channel is not verified.")
    remote = uploader.get_video_release_snapshot(str(row["youtube_id"]), youtube=yt)
    if (not remote.get("found") or remote.get("privacy_status") != "private"
            or remote.get("publish_at") or remote.get("channel_id") != channel["id"]
            or receipt.get("channel_id") != channel["id"]
            or remote.get("upload_status") not in {"uploaded", "processed"}):
        raise PublicApprovalRequired("YouTube did not confirm an unscheduled, private video on the verified channel.")
    metadata = remote.get("metadata")
    if not isinstance(metadata, dict) or not str(metadata.get("title") or "").strip():
        raise PublicApprovalRequired("YouTube did not return the video's current metadata.")
    marker = f"AI-STUDIO-REVIEWED-SHA256:{digest}"
    if marker not in str(metadata.get("description") or "").splitlines():
        raise PublicApprovalRequired("The remote description does not contain the reviewed-video hash marker.")
    snapshot = {"job_id": job_id, "youtube_id": str(row["youtube_id"]),
                "channel_id": channel["id"], "video_sha256": digest,
                "metadata": metadata, "contains_synthetic": remote.get("contains_synthetic"),
                "publish_at_utc": planned}
    return {"snapshot": snapshot, "snapshot_sha256": _digest(snapshot)}


def approve(job_id: int, publish_at: datetime, expected_snapshot_sha256: str, *,
            reviewer: str, notes: str) -> dict[str, Any]:
    """Serialize approval against local uploads, schedules and thumbnail edits."""
    from filelock import Timeout
    from core.upload_guard import job_lock
    try:
        with job_lock(config.BUILD_DIR, job_id):
            return _approve_locked(job_id, publish_at, expected_snapshot_sha256, reviewer=reviewer, notes=notes)
    except Timeout as exc:
        raise PublicApprovalRequired("Another release operation is already in progress for this job.") from exc


def _approve_locked(job_id: int, publish_at: datetime, expected_snapshot_sha256: str, *,
                    reviewer: str, notes: str) -> dict[str, Any]:
    """Record the operator's decision only if the inspected snapshot is still current."""
    reviewer, notes = str(reviewer or "").strip(), str(notes or "").strip()
    if not 2 <= len(reviewer) <= 120 or not 20 <= len(notes) <= 2000:
        raise PublicApprovalRequired("Enter a reviewer name and 20–2,000 characters of decision notes.")
    prepared = prepare(job_id, publish_at)
    if not secrets.compare_digest(str(expected_snapshot_sha256 or ""), prepared["snapshot_sha256"]):
        raise PublicApprovalRequired("The video, release time or remote metadata changed; inspect it again.")
    _, build_dir = _job(job_id)
    build_dir.mkdir(parents=True, exist_ok=True)
    record = {"schema_version": SCHEMA_VERSION, **prepared, "reviewer": reviewer, "notes": notes,
              "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    fd, temporary = tempfile.mkstemp(prefix=".public-approval-", suffix=".tmp", dir=build_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, build_dir / APPROVAL_FILE)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return record


def assert_schedule_approved(job_id: int, video_id: str, publish_at: datetime, *, youtube=None) -> dict:
    """Re-read and compare every bound input immediately before a scheduling write."""
    row, build_dir = _job(job_id)
    if str(row["youtube_id"]) != str(video_id):
        raise PublicApprovalRequired("The approved job is linked to a different YouTube video.")
    try:
        approval = json.loads((build_dir / APPROVAL_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublicApprovalRequired("No explicit public-release approval exists for this job.") from exc
    if (not isinstance(approval, dict) or approval.get("schema_version") != SCHEMA_VERSION
            or len(str(approval.get("reviewer") or "").strip()) < 2
            or len(str(approval.get("notes") or "").strip()) < 20):
        raise PublicApprovalRequired("The public-release approval is incomplete.")
    prepared = prepare(job_id, publish_at, youtube=youtube)
    recorded = str(approval.get("snapshot_sha256") or "")
    if (not secrets.compare_digest(recorded, prepared["snapshot_sha256"])
            or approval.get("snapshot") != prepared["snapshot"]):
        raise PublicApprovalRequired("The video, remote metadata or release time changed; a new approval is required.")
    return approval
