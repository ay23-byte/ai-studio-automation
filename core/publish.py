"""Upload orchestration shared by the CLI, the daily runner and the dashboard.

One code path now performs, in order: release gate (including the human review
of the exact MP4, see ``core/local_review.py``) → duplicate check (ledger,
database, channel marker) → PRIVATE upload to the verified channel → read-back
of stored privacy and reviewed metadata → ledger and database bookkeeping.
A playlist may be updated only if it is private; unreviewed thumbnails and
comments are not silently applied. ``run.py upload`` and
``run_daily.py --upload-latest`` previously carried two diverging copies of this
logic, neither of which forced private uploads or prevented duplicates.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from core import config as cfg
from core import dedupe


class DuplicateUpload(RuntimeError):
    """The same subject or job has already been uploaded."""


FINANCE_DISCLAIMERS = {
    "english": "This video is for educational purposes only. It is not investment advice.",
    "hinglish": "Yeh video sirf educational jaankari ke liye hai. Yeh investment advice nahi hai.",
    "hindi": "यह वीडियो सिर्फ़ शैक्षणिक जानकारी के लिए है। यह निवेश सलाह नहीं है।",
}

PLAYLISTS = {
    "finance": "Finance Explained | {channel}",
    "markets": "Share Market | {channel}",
    "money": "Paise ki Samajh | {channel}",
    "power": "पावर के नियम | {channel}",
    "human": "इंसानी व्यवहार | {channel}",
    "physics": "Physics Explained | {channel}",
    "engineering": "Engineering Explained | {channel}",
    "technology": "Technology Explained | {channel}",
    "science": "Science Explained | {channel}",
    "news": "News Explained | {channel}",
}


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def upload_marker(row: dict) -> str:
    """Stable idempotency marker for one subject in one format."""
    from core.db import normalize_format
    fmt = normalize_format(row.get("format"))
    key = row.get("topic_key") or dedupe.topic_key(row.get("title") or f"job-{row.get('id')}")
    return dedupe.upload_marker(fmt, key)


def _description_with_sources(parts, sources, limit=4650):
    """Reserve room for whole citation links and the upload verification markers."""
    url_pattern = r"https?://[^\s<>]+"
    citations = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        url = str(source.get("url") or source.get("link") or "").strip()
        try:
            if not re.fullmatch(url_pattern, url) or not urlsplit(url).hostname:
                continue
        except ValueError:
            continue
        label = " ".join(str(source.get("title") or source.get("publisher") or "Source").split())
        citations.setdefault(url, f"- {label[:90]}\n{url}")

    description = "\n\n".join(part for part in parts if part)
    if len(description) <= limit and citations.keys() <= set(re.findall(url_pattern, description)):
        return description

    # Remove existing copies of structured citations from the prose. Add them
    # back together so a long intro or credits list cannot cut through a URL.
    lines = []
    for line in description.splitlines():
        if line.strip() in {"Sources:", "Sources & Further Reading"} and citations:
            continue
        if any(url in citations for url in re.findall(url_pattern, line)):
            if lines and lines[-1].startswith("- ") and line.strip() in citations:
                lines.pop()
            continue
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    footer = "Sources & Further Reading"
    if citations:
        for citation in citations.values():
            if len(footer) + len(citation) + 1 > limit:
                continue
            footer += "\n" + citation
    else:
        footer = ""
    remaining = limit - len(footer) - (2 if footer else 0)
    prose = "\n".join(lines)
    if len(prose) > remaining:
        # Drop the token crossing the boundary, including any partial URL.
        prose = re.sub(r"\S+$", "", prose[:remaining]) if not prose[remaining].isspace() else prose[:remaining]
    return "\n\n".join(part for part in (prose.strip(), footer) if part)


def build_metadata(row: dict, script: dict, build_dir: Path) -> dict:
    """Title, description and tags for the upload (deterministic; no model call)."""
    from core.db import normalize_format
    from core.script_engine import generate_seo
    fmt = normalize_format(row.get("format"))
    language = str(row.get("language") or "").strip().lower() or None
    chapter_starts = None
    timing = build_dir / "chapter_timing.json"
    if timing.is_file():
        try:
            chapter_starts = [float(item["start"]) for item in json.loads(timing.read_text(encoding="utf-8"))]
        except (OSError, ValueError, KeyError, TypeError):
            chapter_starts = None
    seo = generate_seo(script, language=language, chapter_starts=chapter_starts)
    title = str(row.get("title") or script.get("title") or "Untitled").strip()
    if fmt in {"shorts", "news_short"} and "#shorts" not in title.lower():
        title = title[:91].rstrip() + " #Shorts"
    title = title[:100]

    release = {}
    release_path = build_dir / "release_metadata.json"
    if release_path.is_file():
        try:
            release = json.loads(release_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            release = {}
    parts = [str(release.get("description") or script.get("description") or "").strip()
             or f"{cfg.CHANNEL_NAME} - clear explanations of science, engineering and how things work."]
    if seo.get("chapters"):
        parts.append("Chapters:\n" + "\n".join(seo["chapters"]))
    category = str(row.get("category") or script.get("category") or "").lower()
    if category in {"finance", "markets", "money"}:
        parts.append(FINANCE_DISCLAIMERS.get(seo.get("language"), FINANCE_DISCLAIMERS["english"]))
    credits = build_dir / "credits.txt"
    if fmt != "longform" and credits.is_file():  # documentaries embed credits in release metadata
        try:
            text = credits.read_text(encoding="utf-8").strip()
            lines = [line for line in text.splitlines()
                     if line.strip() and "DOCUMENTARY SOURCE CREDITS" not in line
                     and not line.startswith("No externally sourced")
                     and "Human rights and context review" not in line]
            if lines:
                parts.append("Visual credits:\n" + "\n".join(lines[:15]))
        except OSError:
            pass
    manifest_path = build_dir / "asset_manifest.json"
    # Do not label stock footage as AI-generated. Only use a recorded boolean;
    # an unknown disclosure remains unspecified for the reviewer to resolve.
    synthetic = None
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if type(manifest.get("contains_synthetic_media")) is bool:
                synthetic = manifest["contains_synthetic_media"]
            if manifest.get("ai_generated_count"):
                from core.review_contract import SYNTHETIC_VISUAL_DISCLOSURE
                # Reserve space before long credits and byte-limited descriptions.
                if not parts[0].startswith(SYNTHETIC_VISUAL_DISCLOSURE + "\n") and parts[0] != SYNTHETIC_VISUAL_DISCLOSURE:
                    parts.insert(0, SYNTHETIC_VISUAL_DISCLOSURE)
        except (OSError, ValueError):
            pass
    hashtags = " ".join(seo.get("hashtags", [])[:3])
    if fmt in {"shorts", "news_short"}:
        hashtags = ("#Shorts " + hashtags).strip()
    if hashtags:
        parts.append(hashtags)
    return {"title": title, "description": _description_with_sources(parts, script.get("sources") or []),
            "tags": seo["tags"], "pinned_comment": seo["pinned_comment"],
            "category_id": "25" if fmt == "news_short" else "27",
            "contains_synthetic": synthetic, "language": seo.get("language")}


def _existing_upload(row: dict, ledger: dedupe.Ledger, kind: str) -> dict | None:
    hit = ledger.find(kind, str(row.get("title") or ""), key=str(row.get("topic_key") or ""))
    if hit and hit.get("youtube_id") and hit.get("job_id") != row.get("id"):
        return hit
    # The job database also knows about uploads made before the ledger existed.
    from core.db import normalize_format
    for known in dedupe.known_titles_from_db():
        if (known.get("youtube_id") and known.get("job_id") != row.get("id")
                and normalize_format(known.get("format")) == kind
                and dedupe.is_same_subject(str(row.get("title") or ""), known["title"])):
            return known
    return None


def publish_job(job_id: int, *, wait: bool = False, notify: bool = True, dry_run: bool = False,
                automated: bool = False, strict_private: bool = False, expected_review_sha: str | None = None) -> dict:
    """Serialize a local job's review, upload and verification across processes."""
    if type(job_id) is not int or job_id < 1:
        raise ValueError("A positive integer job ID is required.")
    from filelock import FileLock, Timeout
    from core.upload_guard import ReviewPackageBusy, review_package_lock
    lock_dir = Path(cfg.BUILD_DIR) / ".upload-locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    package = Path(cfg.BUILD_DIR) / f"job_{job_id}" / "shared_review_package"
    try:
        with FileLock(str(lock_dir / f"job-{job_id}.lock"), timeout=0), review_package_lock(package):
            return _publish_job_locked(job_id, wait=wait, notify=notify, dry_run=dry_run,
                                       automated=automated, strict_private=strict_private,
                                       expected_review_sha=expected_review_sha)
    except (Timeout, ReviewPackageBusy) as exc:
        raise RuntimeError("Another build or release for this job is already in progress.") from exc


