"""Project-scoped publishing actions and read-only YouTube receipts."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from filelock import FileLock, Timeout

from core import config, db, projects


def _job(project_id: int, job_id: int) -> dict:
    row = db.get_video(job_id)
    if row is None or row["project_id"] != project_id:
        raise projects.ProjectNotFound("Video job does not exist in this project.")
    return row


def job_channel_profile(project_id: int, job_id: int) -> dict | None:
    profile_id = _job(project_id, job_id).get("channel_profile_id")
    if profile_id is None:
        return None
    return next((profile for profile in db.list_channel_profiles() if profile["id"] == profile_id), None)


def prepare_release(project_id: int, job_id: int) -> dict:
    """Run the existing exact-file review gate without calling YouTube."""
    from core.publish import publish_job

    _job(project_id, job_id)
    return publish_job(job_id, dry_run=True, strict_private=True, notify=False)


def upload_private(project_id: int, job_id: int, reviewed_sha: str) -> dict:
    from core.publish import publish_job

    _job(project_id, job_id)
    config.BUILD_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(config.BUILD_DIR / ".channel-studio-upload.lock"), timeout=0):
            return publish_job(job_id, strict_private=True, expected_review_sha=reviewed_sha, notify=False)
    except Timeout:
        raise ValueError("Another Channel Studio release is in progress.") from None


def release_receipt(project_id: int, job_id: int) -> dict | None:
    """Read the last persisted upload result without exposing raw provider errors."""
    row = _job(project_id, job_id)
    path = config.BUILD_DIR / f"job_{job_id}" / "upload_result.json"
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(receipt, dict) or receipt.get("job_id") != job_id:
        return None
    if row.get("youtube_id") and receipt.get("youtube_id") != row["youtube_id"]:
        return None
    return {key: receipt.get(key) for key in
            ("status", "youtube_id", "privacy", "privacy_verified", "publish_at", "channel_id", "processing")}


def check_uploaded_video(project_id: int, job_id: int) -> dict:
    """Verify live state without issuing any upload, privacy or scheduling write."""
    from core import uploader

    row = _job(project_id, job_id)
    if not row.get("youtube_id"):
        raise ValueError("This job has no linked YouTube video.")
    channel = uploader.verify_channel(force=True)
    if not channel.get("verified") or not channel.get("id"):
        raise RuntimeError("The configured channel could not be verified.")
    status = uploader.get_video_status(row["youtube_id"])
    return {
        "youtube_id": row["youtube_id"],
        "found": bool(status.get("found")),
        "same_channel": status.get("channel_id") == channel["id"],
        "channel_id": channel["id"],
        "privacy": status.get("privacy_status"),
        "publish_at": status.get("publish_at"),
        "upload_status": status.get("upload_status"),
    }


def apply_project_thumbnail(project_id: int, job_id: int, asset_id: str) -> None:
    """Set a saved project thumbnail on a linked private video."""
    from core import asset_studio, uploader

    video_id = _job(project_id, job_id).get("youtube_id")
    if not video_id:
        raise ValueError("Upload the video privately before applying a thumbnail.")
    asset = asset_studio.get_asset(project_id, asset_id)
    if asset["provider"] != "thumbnail":
        raise ValueError("Select a saved Thumbnail Studio export.")
    image = asset_studio.asset_path(project_id, asset_id)
    with image.open("rb") as stream:
        jpeg = stream.read(2_000_001)
    if not 0 < len(jpeg) <= 2_000_000 or hashlib.sha256(jpeg).hexdigest() != asset["media"].get("sha256"):
        raise ValueError("The saved thumbnail changed or exceeds the upload size limit.")
    # Upload the checked bytes, even if the source file changes after validation.
    with TemporaryDirectory() as directory:
        snapshot = Path(directory) / "thumbnail.jpg"
        snapshot.write_bytes(jpeg)
        uploader.set_video_thumbnail(video_id, snapshot, job_id=job_id)
