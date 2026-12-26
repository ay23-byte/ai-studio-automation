"""End-to-end orchestration for the three independent v2 content pipelines."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from . import qa
from .artifacts import ArtifactStore, sha256_file
from .audio import analyze_wav, concat_segments, loudness_normalize
from .checkpoints import CheckpointStore
from .config import ALLOWED_CONTENT_TYPES, V2Config
from .editor import Editor
from .errors import (QualityRejected, RenderError, ResearchRejected, ValidationError,
                     V2Error)
from .licenses import AssetLibrary
from .logging import JsonLogger
from .models import Claim, Disagreement, NarrationSegment, ResearchDossier, Scene, Script, Source, UploadResult, VisualSpec, to_dict
from .narration import Narrator, retime_scenes_from_segments, select_narrator
from .notify import send_failure_notification
from .publishing import PrivatePublisher
from .repair import make_revalidator, run_repair_loop
from .research import validate_dossier
from .script_engine import build_script, validate_script
from .subtitles import build_ass, build_subtitles
from .topics import TopicHistory
from .packaging import build_publishing_metadata, write_production_packaging
from .visuals import choose_visuals, plan_visuals


def dossier_from_dict(data: dict) -> ResearchDossier:
    return ResearchDossier(
        topic=str(data.get("topic", "")), content_type=str(data.get("content_type", "")),
        thesis=str(data.get("thesis", "")),
        sources=[Source(
            id=str(s.get("id", "")), title=str(s.get("title", "")),
            publisher=str(s.get("publisher", "")), url=str(s.get("url", "")),
            published_at=str(s.get("published_at", "")),
            reliability=str(s.get("reliability", "")),
            notes=str(s.get("notes", "")), author=str(s.get("author", "")),
            retrieved_at=str(s.get("retrieved_at", "")),
            licensing=str(s.get("licensing", "")),
            retrieval_status=str(s.get("retrieval_status", "") or "ok"),
            evidence_passage=str(s.get("evidence_passage", "")))
                 for s in data.get("sources", [])],
        claims=[Claim(**{k: c.get(k, []) if k == "source_ids" else c.get(k, "")
                         for k in ("id", "text", "status", "source_ids", "evidence", "demonstration_only")})
                for c in data.get("claims", [])],
        disagreements=[Disagreement(**{k: d.get(k, []) if k == "source_ids" else d.get(k, "")
                                       for k in ("claim_id", "description", "source_ids", "resolution")})
                       for d in data.get("disagreements", [])],
        rejected_reason=str(data.get("rejected_reason", "")),
        demo_mode=bool(data.get("demo_mode", True)),
    )


def _visual_from_dict(data: dict) -> VisualSpec:
    return VisualSpec(
        description=str(data.get("description", "")),
        kind=str(data.get("kind", "generated")),
        source_url=str(data.get("source_url", "")),
        rights=str(data.get("rights", "synthetic demonstration graphic")),
        duration=float(data.get("duration", 6.0)),
        transition=str(data.get("transition", "fade")),
        camera_movement=str(data.get("camera_movement", "slow push-in")),
        on_screen_text=str(data.get("on_screen_text", "")),
        asset_requirements=str(data.get("asset_requirements", "")),
        claim_ids=[str(x) for x in (data.get("claim_ids") or [])],
    )


def _scene_from_dict(data: dict) -> Scene:
    return Scene(
        id=str(data.get("id", "")),
        narration=str(data.get("narration", "")),
        visual=_visual_from_dict(data.get("visual") or {}),
        start=float(data.get("start", 0.0)),
        end=float(data.get("end", 0.0)),
        subtitle=str(data.get("subtitle", "")),
        motion=str(data.get("motion", "")),
        transition=str(data.get("transition", "")),
        audio=str(data.get("audio", "narration + quiet bed")),
    )


def script_from_dict(data: dict) -> Script:
    return Script(
        content_type=str(data.get("content_type", "")),
        title=str(data.get("title", "")),
        central_question=str(data.get("central_question", "")),
        hook=str(data.get("hook", "")),
        scenes=[_scene_from_dict(s) for s in (data.get("scenes") or [])],
        takeaway=str(data.get("takeaway", "")),
        claim_ids=[str(x) for x in (data.get("claim_ids") or [])],
        metadata=dict(data.get("metadata") or {}),
    )


def _segments_from_dict(items: list[dict]) -> list[NarrationSegment]:
    return [NarrationSegment(
        id=str(d.get("id", "")),
        text=str(d.get("text", "")),
        start=float(d.get("start", 0.0)),
        end=float(d.get("end", 0.0)),
        audio_path=str(d.get("audio_path", "")),
        voice=str(d.get("voice", "")),
    ) for d in (items or [])]


def _run_id(content_type: str, title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:32] or "topic"
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{content_type}-{slug}-{stamp}"


def _failure_report(exc, *, checkpoints, content_type, run_id):
    stage = checkpoints.resume_stage() or "complete"
    last_ok = [s for s in ("research", "script", "narration", "visuals", "render", "qa", "publish")
               if checkpoints.is_done(s)]
    recoverable = not isinstance(exc, (ResearchRejected, QualityRejected, ValidationError))
    code = getattr(exc, "code", "")
    if isinstance(exc, (TimeoutError,)):
        category = "timeout"
    elif code == "DEPENDENCY_MISSING":
        category = "dependency"
    elif isinstance(exc, (ResearchRejected, QualityRejected, ValidationError)):
        category = "validation"
    elif isinstance(exc, RenderError):
        category = "render"
    elif code in {"PROVIDER_FAILURE", "PUBLICATION_FAILED", "UPLOAD_BLOCKED"}:
        category = "provider"
    else:
        category = "runtime"
    suggestions = {
        "timeout": "Retry from last checkpoint; reduce duration/complexity or increase bounded timeout.",
        "dependency": "Install missing dependency and retry from last checkpoint.",
        "validation": "Fix the input/research/script/quality issue; do not bypass gates.",
        "render": "Inspect render logs/artifacts; retry from last checkpoint.",
        "provider": "Check provider credentials/availability; retry from last checkpoint.",
        "runtime": "Inspect sanitized logs and last checkpoint; retry.",
    }
    return {
        "failed_stage": stage,
        "error_category": category,
        "component": "production_v2",
        "content_type": content_type,
        "run_id": run_id,
        "retry_count": 0,
        "recoverable": recoverable,
        "last_valid_checkpoint": last_ok[-1] if last_ok else None,
        "completed_stages": last_ok,
        "suggested_action": suggestions.get(category, suggestions["runtime"]),
        "error_code": getattr(exc, "code", "UNEXPECTED_ERROR"),
        "error_type": type(exc).__name__,
    }


def run_pipeline(content_type: str, title: str, dossier: ResearchDossier, config: V2Config, *,
                 narrator: Narrator | None = None, uploader=None,
                 run_id: str | None = None) -> dict:
    """Run one content pipeline with fail-closed QA and private-only publishing."""
    config.assert_safe()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise ValidationError(f"unknown content type {content_type!r}")
    rules = config.rules_for(content_type)
    run_id = run_id or _run_id(content_type, title)
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", run_id):
        raise ValidationError("run ID must be a simple identifier, not a path")
    store = ArtifactStore(config.output_dir, run_id)
    logger = JsonLogger(store.path("events.jsonl"), run_id=run_id)
    checkpoints = CheckpointStore(store.path("checkpoints.json"))
    result: dict = {"run_id": run_id, "content_type": content_type, "title": title,
                    "state": "FAILED", "video_ready": False, "artifact_dir": str(store.root),
                    "demo_mode": dossier.demo_mode}
    try:
        from .deps import require_dependencies
        deps = require_dependencies(config)
        store.write_json("dependency_report.json", deps.as_dict())
        logger.info("dependencies", status=deps.status)

        if dossier.rejected_reason or dossier.content_type != content_type:
            raise ResearchRejected(dossier.rejected_reason or "dossier content type mismatch")
        research = validate_dossier(dossier, min_sources=rules.min_sources)
        store.write_json("research_dossier.json", to_dict(dossier))
        store.write_json("research_assessment.json", research.as_dict())
        if not research.accepted:
            raise ResearchRejected("research dossier failed validation: "
                                   + "; ".join(research.issues[:8]))
        checkpoints.done("research")

        history = TopicHistory(config.output_dir / "topic_history.json")
        is_resume = any(checkpoints.is_done(s) for s in ("research", "script", "narration", "visuals", "render", "qa", "publish"))
        if not is_resume and history.is_duplicate(title, content_type):
            raise ValidationError("topic is a near-duplicate of a previous production")

        script = build_script(dossier, config, title=title)
        script_assessment = validate_script(script, dossier, rules)
        store.write_json("script.json", to_dict(script))
        store.write_json("script_assessment.json", script_assessment.as_dict())
        if not script_assessment.accepted:
            raise ValidationError("script failed validation: " + "; ".join(script_assessment.issues[:8]))
        checkpoints.done("script")
        # Refuse unsupported automatic scene selections before narration or rendering.
        store.write_json("visual_selection.json", choose_visuals(script.scenes, config))

        planned_duration = sum(s.visual.duration for s in script.scenes)
        mixed = store.path("narration_mix.wav")
        master = store.path("narration_master.wav")
        segments = None
        normalization = None
        backend = narrator
        if checkpoints.is_done("narration"):
            try:
                seg_data = store.load_json("narration_segments.json", None)
                normalization = store.load_json("audio_processing.json", None)
                if isinstance(seg_data, list) and seg_data and isinstance(normalization, dict):
                    cand_segments = _segments_from_dict(seg_data)
                    if (mixed.is_file() and mixed.stat().st_size > 0
                            and master.is_file() and master.stat().st_size > 0
                            and all(Path(s.audio_path).is_file() for s in cand_segments)):
                        segments = cand_segments
                        narrator_name_resumed = str(
                            checkpoints.payload("narration").get("narrator")
                            or (cand_segments[0].voice if cand_segments else ""))
                        if backend is None:
                            # lightweight shim for QA/publish metadata on resume
                            class _NarratorShim:
                                backend = narrator_name_resumed
                            backend = _NarratorShim()
                        logger.info("resume_narration", segments=len(segments))
            except Exception:
                segments = None
                normalization = None
            if segments is None:
                checkpoints.clear("narration")
        fresh_narration = segments is None
        if fresh_narration:
            backend = narrator or select_narrator(config)[0]
            segments = backend.synthesize(script, store.path("audio"), config)
            store.write_json("narration_segments.json", to_dict(segments))
        # (8.2) Actual narration drives scene timing before mixing, subtitle
        # validation and rendering — never the script's estimated length.
        planned_duration = retime_scenes_from_segments(script, segments)
        duration_rules = config.rules_for(content_type)
        if not duration_rules.min_duration <= planned_duration <= duration_rules.max_duration:
            raise ValidationError(
                f"actual narration duration {planned_duration:.1f}s outside the "
                f"allowed range {duration_rules.min_duration:.0f}-"
                f"{duration_rules.max_duration:.0f}s")
        if fresh_narration:
            concat_segments(segments, mixed, min_duration=planned_duration)
            normalization = loudness_normalize(mixed, master, config)
            store.write_json("audio_processing.json", normalization)
            checkpoints.done("narration", {"narrator": str(getattr(backend, "backend", "") or "")})

        srt_text = build_subtitles(segments, config)
        srt_path = store.write_text("subs.srt", srt_text)
        store.write_text("subs.ass", build_ass(segments, config))
        subtitle_check = qa.subtitles(srt_text, segments, config, planned_duration)
        if subtitle_check["status"] != "PASS":
            raise ValidationError("subtitle validation failed: " + "; ".join(subtitle_check["issues"][:6]))

        library = AssetLibrary()
        visuals = plan_visuals(script.scenes, store.root, library, config, content_type)
        store.write_json("asset_manifest.json", {"assets": [a.record.as_dict() for a in visuals]})
        library.write_licenses_csv(store.path("licenses.csv"))
        library.write_credits(store.path("credits.txt"))
        store.write_json("visual_plan.json", to_dict([{
            "scene_id": v.scene_id, "kind": v.kind, "description": v.description,
            "rights": v.record.license, "sha256": v.record.sha256} for v in visuals]))
        checkpoints.done("visuals")

        rendered = None
        if checkpoints.is_done("render"):
            try:
                cand = store.load_json("render.json", None)
                if isinstance(cand, dict) and cand.get("video"):
                    cand_video = Path(cand["video"])
                    if cand_video.is_file() and cand_video.stat().st_size > 0:
                        rendered = cand
                        logger.info("resume_render", video=str(cand_video))
            except Exception:
                rendered = None
            if rendered is None:
                checkpoints.clear("render")
        if rendered is None:
            rendered = Editor().render(scenes=script.scenes, assets=visuals, segments=segments,
                                       mixed_audio=master, subtitles=srt_path, store=store,
                                       config=config, content_type=content_type)
            checkpoints.done("render")
        video = Path(rendered["video"])
        result["video_ready"] = video.is_file()
        logger.info("render", video=str(video), warnings=rendered.get("warnings", []))

        media = qa.technical(video, config, content_type, expected_duration=planned_duration,
                             subtitles=srt_path)
        duration = float((media.get("evidence", {}).get("probe", {}).get("format", {}) or {})
                         .get("duration") or planned_duration)
        parts = {
            "technical": media,
            "visual": qa.visual(video, store.root, config, content_type,
                                scene_count=len(script.scenes)),
            "editing": qa.editing_defects(video, config),
            "audio": qa.audio(master, config),
            "subtitles": subtitle_check,
            "research": qa.research(dossier, research),
            "content": qa.content(script, dossier, script_assessment, history),
            "copyright": qa.copyright(library),
        }
        narrator_name = str(getattr(backend, "backend", "") or "")
        if not narrator_name or any(word in narrator_name.lower() for word in ("mock", "tone", "espeak", "silence")):
            parts["audio"]["status"] = "FAIL"
            parts["audio"].setdefault("issues", []).append(
                "mock, tone, silence or robotic fallback narration is not publication-ready")

        # (§9.7) Bounded autonomous repair: regenerate only the affected
        # artifact, revalidate with the same QA check, record every attempt,
        # stop at config.repair_attempts, escalate anything unresolved.
        repair_outcome = run_repair_loop(
            parts,
            revalidate=make_revalidator(
                video=video, config=config, content_type=content_type,
                expected_duration=planned_duration, subtitles=srt_path,
                master=master, segments=segments, srt_path=srt_path),
            context={"config": config, "mixed": mixed, "master": master,
                     "segments": segments, "srt_path": srt_path},
            max_attempts=config.repair_attempts,
        )
        if repair_outcome.attempted or repair_outcome.escalated:
            store.write_json("repair_history.json", repair_outcome.as_dict())
            result["repair"] = repair_outcome.as_dict()

        report = qa.build_report(parts, store, content_type=content_type, run_id=run_id)
        checkpoints.done("qa")
        logger.info("qa", decision=report.decision())
        if not history.is_duplicate(title, content_type):
            history.record(title, content_type, "PLANNED")

        # (8.7/8.8) packaging: timeline, chapters, config, thumbnail and
        # platform-validated metadata — all derived from this run's data.
        packaging_summary = write_production_packaging(
            store, script=script, segments=segments, visuals=visuals,
            config=config, content_type=content_type, run_id=run_id,
            narrator=narrator_name, topic=dossier.topic)
        result["packaging"] = packaging_summary
        if not packaging_summary["metadata_within_limits"]:
            raise ValidationError(
                "publishing metadata exceeds platform limits: "
                + "; ".join(packaging_summary["metadata_issues"]))
        publishing = build_publishing_metadata(
            script, topic=dossier.topic, content_type=content_type)
        metadata = {"title": publishing["title"],
                    "description": publishing["description"],
                    "tags": publishing["tags"],
                    "category_id": "27", "contains_synthetic": None}
        if report.upload_eligibility == "PASS":
            from .review import create_review_package
            result["review_package"] = create_review_package(
                store.root, content_type=content_type, script=script, dossier=dossier,
                visuals=visuals, quality=report, metadata=metadata, narrator=narrator_name)
        publisher = PrivatePublisher(config.output_dir / "publish_ledger.json", config)
        upload = None
        if checkpoints.is_done("publish"):
            try:
                prev = store.load_json("upload_result.json", None)
                if isinstance(prev, dict) and prev.get("state") == "UPLOADED_PRIVATE":
                    upload = UploadResult(
                        state=str(prev.get("state", "")),
                        video_id=str(prev.get("video_id", "")),
                        privacy=str(prev.get("privacy", "")),
                        uploaded_at=str(prev.get("uploaded_at", "")),
                        marker=str(prev.get("marker", "")),
                        content_hash=str(prev.get("content_hash", "")),
                        version=str(prev.get("version", "")),
                        reused_existing_upload=bool(prev.get("reused_existing_upload", False)),
                        error=str(prev.get("error", "")),
                        evidence=dict(prev.get("evidence") or {}),
                    )
                    logger.info("resume_publish", state=upload.state)
            except Exception:
                upload = None
            if upload is None:
                checkpoints.clear("publish")
        if upload is None:
            upload = publisher.publish(video=video, metadata=metadata, quality=report, version="v1", uploader=uploader,
                                       content_hash=sha256_file(video), expected_mode={
                                           "documentary": "longform", "news_short": "daily_news",
                                           "physics_short": "shortform"}[content_type])
            if upload.state == "UPLOADED_PRIVATE":
                checkpoints.done("publish")
        store.write_json("upload_result.json", upload.__dict__)
        result["state"] = upload.state
        result["upload"] = upload.__dict__
        result["quality"] = report.decision()
        result["quality_issues"] = report.issues
        result["warnings"] = report.warnings + rendered.get("warnings", [])
    except V2Error as exc:
        result["state"] = ("QUALITY_REJECTED" if isinstance(exc, (QualityRejected, ResearchRejected))
                           else "FAILED")
        result["error"] = exc.message
        result["error_code"] = exc.code
        failure_report = _failure_report(exc, checkpoints=checkpoints, content_type=content_type, run_id=run_id)
        try:
            checkpoints.failed(failure_report.get("failed_stage", "unknown"), exc.code)
        except Exception:
            pass
        result["failure_report"] = failure_report
        failure = exc.as_dict()
        failure["failure_report"] = failure_report
        store.write_json("failure.json", failure)
        logger.error("pipeline_failed", code=exc.code, error=exc.message)
        send_failure_notification(result["state"], result, config)
    except Exception as exc:  # noqa: BLE001 - unexpected failures must be visible, never green
        result["state"] = "FAILED"
        # Do not persist raw exception text; it may contain secrets/tokens.
        result["error"] = type(exc).__name__
        result["error_code"] = "UNEXPECTED_ERROR"
        failure_report = _failure_report(exc, checkpoints=checkpoints, content_type=content_type, run_id=run_id)
        try:
            checkpoints.failed(failure_report.get("failed_stage", "unknown"), type(exc).__name__)
        except Exception:
            pass
        result["failure_report"] = failure_report
        store.write_json("failure.json", {"code": result["error_code"], "error": result["error"], "failure_report": failure_report})
        logger.error("pipeline_failed_unexpected", error_type=type(exc).__name__)
        send_failure_notification(result["state"], result, config)

    store.write_json("run_report.json", result)
    store.finalize_manifest()
    return result
