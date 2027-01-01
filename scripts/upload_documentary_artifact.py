"""Run automated documentary release checks and upload as Private only."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

# When invoked as ``python scripts/upload_documentary_artifact.py``, Python puts
# the scripts/ directory (not the repository root) on sys.path. Add the root so
# the sibling core/ package is importable in GitHub Actions and local CLI use.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from core.uploader import find_private_video_by_marker, upload, wait_processed


def _load_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object.")
    return value


def _find_release_metadata(root: Path) -> tuple[Path, dict]:
    matches = sorted(root.glob("build/job_*/release_metadata.json"))
    if len(matches) != 1:
        raise ValueError(
            "Expected exactly one build/job_*/release_metadata.json in the render artifact; "
            f"found {len(matches)}. Refusing to guess release metadata."
        )
    path = matches[0]
    data = _load_json(path)
    title = str(data.get("title") or "").strip()
    description = str(data.get("description") or "").strip()
    if not title or not description:
        raise ValueError("Release metadata must contain a non-empty title and description.")
    tags = data.get("tags") or []
    if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
        raise ValueError("Release metadata tags must be a list of strings.")
    return path, {"title": title, "description": description, "tags": tags[:30]}


def _find_video(root: Path, build_dir: Path) -> tuple[Path, dict]:
    """Find and independently probe the single documentary MP4 in the render artifact.

    The make-longform producer packages output/*.mp4 and build/job_*/. It does
    not create build/live_documentary_validation/mp4-probe-report.json, so the
    uploader must not depend on that unrelated validation workflow's report.
    """
    # The producer pairs build/job_<id>/ with output/longform_<id>.mp4.
    # output/ also contains previews and other MP4 products; never glob them.
    build_name = build_dir.name
    if not build_name.startswith("job_") or not build_name[4:].isdigit():
        raise ValueError(f"Cannot derive a documentary job ID from build directory: {build_name}")
    job_id = build_name[4:]
    output_dir = root / "output"
    video_path = output_dir / f"longform_{job_id}.mp4"
    if not video_path.is_file() or video_path.stat().st_size <= 100_000:
        raise ValueError(
            f"Expected final export output/longform_{job_id}.mp4 for {build_name}; "
            "file is missing or too small. Other MP4s are not upload candidates."
        )
    try:
        # Reuse the same FFprobe-based delivery-profile gate used by release
        # certification. This verifies real audio/video streams, duration,
        # frame rate, landscape dimensions and stereo audio before upload.
        from core.release_certification import probe_release_video
        probe = probe_release_video(video_path)
    except Exception as exc:
        raise ValueError(f"Documentary MP4 failed independent FFprobe validation: {exc}") from exc
    return video_path, probe


def _validate_release_evidence(build_dir: Path, *, machine_only: bool = False) -> dict:
    """Require the generated documentary QA dossier before any upload attempt."""
    required = [
        "visual_review_report.json", "visual_consistency_report.json",
        "audio_quality_report.json", "research_verification_report.json",
    ]
    if not machine_only:
        required.append("research_review_decisions.json")
    required.extend(["quality_report.json", "licenses.csv"])
    reports = {}
    missing = [name for name in required if not (build_dir / name).is_file()]
    if missing:
        raise ValueError("Release evidence is incomplete; missing: " + ", ".join(missing))
    for name in required[:-1]:
        reports[name] = _load_json(build_dir / name)
    visual = reports["visual_review_report.json"]
    if not isinstance(visual.get("shots"), list) or not visual["shots"]:
        raise ValueError("Visual review report contains no shot manifest.")
    # The machine-QA variant uses stricter automated checks here; it never
    # substitutes for the separately enforced shared exact-file human review.
    if not machine_only:
        from core.editorial_review import assert_visual_review_ready
        try:
            editorial_gate = assert_visual_review_ready(build_dir)
        except Exception as exc:
            raise ValueError(f"Visual/editorial review is not approved for release: {exc}") from exc
    else:
        if not visual.get("semantic_screening_enabled"):
            raise ValueError("Autonomous documentary release requires Gemini shot-to-narration screening to be enabled.")
        unresolved = []
        for shot in visual["shots"]:
            screening = shot.get("semantic_screening") or {}
            try:
                score = float(screening.get("match_score") or 0)
            except (TypeError, ValueError):
                score = 0.0
            if screening.get("status") != "match" or score < 0.72:
                unresolved.append(str(shot.get("shot_id") or "unknown"))
        if unresolved:
            raise ValueError("AI visual-to-narration screening did not confirm every shot: " + ", ".join(unresolved[:20]))
    unresolved_media = [
        item for item in visual.get("issues", [])
        if item.get("level") == "error"
        and "AI visual-to-narration screening status" not in str(item.get("message") or "")
    ]
    if unresolved_media:
        details = "; ".join(
            f"{item.get('shot', 'unknown')}: {item.get('message', 'unresolved media issue')}"
            for item in unresolved_media[:12]
        )
        raise ValueError("Visual review report contains unresolved media errors: " + details)
    consistency = reports["visual_consistency_report.json"]
    summary = consistency.get("summary") or {}
    consistency_status = str(consistency.get("status") or "MISSING").upper()
    fail_count = int(summary.get("fail_count") or 0)
    review_count = int(summary.get("review_count") or 0)
    unavailable_count = int(summary.get("unavailable_count") or 0)
    # In autonomous PRIVATE mode, non-fatal exposure/contrast/sharpness warnings
    # remain visible in the release dossier but do not deadlock every upload.
    # Semantic alignment, hard visual failures, and unreadable samples still block.
    consistency_blocked = (
        consistency_status == "FAIL" or fail_count > 0 or unavailable_count > 0
        or (review_count > 0 and not machine_only)
    )
    if consistency_blocked:
        failed_shots = [
            f"{row.get('shot_id', 'unknown')}: {'; '.join(row.get('issues') or [])}"
            for row in consistency.get("shots") or []
            if row.get("status") == "fail"
        ]
        detail = (
            f"status={consistency_status}, fail_count={fail_count}, "
            f"review_count={review_count}, "
            f"unavailable_count={unavailable_count}"
        )
        if failed_shots:
            detail += "; failed shots: " + " | ".join(failed_shots[:12])
        raise ValueError("Visual consistency report blocks upload (" + detail + ").")
    audio = reports["audio_quality_report.json"]
    if audio.get("status") != "PASS":
        raise ValueError("Audio quality report is failed or incomplete.")
    quality = reports["quality_report.json"]
    if quality.get("status") != "PASS" or quality.get("upload_blocked"):
        raise ValueError("Final video quality report is failed, incomplete, or explicitly blocks upload.")
    research = reports["research_verification_report.json"]
    sources = research.get("sources") or []
    claims = research.get("claims") or []
    source_ids = {str(item.get("source_id") or "") for item in sources}
    if not claims or not sources or len(claims) != int(research.get("claim_count") or 0) or len(sources) != int(research.get("source_count") or 0):
        raise ValueError("Research dossier must contain complete structured claim and source records.")
    from urllib.parse import urlparse
    for source in sources:
        parsed = urlparse(str(source.get("url") or ""))
        if not source.get("url_valid") or not source.get("metadata_complete") or parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Research source is missing a valid URL, title or publisher: " + str(source.get("source_id")))
    for claim in claims:
        refs = {str(value) for value in (claim.get("valid_source_ids") or [])}
        if claim.get("traceability_status") != "source_linked_pending_human_review" or not refs or not refs.issubset(source_ids) or not str(claim.get("evidence") or "").strip():
            raise ValueError("Research claim lacks traceable source references/evidence: " + str(claim.get("claim_id")))
    import csv
    with (build_dir / "licenses.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    shot_ids = {str(item.get("shot_id") or "") for item in visual["shots"]}
    row_ids = [str(row.get("shot_id") or "") for row in rows]
    if len(rows) != len(visual["shots"]) or set(row_ids) != shot_ids or len(set(row_ids)) != len(row_ids):
        raise ValueError("Asset licence register must cover every shot exactly once.")
    allowed_use_states = {"eligible_pending_human_review"} if machine_only else {"eligible_pending_human_review"}
    blocked = [row.get("shot_id", "unknown") for row in rows if row.get("use_status") not in allowed_use_states or str(row.get("fallback_required") or "").lower() in {"true", "1", "yes"}]
    if blocked:
        raise ValueError("Asset licence/terms checks did not clear these assets: " + ", ".join(blocked[:12]))
    for row in rows:
        if not str(row.get("licence") or "").strip() or not str(row.get("attribution_text") or "").strip():
            raise ValueError("Asset is missing licence label or attribution: " + str(row.get("shot_id")))
    credits = build_dir / "credits.txt"
    if not credits.is_file() or credits.stat().st_size < 20:
        raise ValueError("Documentary credits.txt is missing or empty.")
    return {"shot_count": len(visual["shots"]), "licence_rows": len(rows),
            "research_claim_count": len(claims), "research_source_count": len(sources),
            "release_mode": "machine_only" if machine_only else "human_reviewed",
            "automated_fact_check_scope": "source traceability and evidence completeness only; not independent truth verification",
            "automated_visual_check_scope": "sampled-frame semantic alignment only; not proof of factual truth or historical authenticity",
            "automated_rights_check_scope": "recognized licence metadata, per-shot attribution and credits completeness; not legal advice",
            "technical_review_warning_count": review_count if machine_only else 0}


def _require_reviewed_package(build_dir: Path, video_path: Path, source_run_id: str) -> dict:
    """Require the shared exact-file human review, even for machine-QA mode."""
    from core import review_contract as contract

    package = build_dir / "shared_review_package"
    decisions_path = package / contract.DECISIONS_NAME
    try:
        decisions = contract.load_decisions_text(decisions_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, contract.ContractError) as exc:
        raise ValueError(
            "An exact-video human review is required before private upload. "
            "Use the review package and the approved documentary release workflow.") from exc
    evaluation = contract.evaluate_release(
        package, decisions, expected_sha256=contract.sha256_file(video_path),
        expected_mode="longform", expected_run_id=source_run_id)
    if not evaluation.get("allowed"):
        raise ValueError("Documentary human review is incomplete or stale; nothing was uploaded: "
                         + "; ".join(evaluation.get("blocking", [])[:8]))
    evaluation["publish"] = contract.approved_publish_metadata(contract.read_manifest(package))
    return evaluation


def upload_automated_artifact(artifact_dir: Path, source_run_id: str, *, machine_only: bool = False) -> dict:
    if not source_run_id.isdigit():
        raise ValueError("Source workflow run ID must be numeric.")
    root = artifact_dir.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Artifact directory does not exist: {root}")

    metadata_path, _unreviewed_metadata = _find_release_metadata(root)
    from core.upload_guard import ReviewPackageBusy, review_package_lock
    try:
        with review_package_lock(metadata_path.parent / "shared_review_package"):
            return _upload_artifact_locked(root, source_run_id, metadata_path, machine_only=machine_only)
    except ReviewPackageBusy as exc:
        raise RuntimeError(str(exc)) from exc


def _upload_artifact_locked(root: Path, source_run_id: str, metadata_path: Path, *, machine_only: bool) -> dict:
    video_path, probe = _find_video(root, metadata_path.parent)
    # "machine_only" controls additional diagnostics; it is never an exemption
    # from the human approval of this exact build and MP4.
    review = _require_reviewed_package(metadata_path.parent, video_path, source_run_id)
    # release_metadata.json is a build input, not the human-approved metadata.
    metadata = review["publish"]
    evidence = _validate_release_evidence(metadata_path.parent, machine_only=machine_only)
    from core.documentary_release_qa import certify_release_candidate
    release_qa = certify_release_candidate(video_path, metadata_path.parent)
    if release_qa.get("status") != "CERTIFIED":
        blockers = release_qa.get("blockers") or ["Unknown final QA blocker."]
        raise ValueError("Documentary release QA is BLOCKED; upload was not attempted: " + "; ".join(str(item) for item in blockers))
    from core.review_contract import sha256_file
    digest = sha256_file(video_path)
    # Certification describes the bytes it just checked, not what the reviewer
    # approved. The render can change between the two checks even while all
    # cooperating package operations hold the package lock.
    if digest != review.get("video_sha256"):
        raise ValueError("Final MP4 changed after human review; upload was not attempted.")
    if release_qa.get("video_sha256") != digest or release_qa.get("video_path") != str(video_path.resolve()):
        raise ValueError("Final MP4 changed after release QA certification; upload was not attempted.")

    # Verify the destination before the upload. Search errors fail closed.
    from core.uploader import (description_with_marker, verify_channel, get_video_release_snapshot,
                               release_metadata_problems)
    channel = verify_channel(force=True)
    if not channel.get("verified") or not channel.get("id"):
        raise ValueError("Authenticated YouTube channel does not match the configured Engineering Physics channel.")
    # Preserve both markers: the source run helps reconciliation and the
    # reviewed-hash marker identifies the approved file. Neither proves absence.
    marker = f"AI_STUDIO_SOURCE_RUN_ID:{source_run_id}"
    from core.upload_guard import UploadIntent
    intent = UploadIntent(root, marker, digest)
    reconciled = intent.begin(find_private_video_by_marker)
    existing_video_id = reconciled or find_private_video_by_marker(marker)
    description = description_with_marker(metadata["description"], f"AI-STUDIO-REVIEWED-SHA256:{digest}")
    expected_remote = {"title": metadata["title"], "description": description_with_marker(description, marker),
                       "tags": metadata["tags"], "categoryId": metadata["category_id"],
                       "contains_synthetic": metadata["contains_synthetic"]}
    video_id = None
    try:
        # Even on reuse, upload() verifies channel, privacy and reviewed metadata.
        video_id = upload(
            video_path, metadata["title"], description, metadata["tags"],
            category_id=metadata["category_id"], contains_synthetic=metadata["contains_synthetic"],
            privacy_status="private", disable_scheduling=True, marker=marker, expected_sha256=digest,
            expected_existing_id=existing_video_id)
        intent.unverified(video_id)
    except Exception as exc:
        uncertain_id = getattr(exc, "video_id", None) or video_id
        intent.unverified(uncertain_id)
        if uncertain_id:
            (root / "youtube-upload-result.json").write_text(json.dumps({
                "source_run_id": source_run_id, "video_id": uncertain_id, "sha256": digest,
                "privacy_verified": False, "status": "verification_failed",
                "error": f"{type(exc).__name__}: {exc}"[:1000]}, indent=2) + "\n", encoding="utf-8")
        raise
    output = root / "youtube-upload-result.json"
    output.write_text(json.dumps({"source_run_id": source_run_id, "video_id": video_id,
                                  "sha256": digest, "privacy_verified": False,
                                  "status": "uploaded_unverified"}, indent=2) + "\n", encoding="utf-8")
    processing = wait_processed(video_id, max_wait=600)
    stored = get_video_release_snapshot(video_id)
    problems = []
    if not stored.get("found"):
        problems.append("YouTube did not return the uploaded documentary.")
    else:
        if stored.get("privacy_status") != "private":
            problems.append(f"YouTube stored privacy {stored.get('privacy_status')!r}, not 'private'.")
        if stored.get("publish_at"):
            problems.append("YouTube returned a scheduled publish time; this release must never schedule.")
        if stored.get("upload_status") not in {"uploaded", "processed"}:
            problems.append("YouTube did not confirm that the video was accepted.")
        if stored.get("channel_id") != channel.get("id"):
            problems.append("YouTube video channel ID does not match the verified Engineering Physics channel.")
        problems.extend(release_metadata_problems(stored, expected_remote))
    if processing != "ok":
        problems.append(f"YouTube processing status is {processing!r}, not 'ok'.")
    result = {
        "source_run_id": source_run_id,
        "video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "privacy_status": stored.get("privacy_status"),
        "channel_id": stored.get("channel_id"),
        "channel_title": channel.get("title"),
        "publish_at": stored.get("publish_at"),
        "privacy_verified": not problems,
        "verification_problems": problems,
        "processing_status": processing,
        "reused_existing_upload": bool(existing_video_id),
        "status": "verification_failed" if problems else "uploaded",
        "title": metadata["title"],
        "file": str(video_path.relative_to(root)),
        "size_bytes": video_path.stat().st_size,
        "sha256": digest,
        "duration_seconds": probe.get("duration_seconds"),
        "release_evidence": evidence,
        "human_review": {"reviewer": review.get("reviewer"), "video_sha256": review.get("video_sha256")},
        "release_qa_certificate": release_qa,
    }
    output = root / "youtube-upload-result.json"
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if problems:
        raise RuntimeError("Private upload could not be verified: " + "; ".join(problems))
    intent.verified(video_id)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--source-run-id", required=True)
    parser.add_argument("--machine-only", action="store_true",
                        help="Use the strict machine-QA policy in addition to the mandatory exact-file human review.")
    args = parser.parse_args()
    failure_path = args.artifact_dir / "youtube-upload-failure.json"
    try:
        upload_automated_artifact(args.artifact_dir, args.source_run_id, machine_only=args.machine_only)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        # Leave a machine-readable reason for the job summary and the failure alert.
        try:
            failure_path.write_text(json.dumps(
                {"source_run_id": args.source_run_id, "error_type": type(exc).__name__,
                 "error": f"{type(exc).__name__}: {exc}"[:1000]}, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
        except OSError:
            pass
        return 1
    try:
        failure_path.unlink()
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