def _publish_job_locked(job_id: int, *, wait: bool = False, notify: bool = True, dry_run: bool = False,
                        automated: bool = False, strict_private: bool = False,
                        expected_review_sha: str | None = None) -> dict:
    """Upload one finished job privately. Returns a result dict; raises on a block."""
    from core.db import get_video, update_video, normalize_format, record_stage
    from core.notify import send
    from core.release_gate import assert_uploadable

    row = get_video(job_id)
    if not row:
        raise LookupError(f"Job #{job_id} was not found.")
    fmt = normalize_format(row.get("format"))
    build_dir = cfg.BUILD_DIR / f"job_{job_id}"
    if row.get("youtube_id"):
        # An old database ID is not evidence that today's file, decisions or
        # remote metadata match. Recheck the current review and remote state;
        # never turn a stale receipt into a newly verified release.
        from core.local_review import review_status
        from core import uploader
        review = review_status(row, build_dir)
        digest, approved = review.get("video_sha256"), review.get("publish")
        if not review.get("ok") or not digest or not isinstance(approved, dict):
            raise RuntimeError("The existing upload has no valid exact-file human review.")
        if strict_private and not dry_run and digest != expected_review_sha:
            raise ValueError("The reviewed file changed. Run the private release check again.")
        description = uploader.description_with_marker(
            approved["description"], f"AI-STUDIO-REVIEWED-SHA256:{digest}")
        expected = {"title": approved["title"],
                    "description": uploader.description_with_marker(description, upload_marker(row)),
                    "tags": approved["tags"], "categoryId": approved["category_id"],
                    "contains_synthetic": approved["contains_synthetic"]}
        channel = uploader.verify_channel(force=True)
        stored = uploader.get_video_release_snapshot(row["youtube_id"])
        if (not channel.get("verified") or not channel.get("id") or not stored.get("found")
                or stored.get("channel_id") != channel["id"] or stored.get("privacy_status") != "private"
                or stored.get("publish_at") or stored.get("upload_status") not in {"uploaded", "processed"}
                or uploader.release_metadata_problems(stored, expected)):
            raise RuntimeError("The existing upload could not be verified as private with the reviewed metadata on the configured channel.")
        return {"job_id": job_id, "youtube_id": row["youtube_id"], "status": "already_uploaded",
                "privacy": "private", "privacy_verified": True, "channel_id": channel["id"],
                "video_sha256": digest, "url": _url(fmt, row["youtube_id"])}

    if automated and fmt != "shorts":
        raise ValueError("Automated release is enabled only for standard Shorts; other modes use dedicated gates.")
    # Automation never substitutes for the human review of this exact file.
    gate = assert_uploadable(row, build_dir, require_human_review=True)
    ledger = dedupe.Ledger()
    duplicate = _existing_upload(row, ledger, fmt)
    if duplicate:
        raise DuplicateUpload(
            f"'{row.get('title')}' duplicates '{duplicate.get('title')}' already uploaded as "
            f"{duplicate.get('youtube_id')}; refusing a second upload.")

    review = gate.get("human_review") or {}
    reviewed_sha = review.get("video_sha256")
    metadata = review.get("publish")
    if not reviewed_sha or not isinstance(metadata, dict):
        raise ValueError("The reviewed video hash and approved upload metadata are required.")
    if strict_private and not dry_run and reviewed_sha != expected_review_sha:
        raise ValueError("The reviewed file changed. Run the private release check again.")
    # Upload the values displayed in the reviewed package, not mutable job or
    # release_metadata.json values that may have changed after review.
    from core.uploader import description_with_marker
    metadata = dict(metadata)
    metadata["description"] = description_with_marker(
        metadata["description"], f"AI-STUDIO-REVIEWED-SHA256:{reviewed_sha}")
    marker = upload_marker(row)
    expected_remote = {"title": metadata["title"],
                       "description": description_with_marker(metadata["description"], marker),
                       "tags": metadata["tags"], "categoryId": metadata["category_id"],
                       "contains_synthetic": metadata["contains_synthetic"]}
    (build_dir / "upload_metadata.json").write_text(json.dumps(
        {**metadata, "marker": marker, "privacy": "private", "prepared_at": _now()},
        ensure_ascii=False, indent=2), encoding="utf-8")
    if dry_run:
        return {"job_id": job_id, "status": "dry_run", "gate": gate, "metadata": metadata, "marker": marker}

    from core import uploader
    verified_channel = uploader.verify_channel(force=True)
    if not verified_channel.get("verified") or not verified_channel.get("id"):
        raise RuntimeError("Configure and verify the target YouTube channel before upload.")
    video_path = Path(row["video_path"])
    from core.upload_guard import UploadIntent
    intent = UploadIntent(build_dir, marker, reviewed_sha)
    existing_id = intent.begin(uploader.find_private_video_by_marker)
    video_id = None
    print(f"Uploading (private): {metadata['title']}")
    try:
        # A confirmed marker can reuse an earlier upload. Absence from search
        # does not prove absence; the local intent refuses an unresolved retry.
        video_id = uploader.upload(
            video_path, metadata["title"], metadata["description"], metadata["tags"],
            category_id=metadata["category_id"], contains_synthetic=metadata["contains_synthetic"],
            privacy_status="private", disable_scheduling=True, marker=marker,
            expected_sha256=reviewed_sha, expected_existing_id=existing_id)
        intent.unverified(video_id)
    except Exception as exc:
        uncertain_id = getattr(exc, "video_id", None) or video_id
        intent.unverified(uncertain_id)
        failure = {"job_id": job_id, "youtube_id": uncertain_id,
                   "status": "verification_failed" if uncertain_id else "upload_failed",
                   "privacy_verified": False, "error": f"{type(exc).__name__}: {exc}"[:800]}
        (build_dir / "upload_result.json").write_text(
            json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
        record_stage(job_id, "upload", "unverified" if uncertain_id else "failed",
                     error=f"{type(exc).__name__}: {exc}"[:800])
        if notify:
            send(f"❌ Upload failed for '{metadata['title']}': {str(exc)[:300]}")
        raise

    # Every path, including manually reviewed uploads, must read back privacy,
    # schedule state, acceptance and channel before recording success.
    privacy, publish_at, privacy_verified, processing = None, None, False, None
    channel = verified_channel
    failure_written = False
    try:
        if wait:
            processing = uploader.wait_processed(video_id)
        stored = uploader.get_video_release_snapshot(video_id)
        problems = []
        if processing is not None and processing != "ok":
            problems.append(f"YouTube processing status was {processing!r}, not 'ok'.")
        if not stored.get("found"):
            problems.append("YouTube did not return the uploaded video.")
        else:
            if stored.get("privacy_status") != "private":
                # Correct an accidental exposure, then independently read it back.
                uploader.set_video_privacy(video_id, "private")
                stored = uploader.get_video_release_snapshot(video_id)
            if stored.get("privacy_status") != "private":
                problems.append(f"YouTube privacy read-back was {stored.get('privacy_status')!r}, not 'private'.")
            if stored.get("upload_status") not in {"uploaded", "processed"}:
                problems.append("YouTube did not confirm that the video was accepted.")
            if stored.get("publish_at"):
                problems.append("YouTube returned a scheduled publish time; a private upload never schedules.")
            if stored.get("channel_id") != channel["id"]:
                problems.append("The uploaded video is not on the verified channel.")
            problems.extend(uploader.release_metadata_problems(stored, expected_remote))
        if problems:
            record_stage(job_id, "upload", "unverified", error="; ".join(problems)[:800])
            failure = {"job_id": job_id, "youtube_id": video_id, "status": "verification_failed",
                       "privacy": stored.get("privacy_status"), "privacy_verified": False,
                       "publish_at": stored.get("publish_at"), "processing": processing,
                       "verification_problems": problems}
            (build_dir / "upload_result.json").write_text(
                json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
            failure_written = True
            raise RuntimeError("Private upload was not verified: " + "; ".join(problems))
        privacy, publish_at, privacy_verified = stored["privacy_status"], stored.get("publish_at"), True
    except Exception as exc:
        if not failure_written:
            record_stage(job_id, "upload", "unverified", error=f"{type(exc).__name__}: {exc}"[:800])
            failure = {"job_id": job_id, "youtube_id": video_id, "status": "verification_failed",
                       "privacy_verified": False, "processing": processing,
                       "error": f"{type(exc).__name__}: {exc}"[:800]}
            (build_dir / "upload_result.json").write_text(
                json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
        raise

    # Bookkeeping happens only after remote private verification has passed.
    from core.review_contract import write_json
    with intent.bookkeeping(video_id):
        update_video(job_id, youtube_id=video_id, status="uploaded", privacy_status=privacy,
                     uploaded_at=_now(), error=None)
        ledger.record(fmt, str(row.get("title") or metadata["title"]), key=str(row.get("topic_key") or ""), job_id=job_id,
                      youtube_id=video_id, privacy_status=privacy, status="uploaded",
                      source_refs=[r for r in str(row.get("source_ref") or "").split(",") if r])
        record_stage(job_id, "upload", "done", detail={"youtube_id": video_id, "privacy": privacy})

        warnings = []
        if not privacy_verified:
            warnings.append("privacy: the stored privacy status could not be read back from YouTube; "
                            "confirm in YouTube Studio that the video is private")
        thumbnail = row.get("thumb_path")
        if not strict_private and thumbnail and Path(thumbnail).is_file():
            # A database thumbnail is not necessarily the one in the review package.
            # Do not silently change the reviewed upload's metadata after approval.
            warnings.append("thumbnail: the local thumbnail was not applied because it was not bound to this review")
        category = str(row.get("category") or "").lower()
        playlist = PLAYLISTS.get(category, "{channel}").format(channel=cfg.CHANNEL_NAME)
        if not strict_private and not _flag("SKIP_PLAYLIST"):
            try:
                uploader.add_to_playlist(video_id, playlist)
            except Exception as exc:
                warnings.append(f"playlist: {str(exc)[:160]}")
        if not strict_private and _flag("POST_PINNED_COMMENT"):
            warnings.append("comment: not posted because the review package did not approve a pinned comment")
        url = _url(fmt, video_id)
        result = {"job_id": job_id, "youtube_id": video_id, "url": url, "privacy": privacy,
                  "privacy_verified": privacy_verified,
                  "publish_at": publish_at, "status": "uploaded", "warnings": warnings,
                  "processing": processing, "title": metadata["title"], "video_sha256": reviewed_sha}
        if channel and channel.get("id"):
            result["channel_id"] = channel["id"]
        write_json(build_dir / "upload_result.json", result)
    for warning in warnings:
        print(f"WARNING: uploaded, but {warning}")
    if notify:
        send(f"✅ Uploaded ({privacy}): {metadata['title']}\n{url}")
    print(f"Uploaded ({privacy}): {url}")
    return result


def _url(fmt: str, video_id: str) -> str:
    return (f"https://youtube.com/shorts/{video_id}" if fmt in {"shorts", "news_short"}
            else f"https://youtube.com/watch?v={video_id}")


def latest_unuploaded(video_format: str | None = None) -> dict | None:
    from core.db import list_videos, normalize_format
    wanted = normalize_format(video_format) if video_format else None
    for row in list_videos(limit=100):
        if row.get("youtube_id") or row.get("status") != "done" or not row.get("video_path"):
            continue
        if wanted and normalize_format(row.get("format")) != wanted:
            continue
        if Path(row["video_path"]).exists():
            return row
    return None


def publish_latest(video_format: str | None = None, **kwargs) -> dict:
    row = latest_unuploaded(video_format)
    if not row:
        raise RuntimeError(f"No completed, unuploaded {video_format or ''} video was found in the database.")
    return publish_job(row["id"], **kwargs)
