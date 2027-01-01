"""One upload gate for every pipeline: technical, content, source and rights QA,
and the human review of the exact file (``core/local_review.py``).

Root cause addressed: only documentaries had a release gate. Shorts could be
uploaded with a FAIL quality status, a missing file, unsafe script claims or
nothing but fallback visuals, and ``run_daily`` stored documentaries as format
``long`` which skipped certification entirely.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from core import config as cfg


class ReleaseBlocked(RuntimeError):
    """The job must not be uploaded; ``reasons`` lists every failed check."""

    def __init__(self, reasons):
        self.reasons = list(reasons)
        super().__init__("Upload blocked: " + "; ".join(self.reasons))


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes"}


def _load(path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def evaluate(row: dict, build_dir: Path | None = None, *, require_human_review: bool = True) -> dict:
    """Run every gate and return a JSON-safe report (never raises for a failed gate)."""
    from core.db import normalize_format
    job_id = row.get("id")
    fmt = normalize_format(row.get("format"))
    build_dir = Path(build_dir) if build_dir else cfg.BUILD_DIR / f"job_{job_id}"
    checks, blocking = [], []

    def check(name, ok, detail, required=True):
        checks.append({"check": name, "status": "PASS" if ok else ("FAIL" if required else "WARN"),
                       "detail": detail})
        if not ok and required:
            blocking.append(f"{name}: {detail}")

    video = Path(str(row.get("video_path") or ""))
    exists = bool(row.get("video_path")) and video.is_file() and video.stat().st_size > 50_000
    check("video_file", exists, str(video) if exists else "rendered video is missing or empty")
    check("job_status", row.get("status") in {"done", "approved", "uploaded"},
          f"job status is '{row.get('status')}'")

    # Technical QA
    report_path = row.get("quality_report_path") or build_dir / "quality_report.json"
    quality = _load(report_path)
    status = str(quality.get("status") or row.get("quality_status") or "").upper()
    check("technical_qa", status in {"PASS", "REVIEW"},
          f"quality status is '{status or 'missing'}'"
          + (": " + "; ".join(map(str, quality.get("issues", [])[:3])) if quality.get("issues") else ""))
    if exists and quality.get("video_path"):
        # The report must describe this exact file, not an earlier render.
        same_file = Path(str(quality["video_path"])).name == video.name
        check("qa_matches_video", same_file,
              "quality report describes this file" if same_file
              else "quality report belongs to a different file")
    if exists and "video_sha256" in quality:
        from core.review_contract import sha256_file
        try:
            same_bytes = sha256_file(video) == str(quality["video_sha256"]).lower()
        except OSError:
            same_bytes = False
        check("qa_video_sha256", same_bytes,
              "QA digest matches the render" if same_bytes else "Render changed or unreadable. Run QA again.")
    if quality.get("upload_blocked"):
        check("visual_fallback_share", False, str(quality.get("upload_block_reason") or
                                                  "too many fallback visuals"))

    # Content QA (Shorts scripts)
    script = {}
    try:
        script = json.loads(row.get("script_json") or "{}")
    except ValueError:
        check("script_json", False, "stored script is not valid JSON")
    if fmt in {"shorts", "news_short"} and script.get("scenes"):
        from core.content_qa import validate_shorts_script
        content = validate_shorts_script(script, row.get("language") or "english")
        check("content_qa", content["status"] != "FAIL", "; ".join(content["issues"]) or "ok")
        if not require_human_review:
            check("automated_content_qa", content["status"] == "PASS",
                  "; ".join(content["issues"]) or f"content QA status is {content['status']!r}")

    # Rights QA (asset provenance)
    manifest = _load(build_dir / "asset_manifest.json")
    if fmt == "shorts":
        if manifest:
            missing = manifest.get("without_provenance") or []
            check("asset_provenance", not missing or not _flag("REQUIRE_ASSET_PROVENANCE"),
                  f"{len(missing)} asset(s) have no recorded source" if missing else "all assets recorded",
                  required=_flag("REQUIRE_ASSET_PROVENANCE"))
        else:
            check("asset_provenance", False, "asset_manifest.json is missing",
                  required=_flag("REQUIRE_ASSET_PROVENANCE"))
        if not require_human_review:
            check("automated_asset_provenance", bool(manifest) and not (manifest.get("without_provenance") or []),
                  "every used visual must have recorded provenance")
            fallback = _load(build_dir / "visual_fallback_report.json")
            fallback_count = int(fallback.get("fallback_card_count", fallback.get("count", 0)) or 0)
            check("no_fallback_cards", bool(fallback) and fallback_count == 0,
                  f"fallback-card count is {fallback_count}; report must exist and be zero")
            audio = _load(build_dir / "audio_quality_report.json")
            check("audio_quality", str(audio.get("status") or "").upper() == "PASS",
                  f"audio QA status is {audio.get('status') or 'missing'}")
            captions = build_dir / "subs.ass"
            check("captions", captions.is_file() and captions.stat().st_size > 0,
                  "non-empty generated captions are required")
            check("strict_technical_qa", status == "PASS" and not quality.get("upload_blocked"),
                  f"quality status is {status or 'missing'}; automated release requires PASS with no upload block")

    # Mission 03 items 25/26: publish only from a licensed model with an
    # authorized voice. An engine missing from the register, or a paid
    # provider, blocks outright. An *unreviewed* licence is surfaced as a
    # visible WARN instead of being silently accepted or falsely hardened:
    # the live narration smoke runs the local model with no reviewed
    # weights licence today, and claiming otherwise would manufacture the
    # compliance signal rather than record it.
    licensing = _load(build_dir / "narration_synthesis_report.json").get("voice_licensing") or {}
    strict_voice = _flag("STUDIO_REQUIRE_LICENSED_VOICE")
    if licensing:
        reasons = "; ".join(licensing.get("reasons") or []) or "voice is authorized for publication"
        check("voice_authorization", not licensing.get("blocking"), reasons)
        if licensing.get("status") == "UNVERIFIED":
            check("voice_license_reviewed", False, reasons, required=False)
    else:
        check("voice_authorization", not strict_voice,
              "the build wrote no voice licensing record, so the published voice "
              "cannot be attributed to an authorized engine",
              required=strict_voice)

    # Phase 7 conformance: "Missing assets — Zero". The §23 output-package
    # audit must be present and complete before anything is released; a
    # missing or incomplete audit blocks the release (never a warning).
    package_audit = _load(build_dir / "package_audit.json")
    if package_audit:
        check("package_completeness", bool(package_audit.get("complete")),
              f"{int(package_audit.get('missing_count') or 0)} of "
              f"{int(package_audit.get('total_items') or 0)} required package items missing"
              if not package_audit.get("complete") else "all required package items present")
    else:
        check("package_completeness", False, "package_audit.json is missing; run the §23 audit")

    # Documentary certification (existing fail-closed evidence gate)
    if fmt == "longform":
        try:
            from core.release_certification import assert_release_certified
            assert_release_certified(build_dir, video)
            check("documentary_certification", True, "release certification passed")
        except Exception as exc:
            check("documentary_certification", False, str(exc)[:500])

    # News Shorts carry their own verification packet.
    if fmt == "news_short":
        verification = _load(build_dir / "verification.json")
        check("news_source_verification", verification.get("status") == "PASS",
              f"source verification is '{verification.get('status') or 'missing'}'")

    # Mission 05: independent re-measurement of the artifact itself.
    # Everything above this point reads JSON that the production pipeline wrote about its own work,
    # and binds it to the video by filename. A stale report describing an earlier render under the
    # same name satisfies those checks. This gate opens the file, decodes it, meters it and compares
    # what it finds against what the package claims -- and in the automated path, where nobody is
    # watching, a critical finding stops the upload. In the human path it is surfaced, not enforced:
    # a reviewer's judgement still governs, and silently flipping that here would change release
    # behaviour for every pipeline in one commit.
    independent = None
    if exists and _flag("STUDIO_SKIP_INDEPENDENT_QA"):
        # Visible, never silent: an operator may decline the independent re-measurement, and that
        # decision is recorded in release_gate.json as a WARN. Declining is never a PASS.
        check("independent_final_qa", False,
              "skipped by operator request (STUDIO_SKIP_INDEPENDENT_QA): the artifact was not "
              "independently re-measured", required=False)
    elif exists:
        try:
            from core.ffmpeg_utils import tools_available
            media_tools = tools_available()
        except Exception:
            media_tools = {}
        if not (media_tools.get("ffmpeg") and media_tools.get("ffprobe")):
            # Missing media tools is an environment fact, not a defect in the video. Recorded as a
            # WARN unless the deployment demands the guarantee. A production host always has them --
            # the pipeline just used ffmpeg to render the file it is releasing.
            independent = {"status": "UNAVAILABLE", "publish_allowed": False, "blocking": [],
                           "unverified": ["all"], "scenes": [], "report": None}
            check("independent_final_qa", False,
                  "FFmpeg/FFprobe are not installed here, so the artifact could not be independently "
                  "re-measured; this release relies on the pipeline's own reports",
                  required=_flag("STUDIO_REQUIRE_INDEPENDENT_QA"))
        else:
          try:
            from src.final_video_qa import validate as validate_final
            package = _load(build_dir / "production_manifest.json") or {}
            declared_scenes = package.get("scenes") or (script.get("scenes") if isinstance(script, dict) else None) or []
            if not any(isinstance(row, dict) and "assets" in row for row in declared_scenes):
                # Shorts and news builds record visuals in asset_manifest.json keyed by scene index,
                # not inside the script scenes. Merge them so per-scene coverage measures the render
                # rather than the shape of one pipeline's intermediate JSON.
                records = (_load(build_dir / "asset_manifest.json") or {}).get("assets") or []
                by_scene: dict[int, list] = {}
                for record in records:
                    index = int(record.get("scene") or record.get("scene_index") or 0)
                    if index >= 1:
                        by_scene.setdefault(index, []).append(record)
                if by_scene:
                    declared_scenes = [
                        {**row, "scene_id": str(row.get("scene_id") or f"scene-{position}"),
                         "assets": by_scene.get(position, [])}
                        for position, row in enumerate(declared_scenes, 1)]
            video_claims = package.get("video") or {}
            final_report = validate_final(
                video,
                manifest=package,
                scenes=declared_scenes,
                claims={"language": row.get("language") or "",
                        "scenes": declared_scenes,
                        "duration_seconds": video_claims.get("duration_seconds") or package.get("duration_seconds"),
                        "quality_report": quality or None},
                expected={"resolution": video_claims.get("resolution") or package.get("resolution"),
                          "fps": video_claims.get("fps") or package.get("fps"),
                          "duration_seconds": video_claims.get("duration_seconds") or package.get("duration_seconds"),
                          # Declared by the package if it states one; otherwise inferred, which the
                          # validator treats as advisory rather than as a rejected release.
                          "target_lufs": package.get("target_lufs") or (-16.0 if fmt == "longform" else -14.0),
                          "target_lufs_declared": package.get("target_lufs") is not None},
                evidence_dir=build_dir / "qa_independent")
            independent = {
                "status": final_report["status"],
                "publish_allowed": final_report["publish_allowed"],
                "blocking": [f"{row_['gate']}: {row_['message']}"
                             for row_ in final_report["blocking_failures"]][:8],
                "unverified": [row_["gate"] for row_ in final_report["unverified"]],
                "scenes": [row_["scene_id"] for row_ in final_report["scenes"] if row_["worst"] == "FAIL"],
                "report": str(build_dir / "qa_independent" / "report.json"),
            }
          except Exception as exc:  # never let an observability failure look like a pass
            independent = {"status": "ERROR", "publish_allowed": False,
                           "blocking": [f"independent QA could not run: {type(exc).__name__}: {exc}"],
                           "unverified": [], "scenes": [], "report": None}
          summary = "; ".join(independent["blocking"]) or "artifact re-measured clean"
          check("independent_final_qa", not independent["blocking"], summary[:600],
                required=(not require_human_review))

    # Human review: the same rules as the GitHub release workflows.  Checked last,
    # and only when a video exists, so earlier failures are reported on their own.
    review = None
    if exists and require_human_review:
        from core.local_review import review_status
        review = review_status(row, build_dir)
        check("human_review", review["ok"], review["detail"])

    return {"job_id": job_id, "format": fmt, "status": "BLOCKED" if blocking else "PASS",
            "blocking": blocking, "checks": checks,
            "independent_qa": independent,
            "review_mode": "human" if require_human_review else "automated",
            "human_review": {"approved": bool(review and review["ok"]),
                             "reviewer": review.get("reviewer") if review else None,
                             "video_sha256": review.get("video_sha256") if review else None,
                             "package_dir": review.get("package_dir") if review else None,
                             "publish": review.get("publish") if review else None}}


def assert_uploadable(row: dict, build_dir: Path | None = None, *, require_human_review: bool = True) -> dict:
    report = evaluate(row, build_dir, require_human_review=require_human_review)
    try:
        target = (Path(build_dir) if build_dir else cfg.BUILD_DIR / f"job_{row.get('id')}")
        target.mkdir(parents=True, exist_ok=True)
        (target / "release_gate.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    if report["status"] != "PASS":
        raise ReleaseBlocked(report["blocking"])
    return report
