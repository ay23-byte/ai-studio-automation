"""Bounded recovery for a production build that failed part-way.

A build that dies in the render or a provider call has usually already paid for
its expensive stages (script, narration, visuals); the job checkpoint records
them.  On a GitHub runner the checkout disappears when the job ends, so the only
chance to reuse that work is inside the same job.  This module decides whether a
failed job is worth one more attempt and, if so, resumes it from its checkpoint.

Rules
-----
* Only jobs created by the current run are considered (ids not present before).
* Failures that would repeat are never retried: configuration, credentials,
  missing tools, content/quality gates and release blocks.
* A recovered job gets the same bookkeeping the normal path performs (duplicate
  ledger, topic queue, news "seen" cache), so a recovery cannot cause a rebuild.
* The number of attempts is bounded (``BUILD_RECOVERY_ATTEMPTS``, default 1).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

RESUMABLE_FORMATS = {"shorts", "news_short", "longform"}
LONGFORM_RETRYABLE_TYPES = {
    "VoiceTransportError", "FFmpegTimeout", "FFmpegError", "ConnectionError", "TimeoutError",
    "ConnectTimeout", "ReadTimeout",
}

# Exception class names stored as the prefix of ``videos.error``.
NON_RETRYABLE_TYPES = {
    "GeminiConfigError": "configuration",
    "GeminiCredentialError": "credentials",
    "FFmpegUnavailable": "missing tool",
    "VoiceProviderUnavailable": "no narration provider installed",
    "ReleaseBlocked": "release gate",
    "DuplicateUpload": "duplicate",
    "ChannelMismatchError": "wrong YouTube channel",
    "PublicPublishNotAuthorized": "public publish not authorised",
    "NoPublishableStory": "no publishable story",
    "ValueError": "invalid script or configuration",
    "ClaimIntegrityError": "invalid documentary claims",
    "DocumentarySourceAuditError": "unverified documentary sources",
    "LongformLanguageError": "invalid documentary narration language",
    "KeyError": "invalid script or configuration",
    "TypeError": "programming error",
    "AttributeError": "programming error",
    "ImportError": "missing dependency",
    "ModuleNotFoundError": "missing dependency",
    "KeyboardInterrupt": "cancelled",
    "SystemExit": "stopped deliberately",
}
# Narration QA rejections are quality decisions, not invalid scripts. Checked before the
# exception-name table, because the stored type is ValueError, which maps to "invalid script".
NARRATION_QA_TEXT = re.compile(r"narration phrase qa failed|narration repair exhausted", re.I)
NON_RETRYABLE_TEXT = (
    (re.compile(r"video quality inspection failed", re.I), "quality gate"),
    (re.compile(r"failed content qa", re.I), "content gate"),
    (re.compile(r"not served for this api key|configuration problem|no usable script from any configured model",
                re.I), "configuration"),
    (re.compile(r"api[_ ]?key|credential|unauthori[sz]ed|permission denied|invalid_grant", re.I), "credentials"),
    (re.compile(r"ffmpeg (is )?(not|un)(available| installed| found)", re.I), "missing tool"),
)


def max_attempts() -> int:
    try:
        return max(0, min(3, int(os.getenv("BUILD_RECOVERY_ATTEMPTS", "1") or 1)))
    except ValueError:
        return 1


def classify_error(error) -> tuple[bool, str]:
    """``(retryable, reason)`` for an error string of the form ``Type: message``."""
    text = str(error or "").strip()
    if not text:
        return True, "no error recorded (interrupted)"
    if NARRATION_QA_TEXT.search(text):
        return False, "narration quality gate"
    kind = text.split(":", 1)[0].strip()
    if kind in NON_RETRYABLE_TYPES:
        return False, NON_RETRYABLE_TYPES[kind]
    for pattern, reason in NON_RETRYABLE_TEXT:
        if pattern.search(text):
            return False, reason
    return True, "possibly transient"


def job_ids() -> set[int]:
    from core import db
    return {int(row["id"]) for row in db.list_videos(limit=1000)}


def find_failed_job(before: set[int]) -> dict | None:
    """Newest job created by this run that did not finish."""
    from core import db
    rows = [dict(row) for row in db.list_videos(limit=1000) if int(row["id"]) not in before]
    rows = [row for row in rows if str(row.get("status")) in {"failed", "building"}]
    return max(rows, key=lambda row: int(row["id"])) if rows else None


def created_jobs(before: set[int]) -> list[dict]:
    from core import db
    return [dict(row) for row in db.list_videos(limit=1000) if int(row["id"]) not in before]


def _news_resume_ready(row: dict, build: Path) -> bool:
    """Bind the DB script to this job's source evidence before reusing audio."""
    import json
    from core.jobs import CHECKPOINT_NAME, Checkpoint, stable_hash

    files = ["news_selection.json", "verification.json"]
    if build.is_symlink() or any((build / name).is_symlink() or not (build / name).is_file()
                                 for name in [CHECKPOINT_NAME, *files]):
        return False
    try:
        job_id = int(row["id"])
        checkpoint = Checkpoint(job_id, build, content_type="news_short", mirror_to_db=False)
        identity = stable_hash(job_id, "news_short", row["topic_key"], row["source_ref"])
        if checkpoint.data.get("job_id") != job_id or not checkpoint.is_done("research", identity, files):
            return False
        story = json.loads((build / files[0]).read_text(encoding="utf-8"))
        script = json.loads(row["script_json"])
        return (checkpoint.is_done("script", stable_hash(identity, row["language"], story))
                and checkpoint.get("script").get("result") == script)
    except (OSError, KeyError, ValueError, TypeError):
        return False


