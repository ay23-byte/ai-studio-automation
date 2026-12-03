"""Read-only evidence collection for an exact reviewed project release."""

import re
from pathlib import Path

from core import db, local_review, projects, review_contract as contract

_COMMIT = re.compile(r"[0-9a-f]{40}")
_MARKER = "AI-STUDIO-REVIEWED-SHA256:"


def certify(project_id: int, job_id: int, package_dir: Path, *, commit: str,
            run_id: str | None = None, live_readback: bool = False) -> dict:
    """Check project, artifact and human review identity, with optional YouTube read-back."""
    commit = commit.strip().lower()
    if not _COMMIT.fullmatch(commit):
        raise ValueError("Supply the full 40-character build commit SHA.")
    if run_id is not None and not re.fullmatch(r"[1-9][0-9]*", run_id):
        raise ValueError("Workflow run ID must be a positive numeric ID.")

    row = db.get_video(job_id)
    if row is None or row.get("project_id") != project_id:
        raise projects.ProjectNotFound("Production job does not exist in this project.")
    expected_mode = local_review.mode_for(row)
    manifest = contract.read_manifest(package_dir)
    source = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    record = {
        "schema_version": 1,
        "checked_at": contract.now_iso(),
        "project_id": project_id,
        "pipeline_job_id": job_id,
        "mode": expected_mode,
        "status": "blocked",
        "source": {"commit": source.get("commit"), "workflow_run_id": source.get("workflow_run_id")},
        "blocking": [],
        "youtube": {"status": "not_checked"},
    }
    problems = record["blocking"]
    if source.get("commit") != commit:
        problems.append("The review package does not record the expected build commit.")
    if run_id is not None and str(source.get("workflow_run_id") or "") != run_id:
        problems.append("The review package does not record the expected workflow run.")
    if str(source.get("pipeline_job_id") or "") != str(job_id):
        problems.append("The review package was built for a different production job.")
    if problems:
        return record

    video = Path(row.get("video_path") or "")
    if not video.is_file():
        problems.append("The registered job MP4 is missing.")
        return record
    expected_sha = contract.sha256_file(video)
    evaluation = contract.evaluate_release(package_dir, expected_mode=expected_mode, expected_sha256=expected_sha,
                                           expected_run_id=run_id, decode=True)
    if evaluation.get("manifest_fingerprint") != manifest.get("fingerprint") or evaluation.get("source") != source:
        problems.append("The review manifest changed during the check. Run certification on a stable package.")
        return record
    record.update({
        "review_package_job_id": evaluation.get("job_id"),
        "video_sha256": evaluation.get("video_sha256"),
        "manifest_fingerprint": evaluation.get("manifest_fingerprint"),
        "reviewed_at": evaluation.get("reviewed_at"),
        "qa_statuses": evaluation.get("qa_statuses", {}),
    })
    for component, fields in (("narration", ("provider", "voice", "language", "fallback_used")),
                              ("script", ("provider", "model", "fallback_used"))):
        metadata = manifest.get(component)
        record[component] = {key: metadata.get(key) for key in fields} if isinstance(metadata, dict) else {}
    if not evaluation.get("allowed"):
        problems.extend(evaluation.get("blocking") or ["The review package failed its release checks."])
        return record

    record["status"] = "artifact_review_passed"
    if live_readback:
        record["youtube"] = _read_youtube(row.get("youtube_id"), expected_sha)
        if record["youtube"]["status"] == "passed":
            record["status"] = "live_readback_passed"
        else:
            record["status"] = "blocked"
            problems.extend(record["youtube"]["blocking"])
    return record


def _read_youtube(video_id: str | None, digest: str) -> dict:
    from core import uploader

    result = {"status": "blocked", "youtube_id": video_id, "blocking": []}
    problems = result["blocking"]
    if not video_id:
        problems.append("The project job has no stored YouTube video ID.")
        return result
    try:
        channel = uploader.verify_channel(force=True)
        if not channel.get("verified") or not channel.get("id"):
            problems.append("The configured YouTube channel could not be verified.")
            return result
        stored = uploader.get_video_status(video_id, include_description=True)
    except Exception:
        problems.append("YouTube read-back failed. Check OAuth credentials, API access and the configured channel.")
        return result

    result.update({"channel_id": channel["id"], "privacy": stored.get("privacy_status"),
                   "upload_status": stored.get("upload_status"), "scheduled": bool(stored.get("publish_at"))})
    if not stored.get("found"):
        problems.append("The video could not be read on YouTube.")
    else:
        if stored.get("channel_id") != channel["id"]:
            problems.append("The video belongs to a different channel.")
        if stored.get("privacy_status") != "private" or stored.get("publish_at"):
            problems.append("The video is not private and unscheduled.")
        if stored.get("upload_status") != "processed":
            problems.append("YouTube has not confirmed that the video finished processing.")
        # The marker is metadata written by the guarded release, not a hash of YouTube's transcoded stream.
        markers = [line.strip() for line in str(stored.get("description") or "").splitlines()
                   if line.strip().startswith(_MARKER)]
        if markers != [_MARKER + digest]:
            problems.append("The YouTube description has no unique marker matching the reviewed video SHA-256.")
    if not problems:
        result["status"] = "passed"
    return result
