"""Create and resume an exact-file human-review handoff for a v2 production.

This is an adapter to the shared review contract, not an approval mechanism.
It copies only the video, captions and visuals actually used by the renderer;
source and licence fields come from the recorded asset and research dossiers.
A fresh package has no decisions and can never upload. Resumption does not
re-render or invent evidence, and uses the reviewed metadata unchanged.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from .artifacts import sha256_file
from .models import QualityReport

MODE = {"documentary": "longform", "news_short": "daily_news", "physics_short": "shortform"}
CHECKS = ("technical", "visual", "audio", "subtitles", "research", "content", "copyright")
PACKAGE_NAME = "shared_review_package"


def _quality_is_publishable(quality: QualityReport) -> bool:
    checks = quality.evidence.get("checks") if isinstance(quality.evidence, dict) else None
    return (quality.upload_eligibility == "PASS"
            and all(getattr(quality, field) == "PASS" for field in QualityReport.FIELD_NAMES)
            and isinstance(checks, dict) and all(checks.get(name) == "PASS" for name in CHECKS))


def create_review_package(run_dir: Path, *, content_type: str, script, dossier, visuals,
                          quality: QualityReport, metadata: dict, narrator: str) -> dict:
    """Build a fresh package without racing a release or another builder."""
    from core import review_packaging as packaging

    run = Path(run_dir).resolve()
    if content_type not in MODE or not run.is_dir():
        raise ValueError("A valid v2 run directory and content type are required.")
    with packaging.package_build_lock(run / PACKAGE_NAME):
        return _create_review_package_locked(run, content_type=content_type, script=script, dossier=dossier,
                                             visuals=visuals, quality=quality, metadata=metadata, narrator=narrator)


def _create_review_package_locked(run_dir: Path, *, content_type: str, script, dossier, visuals,
                                  quality: QualityReport, metadata: dict, narrator: str) -> dict:
    """Build a fresh review-only package from the files used by this render.

    This deliberately refuses to overwrite an existing package or its decisions.
    Every machine check must pass and demo/mock narration is not publishable.
    """
    from core import review_contract as contract, review_packaging as packaging

    run = Path(run_dir).resolve()
    if content_type not in MODE or not run.is_dir():
        raise ValueError("A valid v2 run directory and content type are required.")
    if (dossier.content_type != content_type or dossier.demo_mode
            or any(source.reliability == "demo" for source in dossier.sources)
            or any(claim.demonstration_only for claim in dossier.claims)):
        raise ValueError("Demonstration or mismatched research is not publication evidence.")
    if not _quality_is_publishable(quality):
        raise ValueError("Every v2 machine QA check must pass before creating a review package.")
    voice = str(narrator or "").lower()
    if not voice or any(word in voice for word in ("mock", "tone", "espeak", "silence")):
        raise ValueError("Mock, tone, silence or robotic fallback narration cannot be released.")
    target = run / PACKAGE_NAME
    if target.exists():
        raise ValueError("A review package already exists; do not overwrite an earlier human review.")
    video, captions = run / "final.mp4", run / "subs.ass"
    if not video.is_file() or not captions.is_file() or not captions.stat().st_size:
        raise ValueError("The final render and its captions are required.")
    # Validate metadata before presenting it to a reviewer; no upload-time
    # normalization or replacement is allowed.
    publish = {"title": metadata.get("title"), "description": metadata.get("description"),
               "tags": metadata.get("tags"), "category_id": metadata.get("category_id", "27"),
               "contains_synthetic": metadata.get("contains_synthetic")}
    contract.approved_publish_metadata({"publish": publish})

    by_scene = {}
    for visual in visuals:
        if visual.scene_id in by_scene:
            raise ValueError(f"Duplicate rendered visual for {visual.scene_id}.")
        by_scene[visual.scene_id] = visual
    if [scene.id for scene in script.scenes] != [visual.scene_id for visual in visuals]:
        # Editor.render pairs the two lists in order, not by ID.
        raise ValueError("The rendered visuals do not match the script scene order.")

    # Assemble in a sibling temporary directory; partial packages are never
    # presented as a finished review and existing approvals are never removed.
    staging = Path(tempfile.mkdtemp(prefix=".v2-review-", dir=run))
    try:
        (staging / "qa").mkdir()
        # (§9.7) Present the autonomous repair history to the human reviewer
        # whenever the loop ran — repairs must never be invisible evidence.
        if (run / "repair_history.json").is_file():
            packaging.copy_into(run / "repair_history.json", staging,
                                "qa/repair_history.json")
        packaging.copy_into(video, staging, "video.mp4")
        packaging.copy_into(captions, staging, "captions.ass")
        scenes = []
        cursor = 0.0
        for number, scene in enumerate(script.scenes, 1):
            visual = by_scene[scene.id]
            source = Path(visual.image_path).resolve()
            if run not in source.parents or not source.is_file():
                raise ValueError(f"The actual visual for {scene.id} is missing or outside the run.")
            record = visual.record
            if not record.sha256 or sha256_file(source) != record.sha256:
                raise ValueError(f"The actual visual for {scene.id} no longer matches its rights record.")
            suffix = source.suffix.lower() or ".bin"
            relative = packaging.copy_into(source, staging, f"assets/scene_{number:04d}{suffix}")
            origin_url = str(record.source_url or "")
            if record.synthetic:
                # A local conceptual illustration is a project graphic.  A
                # remote or unrecognised synthetic asset is NOT a verified
                # source photograph: its generation evidence is unavailable,
                # so it must remain unknown and block release.
                origin = "project_graphic" if origin_url.startswith("generated-locally://") else "unknown"
                provider = record.creator
            elif contract.is_http_url(origin_url):
                origin, provider = "source", urlparse(origin_url).hostname
            else:
                origin, provider = "unknown", record.creator
            scenes.append({"scene_id": scene.id, "narration": scene.narration,
                           "visual_brief": scene.visual.description, "start_seconds": cursor,
                           "duration_seconds": scene.visual.duration,
                           "assets": [{"path": relative, "asset_type": record.media_type,
                                       "provenance": {"origin": origin, "provider": provider,
                                                      "creator": record.creator, "source_url": origin_url,
                                                      "date_accessed": record.downloaded_at,
                                                      "recorded_synthetic": record.synthetic},
                                       "rights": {"license": record.license, "license_url": record.license_url,
                                                  "attribution": record.attribution_text,
                                                  "usage_scope": record.restrictions}}]})
            cursor += scene.visual.duration
        research = {
            "sources": [{"source_id": s.id, "title": s.title, "publisher": s.publisher, "url": s.url,
                         "published_at": s.published_at, "reliability": s.reliability, "notes": s.notes}
                        for s in dossier.sources],
            "claims": [{"claim_id": c.id, "text": c.text, "source_ids": c.source_ids,
                        "evidence": c.evidence, "status": c.status} for c in dossier.claims],
            "disagreements": [{"claim_id": d.claim_id, "description": d.description,
                               "source_ids": d.source_ids, "resolution": d.resolution}
                              for d in dossier.disagreements],
        }
        status, details = packaging.technical_report(staging, MODE[content_type], staging / "video.mp4")
        packaging.write_qa(staging, "technical", status, details, v2_quality=quality.decision())
        packaging.write_qa(staging, "semantic", "REVIEW",
                           ["Machine QA does not establish that visuals or claims are accurate; inspect each."])
        packaging.write_qa(staging, "audio", "REVIEW", ["Listen to the complete narration and mix."])
        packaging.write_qa(staging, "captions", "REVIEW", ["Check all caption wording and timing."])
        packaging.write_qa(staging, "assets", "REVIEW", ["Inspect each recorded source and rights basis."])
        probe = contract.probe_video(staging / "video.mp4")
        contract.extract_preview_frames(staging / "video.mp4", staging / "preview" / "frames",
                                        count=min(8, max(3, len(scenes))),
                                        duration_seconds=probe["duration_seconds"])
        manifest = contract.build_manifest(
            staging, mode=MODE[content_type], topic=script.title, title=publish["title"], scenes=scenes,
            pipeline_job_id=run.name, research=research, narration={"provider": narrator},
            extra={"publish": publish, "production_v2": {
                "run_id": run.name, "content_type": content_type, "quality": quality.decision(),
                "checks": dict(quality.evidence["checks"]), "narrator": narrator}})
        summary = contract.write_package(staging, manifest, checklist_title="V2 production: human review required")
        staging.rename(target)
        return {"package_dir": str(target), "dashboard": str(target / "review_dashboard.html"),
                "decisions_path": str(target / contract.DECISIONS_NAME), **summary}
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def resume_private(run_dir: Path, config, *, uploader=None):
    """Resume *only* the private release of an already reviewed exact render."""
    from core import review_contract as contract
    from .models import UploadResult
    from .publishing import PrivatePublisher

    run = Path(run_dir).resolve()
    root = run / PACKAGE_NAME
    try:
        config.assert_safe()
        if run.parent != Path(config.output_dir).resolve():
            raise ValueError("Run directory must be directly inside the configured PV2_OUTPUT_DIR.")
        manifest = contract.read_manifest(root)
        info = manifest.get("production_v2")
        if not isinstance(info, dict) or info.get("run_id") != run.name:
            raise ValueError("The package belongs to another v2 run.")
        content_type = info.get("content_type")
        if content_type not in MODE or manifest.get("mode") != MODE[content_type]:
            raise ValueError("The package content type and review mode do not match.")
        if str((manifest.get("source") or {}).get("pipeline_job_id") or "") != run.name:
            raise ValueError("The package does not identify this run.")
        decision = info.get("quality")
        if not isinstance(decision, dict):
            raise ValueError("The review package has no bound v2 quality decision.")
        quality = QualityReport(**{name: decision.get(name, "FAIL") for name in QualityReport.FIELD_NAMES},
                                evidence={"checks": info.get("checks")})
        if not _quality_is_publishable(quality):
            raise ValueError("The bound v2 QA decision is not PASS.")
        voice = str(info.get("narrator") or "").lower()
        if not voice or any(word in voice for word in ("mock", "tone", "espeak", "silence")):
            raise ValueError("The recorded narrator is not eligible for release.")
        metadata = contract.approved_publish_metadata(manifest)
    except (OSError, ValueError, contract.ContractError) as exc:
        return UploadResult(state="REVIEW_REQUIRED", error=str(exc)[:1000])
    return PrivatePublisher(run.parent / "publish_ledger.json", config).publish(
        video=run / "final.mp4", metadata=metadata, quality=quality, uploader=uploader,
        review_package=root, expected_mode=MODE[content_type])