def revalidate_news_render(row: dict, build: Path, script: dict, language: str) -> None:
    """A matching checkpoint proves identity, not continuing source eligibility."""
    import json
    from core import news_auto
    from core.news_source_verification import verify_fact_sources

    if not _news_resume_ready(row, build) or row.get("language") != language:
        raise ValueError("News evidence or language changed. Please re-verify the story.")
    if json.loads(row["script_json"]) != script:
        raise ValueError("News script no longer matches its checkpoint. Please re-verify the story.")
    story = json.loads((build / "news_selection.json").read_text(encoding="utf-8"))
    receipt = json.loads((build / "verification.json").read_text(encoding="utf-8"))
    sources = story.get("sources")
    if (not isinstance(sources, list) or not sources or receipt.get("status") != "PASS"
            or receipt.get("sources") != sources or receipt.get("gate") != story.get("gate")
            or story.get("eligible") is not True or story.get("gate", {}).get("ok") is not True):
        raise ValueError("Incomplete news verification. Please re-verify the story.")
    ids = [source.get("source_id") for source in sources]
    if not all(isinstance(key, str) and key for key in ids) or len(set(ids)) != len(ids):
        raise ValueError("Missing or duplicated news source IDs. Please re-verify the story.")
    result = verify_fact_sources({"fact": story["headline"], "source_ids": ids},
                                 sources, breaking=True, now=news_auto._now())
    if not result["ok"] or result["rejected"]:
        raise ValueError("News sources expired or lost eligibility. Please re-verify the story.")


def rebuild_guard(row: dict) -> tuple[bool, str]:
    """Do not overwrite completed/linked media or unresolved upload evidence."""
    from core import config as cfg
    from core.db import normalize_format
    from core.upload_guard import RELEASE_EVIDENCE_NAMES

    if not isinstance(row, dict):
        return False, "job not found"
    if str(row.get("youtube_id") or "").strip():
        return False, "job is already linked to YouTube"
    if str(row.get("status") or "").strip().lower() not in {"script_ready", "building", "failed"}:
        return False, "job is not an unfinished build"
    try:
        job_id = int(row.get("id"))
        if job_id < 1:
            raise ValueError("invalid job ID")
    except (TypeError, ValueError):
        return False, "job has no valid ID"
    build = Path(cfg.BUILD_DIR) / f"job_{job_id}"
    for directory in (build, build / "shared_review_package"):
        for name in RELEASE_EVIDENCE_NAMES:
            evidence = directory / name
            if evidence.exists() or evidence.is_symlink():
                return False, f"job has release recovery evidence ({name}) that requires reconciliation"
    fmt = normalize_format(row.get("format"))
    if row.get("pipeline") == "daily_news_auto":
        if fmt != "news_short" or not _news_resume_ready(row, build):
            return False, "news source or script checkpoint missing or changed. Re-verify the story."
    prefix = "longform" if fmt == "longform" else "shorts"
    candidates = [Path(cfg.OUTPUT_DIR) / f"{prefix}_{job_id}.mp4"]
    if row.get("video_path"):
        candidates.append(Path(row["video_path"]))
    if any(path.exists() or path.is_symlink() for path in candidates):
        return False, "a render already exists; preserve it and start a new job"
    return True, "unfinished build"


