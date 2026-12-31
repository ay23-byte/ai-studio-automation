"""Release a review package to YouTube as PRIVATE.

The single release path for documentaries, standard Shorts and daily-news
Shorts.  It uploads only when every independent check passes for the exact
MP4 that was reviewed, then reads the stored privacy back from YouTube.

    python scripts/release_review_package.py \
        --package-dir <dir> --decisions <review_decisions.json> \
        --video-sha256 <sha256> --mode shortform --source-run-id <run id> \
        --confirm-private-upload

``release_report.json`` is written for every outcome, including a refusal.
Exit codes: 0 uploaded and verified private; 2 blocked before any upload;
3 uploaded but verification failed (inspect the video manually); 1 error.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import review_contract as contract

MARKER_PREFIX = "AI-STUDIO-REVIEWED-SHA256:"
SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class ReleaseBlocked(ValueError):
    """Refused before any upload was attempted."""


class ReleaseUnverified(RuntimeError):
    """Something was uploaded but could not be verified as private on the right channel."""


def _load_decisions(decisions) -> dict:
    if isinstance(decisions, dict):
        if not decisions:
            raise ReleaseBlocked("No review decisions were supplied.")
        return decisions
    try:
        text = Path(decisions).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ReleaseBlocked(f"Cannot read the review decisions: {exc}") from exc
    try:
        return contract.load_decisions_text(text)
    except contract.ContractError as exc:
        raise ReleaseBlocked(str(exc)) from exc


def _write_report(report_dir: Path, report: dict) -> None:
    contract.write_json(report_dir / contract.RELEASE_REPORT_NAME, report)
    (report_dir / "release_report.md").write_text(_markdown(report), encoding="utf-8")


def _markdown(report: dict) -> str:
    text = contract.summarize(report)
    upload = report.get("upload") or {}
    text += f"\n**Outcome: {report.get('outcome')}**\n\n"
    if report.get("refusal"):
        text += "Refused: " + str(report["refusal"]).replace("\n", " ")[:1500] + "\n\n"
    if upload.get("video_id"):
        text += (f"- Video: {upload.get('url')}\n- Privacy read back from YouTube: "
                 f"`{upload.get('privacy_status_read_back')}`\n- Channel: {upload.get('channel_title')} "
                 f"(`{upload.get('channel_id')}`)\n- Duplicate upload avoided: {upload.get('reused_existing_upload')}\n")
    return text


def release_package(package_dir, decisions, expected_sha256, confirm_private_upload: bool = False, *,
                    expected_mode: str | None = None, source_run_id: str | None = None,
                    expected_job_id: str | None = None, requested_privacy: str | None = "private",
                    publish_at: str | None = "", report_dir=None, uploader=None,
                    processing_wait_seconds: int = 600, automated: bool = False,
                    expected_commit: str | None = None, rendered_review=None) -> dict:
    """Serialize package builds and releases, regardless of report path."""
    from core.upload_guard import ReviewPackageBusy, review_package_lock
    root = Path(package_dir).resolve()
    kwargs = {"expected_mode": expected_mode, "source_run_id": source_run_id,
              "expected_job_id": expected_job_id, "requested_privacy": requested_privacy,
              "publish_at": publish_at, "report_dir": report_dir, "uploader": uploader,
              "processing_wait_seconds": processing_wait_seconds, "automated": automated,
              "expected_commit": expected_commit, "rendered_review": rendered_review}
    try:
        with review_package_lock(root):
            return _release_package_locked(root, decisions, expected_sha256, confirm_private_upload, **kwargs)
    except ReviewPackageBusy as exc:
        raise ReleaseBlocked(str(exc)) from exc


def _release_package_locked(package_dir, decisions, expected_sha256, confirm_private_upload: bool = False, *,
                            expected_mode: str | None = None, source_run_id: str | None = None,
                            expected_job_id: str | None = None, requested_privacy: str | None = "private",
                            publish_at: str | None = "", report_dir=None, uploader=None,
                            processing_wait_seconds: int = 600, automated: bool = False,
                            expected_commit: str | None = None, rendered_review=None) -> dict:
    """Validate everything, upload PRIVATE, read the result back. Returns the release report."""
    root = Path(package_dir).resolve()
    package_exists = root.is_dir()
    report_dir = Path(report_dir).resolve() if report_dir else root
    report_dir.mkdir(parents=True, exist_ok=True)
    report = {"schema_version": contract.RELEASE_REPORT_SCHEMA_VERSION, "evaluated_at": contract.now_iso(),
              "allowed": False, "checks": [], "blocking": [], "outcome": "blocked", "upload": None,
              "request": {"mode": expected_mode, "source_run_id": source_run_id, "job_id": expected_job_id,
                          "video_sha256": str(expected_sha256 or "").lower(),
                          "privacy": requested_privacy, "publish_at": publish_at or None,
                          "release_run_id": os.environ.get("GITHUB_RUN_ID"),
                          "requested_by": os.environ.get("GITHUB_ACTOR")}}

    def refuse(message: str):
        report["refusal"] = message
        _write_report(report_dir, report)
        raise ReleaseBlocked(message)

    # --- the request itself ------------------------------------------------------
    if confirm_private_upload is not True:
        refuse("confirm_private_upload must be explicitly true; nothing was uploaded.")
    if str(requested_privacy or "private").strip().lower() != "private":
        refuse(f"This workflow uploads PRIVATE only; a {requested_privacy!r} release was requested. "
               "Publishing is a separate, deliberate action in YouTube Studio.")
    if str(publish_at or "").strip():
        refuse("A scheduled release was requested (publish time set). This workflow never schedules.")
    if not SHA_RE.match(str(expected_sha256 or "")):
        refuse("video_sha256 must be the 64-character SHA-256 of the reviewed MP4.")
    if source_run_id is not None and not str(source_run_id).isdigit():
        refuse("source_run_id must be the numeric id of the build run.")
    if not package_exists:
        refuse(f"The review package directory does not exist: {root.name}")

    # --- every independent check --------------------------------------------------
    loaded = None
    if not automated:
        try:
            loaded = _load_decisions(decisions)
        except ReleaseBlocked as exc:
            refuse(str(exc))
    evaluation = contract.evaluate_release(
        root, loaded, expected_sha256=str(expected_sha256).lower(), expected_mode=expected_mode,
        expected_job_id=expected_job_id, expected_run_id=str(source_run_id) if source_run_id else None,
        automated=automated, expected_commit=expected_commit, rendered_review=rendered_review)
    report.update({key: evaluation[key] for key in evaluation if key not in {"schema_version"}})
    report["upload"] = None
    if not evaluation["allowed"]:
        report["outcome"] = "blocked"
        refuse("Release blocked; nothing was uploaded:\n- " + "\n- ".join(evaluation["blocking"][:60]))

    manifest = contract.read_manifest(root)
    try:
        publish = contract.approved_publish_metadata(manifest)
    except contract.ContractError as exc:
        refuse(str(exc))
    title = publish["title"]
    video = contract.inside(root, manifest["video"]["file"])
    digest = evaluation["video_sha256"]
    marker = MARKER_PREFIX + digest

    # --- upload (private, never scheduled) and read back ---------------------------
    if uploader is None:
        from core import uploader as uploader  # imported late: needs the Google client libraries
    upload = {"marker": marker, "video_id": None, "reused_existing_upload": None}
    report["upload"] = upload
    try:
        channel = uploader.verify_channel(force=True)
    except Exception as exc:
        report["outcome"] = "blocked"
        refuse(f"YouTube channel identity could not be verified; nothing was uploaded: {exc}")
    if not channel.get("verified") or not channel.get("id"):
        refuse("YouTube channel verification is switched off or unconfigured (YT_CHANNEL_ID / "
               "YT_CHANNEL_HANDLE / YT_CHANNEL_VERIFY). A release needs a verified channel; nothing was uploaded.")
    upload.update({"channel_id": channel.get("id"), "channel_title": channel.get("title"),
                   "channel_handle": channel.get("handle")})
    from core.upload_guard import UploadIntent, UploadReconciliationRequired
    # The intent belongs to the package, not the caller-selected report path:
    # changing --report-dir must not erase an earlier uncertain outcome.
    intent = UploadIntent(root, marker, digest)

    def preserve_intent():
        if report_dir != root and intent.path.is_file():
            # Preserve even an unreadable record as diagnostic evidence.
            import shutil
            shutil.copyfile(intent.path, report_dir / intent.path.name)

    try:
        reconciled = intent.begin(uploader.find_private_video_by_marker)
        preserve_intent()
        existing = reconciled or uploader.find_private_video_by_marker(marker)
    except Exception as exc:
        preserve_intent()
        refuse(f"Could not reconcile an earlier upload; refusing to risk a duplicate: {exc}")
    from core.uploader import description_with_marker, release_metadata_problems
    description = description_with_marker(publish["description"], marker)
    expected_remote = {"title": title, "description": description, "tags": publish["tags"],
                       "categoryId": publish["category_id"], "contains_synthetic": publish["contains_synthetic"]}
    video_id = None
    try:
        upload["reused_existing_upload"] = bool(existing)
        # The uploader rechecks an existing marker's channel and metadata; a
        # hash marker by itself is not proof the remote metadata is unchanged.
        video_id = uploader.upload(
            video, title, description, publish["tags"], category_id=publish["category_id"],
            contains_synthetic=publish["contains_synthetic"], privacy_status="private",
            disable_scheduling=True, marker=marker, expected_sha256=digest, expected_existing_id=existing)
        intent.unverified(video_id)
        preserve_intent()
    except Exception as exc:
        uncertain_id = getattr(exc, "video_id", None) or video_id
        intent.unverified(uncertain_id)
        preserve_intent()
        report["outcome"] = "uploaded_unverified" if uncertain_id else "upload_failed"
        report["refusal"] = f"The upload was not verified: {type(exc).__name__}: {exc}"
        if uncertain_id:
            upload.update({"video_id": uncertain_id, "url": f"https://www.youtube.com/watch?v={uncertain_id}",
                           "sha256": digest, "verification_problems": [str(exc)]})
        _write_report(report_dir, report)
        if uncertain_id:
            raise ReleaseUnverified("An upload exists but read-back failed; check YouTube before retrying: "
                                    + str(exc)) from exc
        raise
    upload.update({"video_id": video_id, "url": f"https://www.youtube.com/watch?v={video_id}",
                   "title": title[:100], "file": manifest["video"]["file"], "sha256": digest,
                   "size_bytes": video.stat().st_size})
    report["outcome"] = "uploaded_unverified"
    try:
        _write_report(report_dir, report)
    except OSError as exc:
        raise ReleaseUnverified("Upload exists but its report could not be saved. Reconcile before retrying.") from exc

    problems = []
    try:
        upload["processing_status"] = uploader.wait_processed(video_id, max_wait=processing_wait_seconds)
        stored = uploader.get_video_release_snapshot(video_id)
    except Exception as exc:
        stored = {"found": False}
        problems.append(f"Could not read the video back from YouTube: {type(exc).__name__}: {exc}")
    upload.update({"privacy_status_read_back": stored.get("privacy_status"),
                   "publish_at_read_back": stored.get("publish_at"),
                   "upload_status_read_back": stored.get("upload_status"),
                   "channel_id_read_back": stored.get("channel_id")})
    if not stored.get("found"):
        problems.append("YouTube did not return the uploaded video.")
    else:
        if stored.get("privacy_status") != "private":
            problems.append(f"YouTube stored privacy {stored.get('privacy_status')!r}, not 'private'.")
        if stored.get("publish_at"):
            problems.append(f"YouTube shows a scheduled publish time ({stored.get('publish_at')}).")
        if stored.get("upload_status") not in {"uploaded", "processed"}:
            problems.append("YouTube did not confirm that the video was accepted.")
        if stored.get("channel_id") != channel.get("id"):
            problems.append(f"The video is on channel {stored.get('channel_id')}, not the verified "
                            f"channel {channel.get('id')}.")
        problems.extend(release_metadata_problems(stored, expected_remote))
    if upload.get("processing_status") != "ok":
        problems.append(f"YouTube processing status: {upload.get('processing_status')}.")
    upload["verification_problems"] = problems
    report["completed_at"] = contract.now_iso()
    receipt = {
        "video_id": video_id, "url": upload["url"], "privacy_status": stored.get("privacy_status"),
        "privacy_verified": not problems, "channel_id": stored.get("channel_id"),
        "job_id": report.get("job_id"), "mode": report.get("mode"), "sha256": digest,
        "source_run_id": source_run_id, "reused_existing_upload": upload["reused_existing_upload"]}
    if problems:
        try:
            _write_report(report_dir, report)
            contract.write_json(report_dir / "youtube-upload-result.json", receipt)
        except OSError as exc:
            raise ReleaseUnverified("Upload verification and evidence persistence failed. Reconcile manually.") from exc
        raise ReleaseUnverified("The video was uploaded but verification failed; check it in YouTube Studio now: "
                                + " ".join(problems))
    try:
        with intent.bookkeeping(video_id):
            preserve_intent()
            manifest["upload"] = {"status": "uploaded_private", "video_id": video_id, "privacy_status": "private",
                                  "channel_id": stored.get("channel_id"), "uploaded_at": report["completed_at"]}
            contract.write_json(root / contract.MANIFEST_NAME, manifest)
            contract.write_json(report_dir / "youtube-upload-result.json", receipt)
            report["outcome"] = "uploaded_private_verified"
            _write_report(report_dir, report)
        preserve_intent()
    except (UploadReconciliationRequired, OSError) as exc:
        report["outcome"] = "uploaded_state_incomplete"
        report["refusal"] = "Private upload exists. Reconcile local records before retrying."
        try:
            _write_report(report_dir, report)
        except OSError as report_error:
            raise ReleaseUnverified(report["refusal"] + " The failure report also could not be saved.") from report_error
        raise ReleaseUnverified(report["refusal"]) from exc
    return report


def _missing_package_hint(root: Path) -> str:
    """Name the next diagnostic step without echoing untrusted artifact content."""
    names = {"video.mp4", contract.MANIFEST_NAME, "run_report.json", "package_summary.json"}
    found = {p.name for p in root.rglob("*") if p.name in names and not p.is_symlink() and p.is_file()}
    if "video.mp4" in found or contract.MANIFEST_NAME in found:
        return ("Check that video.mp4 and a valid schema-v2 production_manifest.json with a supported "
                "mode are in the same package directory. Rebuild an incomplete package before release.")
    if found:
        return ("Inspect run_report.json or package_summary.json for a skipped or failed build. "
                "Download the review artifact from a successful video build.")
    return ("Check the source run ID and download its extracted review artifact. "
            "A research queue or diagnostics alone cannot be released.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--package-dir")
    where.add_argument("--artifact-root",
                       help="Downloaded run artifacts; must contain exactly one review package")
    review = parser.add_mutually_exclusive_group(required=True)
    review.add_argument("--decisions", help="review_decisions.json exported from the dashboard")
    review.add_argument("--automated-review", action="store_true", help="Require definitive automated QA")
    parser.add_argument("--rendered-review", help="Release-run evidence path outside the downloaded artifact")
    parser.add_argument("--check-only", action="store_true", help="Evaluate automated review without YouTube access")
    parser.add_argument("--build-commit")
    parser.add_argument("--video-sha256")
    parser.add_argument("--mode", choices=sorted(contract.MODES), default=None)
    parser.add_argument("--source-run-id", default=None)
    parser.add_argument("--job-id", default=None)
    parser.add_argument("--report-dir", default=None)
    parser.add_argument("--confirm-private-upload", action="store_true")
    args = parser.parse_args(argv)
    if args.check_only and not args.automated_review:
        parser.error("--check-only requires --automated-review")
    if args.automated_review and (not args.mode or not (args.source_run_id or "").isdigit()
                                  or not re.fullmatch(r"[0-9a-f]{40}", args.build_commit or "")):
        parser.error("automated review requires --mode, --source-run-id and --build-commit")
    if not args.check_only and not args.video_sha256:
        parser.error("--video-sha256 is required for upload")
    package_dir = args.package_dir
    if args.artifact_root:
        packages = contract.find_packages(args.artifact_root)
        if len(packages) != 1:
            reason = f"Expected exactly one review package in the source artifacts, found {len(packages)}."
            reason += " " + (_missing_package_hint(Path(args.artifact_root)) if not packages
                             else "Select only the reviewed artifact for the intended source run.")
            if args.report_dir:
                destination = Path(args.report_dir)
                destination.mkdir(parents=True, exist_ok=True)
                _write_report(destination, {
                    "outcome": "blocked", "allowed": False, "mode": args.mode,
                    "source_run_id": args.source_run_id, "build_commit": args.build_commit,
                    "video_sha256": None, "blocking": [reason],
                    "checks": [{"name": "package", "status": "BLOCKED", "detail": reason}],
                })
            print(f"::error::Release blocked. Nothing was uploaded. {reason}")
            return 2
        package_dir = packages[0]
        print(f"Review package: {package_dir}")
    try:
        rendered_review = None
        if args.rendered_review and args.mode in contract.MODES and args.automated_review:
            evidence = Path(args.rendered_review).resolve()
            if evidence.is_relative_to(Path(args.artifact_root or package_dir).resolve()):
                parser.error("Rendered review must reside outside the build artifact")
            if args.check_only:
                from core.rendered_release_review import review_render
                rendered_review = review_render(package_dir, evidence)
            else:
                rendered_review = contract.read_json(evidence, what="rendered review")
        if args.check_only:
            report = contract.evaluate_release(
                package_dir, automated=True, expected_commit=args.build_commit, expected_mode=args.mode,
                expected_run_id=args.source_run_id, expected_sha256=args.video_sha256, rendered_review=rendered_review)
            report["outcome"] = "automated_review_passed" if report["allowed"] else "blocked"
            destination = Path(args.report_dir or package_dir)
            destination.mkdir(parents=True, exist_ok=True)
            _write_report(destination, report)
            print(contract.summarize(report))
            return 0 if report["allowed"] else 2
        report = release_package(
            package_dir, args.decisions, args.video_sha256, args.confirm_private_upload,
            expected_mode=args.mode, source_run_id=args.source_run_id, expected_job_id=args.job_id,
            requested_privacy=os.environ.get("PRIVACY") or "private",
            publish_at=os.environ.get("PUBLISH_AT_IST") or "", report_dir=args.report_dir,
            automated=args.automated_review, expected_commit=args.build_commit, rendered_review=rendered_review)
    except ReleaseBlocked as exc:
        print(f"::error::Release blocked. Nothing was uploaded. {str(exc).splitlines()[0]}")
        print(str(exc))
        return 2
    except ReleaseUnverified as exc:
        print(f"::error::{exc}")
        return 3
    except Exception as exc:  # upload or API failure: report it, do not hide it
        print(f"::error::Release failed: {type(exc).__name__}: {exc}")
        return 1
    upload = report["upload"]
    print(f"Uploaded PRIVATE and verified: {upload['url']} (privacy read back: "
          f"{upload['privacy_status_read_back']}, channel {upload['channel_title']}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