def can_resume(row: dict) -> tuple[bool, str]:
    from core.db import normalize_format
    allowed, reason = rebuild_guard(row)
    if not allowed:
        return False, reason
    fmt = normalize_format(row.get("format"))
    if fmt not in RESUMABLE_FORMATS:
        return False, f"format '{fmt}' is not resumed automatically"
    if not str(row.get("script_json") or "").strip():
        return False, "the job has no stored script"
    error = str(row.get("error") or "").strip()
    retryable, reason = classify_error(error)
    if fmt == "longform" and retryable and error:
        if error.split(":", 1)[0].strip() not in LONGFORM_RETRYABLE_TYPES:
            return False, "documentary failure is not a recognized transient error"
    return retryable, reason


def resume(row: dict) -> str:
    """Rebuild a still-eligible job while excluding local release operations."""
    import json
    from core import config as cfg, db
    from core.pipeline import build_longform, build_shorts
    from core.upload_guard import job_lock, review_package_lock

    job_id = int(row["id"])
    package = cfg.BUILD_DIR / f"job_{job_id}" / "shared_review_package"
    # Match the order used by publish_job: standalone shared-package release
    # acquires only the second lock, so holding both prevents it racing a resume.
    with job_lock(cfg.BUILD_DIR, job_id), review_package_lock(package):
        current = db.get_video(job_id)
        allowed, reason = can_resume(current)
        if not allowed:
            raise RuntimeError(f"Job #{job_id} cannot be resumed: {reason}.")
        script = json.loads(current.get("script_json") or "{}")
        language = current.get("language") or "english"
        db.update_video(job_id, attempts=int(current.get("attempts") or 0) + 1)
        gender = script.get("voice_gender") or "male"
        if db.normalize_format(current.get("format")) == "longform":
            out = build_longform(script, job_id, language=language, voice_gender=gender,
                                 subtitle_language=script.get("subtitle_language"))
        else:
            out = build_shorts(script, job_id, language=language, voice_gender=gender)
        finalise(db.get_video(job_id) or current)
        return str(out)


def finalise(row: dict) -> None:
    """Record a recovered job exactly as the normal build path would."""
    from core import dedupe
    from core.db import normalize_format
    fmt = normalize_format(row.get("format"))
    refs = [ref for ref in str(row.get("source_ref") or "").split(",") if ref.strip()]
    topic = ""
    if row.get("pipeline") == "daily_news_auto":
        import json
        from core import config as cfg
        from core.news_auto import _record_region, _region_history_path
        build = cfg.BUILD_DIR / f"job_{int(row['id'])}"
        if not _news_resume_ready(row, build):
            raise RuntimeError("News evidence changed during recovery. Reconcile the job before retrying.")
        story = json.loads((build / "news_selection.json").read_text(encoding="utf-8"))
        refs = story["source_refs"]
        topic = story["headline"]
        _record_region(_region_history_path(cfg.STATE_DIR / "daily_news"), story["region"], topic)
    dedupe.Ledger().record(fmt, row.get("title") or "", topic=topic, key=str(row.get("topic_key") or ""),
                           source_refs=refs, job_id=row.get("id"), status="built")
    if fmt == "news_short" and refs:
        from core import config as cfg
        from core.daily_news_pipeline import mark_seen
        mark_seen(refs, cfg.STATE_DIR / "daily_news")
    if fmt == "shorts":
        try:
            from core import topics as topic_queue
            for item in topic_queue.load_topics():
                name = item.get("title") or item.get("topic") or ""
                if name and not item.get("done") and (
                        dedupe.topic_key(name) == row.get("topic_key")
                        or dedupe.is_same_subject(name, row.get("title") or "")):
                    topic_queue.update_topic(name, done=True)
                    break
        except Exception as exc:
            print(f"WARNING: could not update the topic queue: {exc}")

def write_failure_report(job_id, exc, *, build_dir=None, pipeline=None, stage=None, attempt=None) -> dict | None:
    """Persist a sanitized failure report next to build artifacts (Phase 1 section 4.6)."""
    try:
        import json
        from pathlib import Path
        from core import config as cfg
        from core.jobs import load_checkpoint_summary
        build = Path(build_dir) if build_dir else cfg.BUILD_DIR / f"job_{job_id}"
        build.mkdir(parents=True, exist_ok=True)
        stages = load_checkpoint_summary(build) or []
        done = [s for s in stages if str(s.get("status") or "").lower() in {"done", "completed", "passed", "ok", "skipped"}]
        failed = [s for s in stages if str(s.get("status") or "").lower() in {"failed", "error"}]
        running = [s for s in stages if str(s.get("status") or "").lower() in {"running", "in_progress"}]
        failed_stage = stage
        if not failed_stage:
            if failed:
                failed_stage = failed[-1].get("stage")
            elif running:
                failed_stage = running[-1].get("stage")
        last_checkpoint = done[-1].get("stage") if done else None
        retry_count = 0
        for s in stages:
            try:
                a = int(s.get("attempt") or 0)
            except (TypeError, ValueError):
                a = 0
            if a > 1:
                retry_count = max(retry_count, a - 1)
        if attempt is not None:
            try:
                retry_count = max(retry_count, int(attempt))
            except (TypeError, ValueError):
                pass
        raw = f"{type(exc).__name__}: {exc}" if exc is not None else "unknown failure"
        raw = str(raw)[:2000]
        try:
            from core.llm import redact
            raw = redact(raw)
        except Exception:
            # Minimal fallback if full redactor is unavailable.
            raw = re.sub(r'(AIza[0-9A-Za-z_\-]{20,})', '[REDACTED]', raw)
            raw = re.sub(r'(sk-[0-9A-Za-z]{20,})', '[REDACTED]', raw)
            raw = re.sub(r'(ghp_[0-9A-Za-z]{20,})', '[REDACTED]', raw)
            raw = re.sub(r'(ya29\.[0-9A-Za-z_\-]+)', '[REDACTED]', raw)
            raw = re.sub(r'((?:Bearer|token|key|secret|password)=?\s*)[^\s,;]{8,}', r'\\1[REDACTED]', raw, flags=re.I)
        raw = str(raw)[:1000]
        retryable, _reason = classify_error(raw)
        try:
            from core.failure_category import classify_failure
            cat = classify_failure(raw)
        except Exception:
            cat = {"category": "unknown", "label": "Unclassified", "action": "Inspect logs."}
        report = {
            "status": "FAILED",
            "job_id": job_id,
            "pipeline": pipeline,
            "failed_stage": failed_stage,
            "error_category": cat.get("category", "unknown"),
            "probable_cause": raw,
            "retry_count": retry_count,
            "recoverable": bool(retryable),
            "last_valid_checkpoint": last_checkpoint,
            "suggested_action": cat.get("action"),
            "error_type": type(exc).__name__ if exc is not None else None,
        }
        target = build / "failure_report.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
        return report
    except Exception as report_exc:
        print(f"WARNING: could not write failure report for job {job_id}: {report_exc}")
        return None



def archive_recovered_failure(build_dir, job_id):
    """Retain the failed attempt, without reporting it as the current build."""
    import json
    from pathlib import Path

    source = Path(build_dir) / "failure_report.json"
    if not source.is_file():
        return
    try:
        record = json.loads(source.read_text(encoding="utf8"))
        if isinstance(record, dict) and record.get("job_id") == job_id and record.get("status") == "FAILED":
            archive = source.parent / "previous_failures"
            archive.mkdir(exist_ok=True)
            source.rename(archive / f"{source.stat().st_mtime_ns}.json")
    except (OSError, ValueError) as exc:
        print(f"Could not archive the previous failure report for job {job_id}: {exc}")
