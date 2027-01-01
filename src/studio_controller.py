"""Review-only controller for existing production engines.

No publishing path, provider installation, executable model output, or implicit
editorial approval.  Inputs must reside inside the project workspace.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

from core.ffmpeg_utils import probe_streams
from src.production_v2.config import ALLOWED_CONTENT_TYPES

ALLOWED_MODES = {"auto", "code_video", "docuframe", "production_v2", "original_shorts"}
STAGES = {"research", "preview", "finish"}
# Content types the unified controller accepts on a v1 job spec.  The V2
# trio plus the review-queue Shorts type and the studio-owned types
# (historical shorts, character storytelling) that the mode registry maps
# onto engines.  Registered modes must never point at a content type this
# whitelist rejects, or the planner would promise invocable runs the
# controller then refuses.
CONTROLLER_CONTENT_TYPES = (*ALLOWED_CONTENT_TYPES, "general_short",
                            "historical_short", "storytelling_short",
                            "storytelling_long")
# Content types rendered in landscape with the long-form duration budget.
LANDSCAPE_CONTENT_TYPES = ("documentary", "storytelling_long")


def _object(data):
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")
    return data


def _relative(root, name):
    if not isinstance(name, str) or not name or len(name) > 240:
        raise ValueError("Invalid input path")
    value = Path(name)
    if value.is_absolute() or any(part in ("..", "") for part in value.parts):
        raise ValueError("Inputs must be relative paths inside workspace")
    target = (root / value).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("Input escapes workspace")
    return target


def load_job(spec_path):
    spec_path = Path(spec_path).resolve(strict=True)
    root = spec_path.parent
    if spec_path.stat().st_size > 65536:
        raise ValueError("Job specification too large")
    raw = spec_path.read_bytes()
    job = _object(json.loads(raw))
    if set(job) != {"version", "mode", "content_type", "inputs", "options"} or job["version"] != 1:
        raise ValueError("Unsupported job schema")
    if job["mode"] not in ALLOWED_MODES or job["content_type"] not in CONTROLLER_CONTENT_TYPES:
        raise ValueError("Unsupported mode or content type")
    inputs, options = _object(job["inputs"]), _object(job["options"])
    mode = job["mode"]
    if mode == "auto":
        indicators = [("code_video", "audio" in inputs),
                      ("docuframe", "stage" in inputs),
                      ("production_v2", "dossier" in inputs),
                      ("original_shorts", "reviewed_script" in inputs)]
        selected = [name for name, present in indicators if present]
        if len(selected) != 1:
            raise ValueError("Ambiguous production engine")
        mode = selected[0]
    if mode == "code_video":
        if job["content_type"] == "general_short":
            raise ValueError("Code Video V3 is not the original Shorts review engine")
        storytelling = job["content_type"] in ("storytelling_short", "storytelling_long")
        if storytelling:
            if set(inputs) not in ({"audio", "story"}, {"audio", "story", "transcript"}):
                raise ValueError("Character storytelling needs audio and one story specification")
            if options:
                raise ValueError("Character storytelling takes no renderer flags")
            story_path = _relative(root, inputs["story"])
            if story_path.stat().st_size > 512000:
                raise ValueError("Story specification exceeds limit")
        elif set(inputs) not in ({"audio", "scenes"}, {"audio", "scenes", "transcript"},
                                 {"audio", "script"}):
            raise ValueError("Code video needs audio and exactly one scene plan or script")
        if not set(options) <= {"scientific", "svg", "routed"} or any(type(v) is not bool for v in options.values()):
            raise ValueError("Invalid renderer flags")
        for name in inputs.values():
            if not _relative(root, name).is_file():
                raise ValueError("Missing code video input")
    elif mode == "original_shorts":
        if job["content_type"] != "general_short":
            raise ValueError("Original Shorts requires general_short; news and science have separate review requirements")
        if set(inputs) != {"reviewed_script"} or set(options) != {"language", "voice_gender"}:
            raise ValueError("Original Shorts requires reviewed_script, language and voice_gender")
        if options["language"] not in ("english", "hindi", "hinglish") or options["voice_gender"] not in ("male", "female"):
            raise ValueError("Unsupported Shorts voice configuration")
        script_path = _relative(root, inputs["reviewed_script"])
        if not script_path.is_file() or script_path.stat().st_size > 100000:
            raise ValueError("Missing or oversized reviewed Shorts script")
    elif mode == "docuframe":
        if job["content_type"] != "documentary" or options:
            raise ValueError("Docuframe supports documentary review only")
        stage = inputs.get("stage")
        if stage not in STAGES:
            raise ValueError("Invalid documentary stage")
        if stage == "research":
            if set(inputs) not in ({"stage", "topic"}, {"stage", "topic", "leads"},
                                   {"stage", "topic", "discover"}):
                raise ValueError("Invalid documentary research inputs")
            if "discover" in inputs and inputs["discover"] is not True:
                raise ValueError("Discovery flag must be explicitly true")
            if "leads" in inputs and not _relative(root, inputs["leads"]).is_file():
                raise ValueError("Reviewed source lead list missing")
        if stage == "preview":
            if set(inputs) not in ({"stage", "review"},
                                   {"stage", "review", "language", "localization"}):
                raise ValueError("Invalid documentary preview inputs")
            if "language" in inputs:
                if inputs["language"] not in ("hi", "hinglish"):
                    raise ValueError("Localized preview must use supported language")
                if not _relative(root, inputs["localization"]).is_file():
                    raise ValueError("Localization review missing")
        if stage == "finish" and set(inputs) != {"stage"}:
            raise ValueError("Invalid documentary finish inputs")
        if stage == "research":
            if not isinstance(inputs["topic"], str) or not 1 <= len(inputs["topic"].strip()) <= 500:
                raise ValueError("Invalid documentary topic")
        if stage == "preview" and not _relative(root, inputs["review"]).is_file():
            raise ValueError("Missing editorial review")
    else:
        if job["content_type"] not in ALLOWED_CONTENT_TYPES:
            raise ValueError("Production V2 does not support this content type")
        if set(inputs) != {"dossier"} or options:
            raise ValueError("V2 requires one reviewed dossier")
        if not _relative(root, inputs["dossier"]).is_file():
            raise ValueError("Missing dossier")
    # Bind retries and completed results to the exact input bytes, not merely
    # the JSON filenames. A changed narration or approved review invalidates
    # the old checkpoint even if job.json itself is unchanged.
    fingerprint = hashlib.sha256(raw)
    for name in sorted(inputs):
        if name in {"audio", "scenes", "script", "transcript", "story",
                    "reviewed_script", "review", "localization", "leads", "dossier"}:
            path = _relative(root, inputs[name])
            fingerprint.update(name.encode("ascii"))
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    fingerprint.update(chunk)
    return root, job, mode, fingerprint.hexdigest()


def _save_json(path, data):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".studio-state-", suffix=".json", delete=False) as handle:
        target = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, allow_nan=False, indent=2)
            handle.write("\n")
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    os.replace(target, path)


def _media_gate(path, content_type):
    info = probe_streams(path)
    landscape = content_type in LANDSCAPE_CONTENT_TYPES
    dimensions = (1920, 1080) if landscape else (1080, 1920)
    limit = 1800 if landscape else 90   # the Shorts framework range is 15-90 seconds
    if (not info["has_video"] or not info["has_audio"] or
            info["video_codec"] != "h264" or
            (info["width"], info["height"]) != dimensions or
            not 1 <= info["duration_seconds"] <= limit):
        raise RuntimeError("Rendered media failed technical review gate")
    from src.studio_quality import inspect
    captions = Path(path).parent / "captions.srt"
    report_file = Path(path).parent / (Path(path).stem + ".studio_quality.json")
    assessment = inspect(path, content_type,
                         captions=captions if captions.is_file() else None,
                         report_file=report_file)
    if assessment["status"] == "FAIL":
        raise RuntimeError("Studio quality gate rejected rendered media")
    return {"path": str(path), "duration_seconds": info["duration_seconds"],
            "size_bytes": info["size_bytes"], "technical": "PASS",
            "quality_report": str(report_file), "release_eligible": False,
            "editorial": "REVIEW_REQUIRED"}


def _dispatch(root, job, mode, *, approve_stills=False):
    inputs = job["inputs"]
    kind = job["content_type"]
    if mode == "code_video":
        from src.code_video_sequence import assemble
        from src.code_video_runner import build
        audio = _relative(root, inputs["audio"])
        output, cache = root / "final.mp4", root / "scene_cache"
        vertical = kind not in LANDSCAPE_CONTENT_TYPES
        if kind in ("storytelling_short", "storytelling_long"):
            from src.code_video_character import MAX_STORY_BYTES, render_story
            story_path = _relative(root, inputs["story"])
            if story_path.stat().st_size > MAX_STORY_BYTES:
                raise ValueError("Story specification exceeds limit")
            render_story(json.loads(story_path.read_text(encoding="utf-8")),
                         audio, output, vertical=vertical)
            if "transcript" in inputs:
                from src.studio_captions import write_estimate
                transcript = _relative(root, inputs["transcript"])
                if transcript.stat().st_size > 100000:
                    raise ValueError("Narration transcript exceeds subtitle limit")
                duration = probe_streams(audio)["duration_seconds"]
                write_estimate(transcript.read_text(encoding="utf-8"), duration,
                               root / "captions.srt")
            return _media_gate(output, kind)
        if "scenes" in inputs:
            path = _relative(root, inputs["scenes"])
            if path.stat().st_size > 1000000:
                raise ValueError("Scene plan exceeds limit")
            scenes = json.loads(path.read_text(encoding="utf-8"))
            assemble(scenes, audio, output, cache, vertical=vertical, **job["options"])
        else:
            script = _relative(root, inputs["script"])
            if script.stat().st_size > 400000:
                raise ValueError("Script exceeds limit")
            build(script.read_text(encoding="utf-8"), audio, output, cache,
                  vertical=vertical, **job["options"])
        if "script" in inputs or "transcript" in inputs:
            from src.studio_captions import write_estimate
            transcript = _relative(root, inputs.get("transcript", inputs.get("script")))
            if transcript.stat().st_size > 100000:
                raise ValueError("Narration transcript exceeds subtitle limit")
            duration = probe_streams(audio)["duration_seconds"]
            write_estimate(transcript.read_text(encoding="utf-8"), duration,
                           root / "captions.srt")
        return _media_gate(output, kind)
    if mode == "original_shorts":
        from src.studio_original_shorts import build_review
        script_path = _relative(root, inputs["reviewed_script"])
        return build_review(script_path, root, content_type=kind, **job["options"])
    if mode == "docuframe":
        from src import code_video_docuframe_run as documentary
        workspace = root / "docuframe_job"
        stage = inputs["stage"]
        if stage == "research":
            options = {}
            if inputs.get("discover") is True:
                options["discover"] = True
            if "leads" in inputs:
                path=_relative(root,inputs["leads"])
                if path.stat().st_size>65536:
                    raise ValueError("Source lead list too large")
                options["leads"]=json.loads(path.read_text(encoding="utf-8"))
            result = documentary.start(workspace, inputs["topic"], **options)
            return {"research_packet": str(result), "editorial": "REVIEW_REQUIRED"}
        if stage == "preview":
            options = {}
            if "language" in inputs:
                options = {"language": inputs["language"],
                           "localization": json.loads(_relative(root, inputs["localization"]).read_text(encoding="utf-8"))}
            result = documentary.preview(workspace, _relative(root, inputs["review"]), **options)
            return {"preview_project": str(result), "editorial": "STILLS_REVIEW_REQUIRED"}
        if not approve_stills:
            raise ValueError("Explicit --approve-stills required")
        videos = documentary.finish(workspace, approved=True)
        return {"videos": [_media_gate(Path(v), kind) for v in videos],
                "editorial": "REVIEW_REQUIRED", "upload": "DISABLED"}
    from src.production_v2.config import V2Config
    from src.production_v2.pipeline import dossier_from_dict, run_pipeline
    cfg = V2Config.from_env()
    cfg.assert_safe()
    cfg.output_dir = root / "v2_runs"
    if cfg.upload_enabled:
        raise ValueError("Studio controller cannot run with PV2_UPLOAD enabled")
    dossier = _object(json.loads(_relative(root, inputs["dossier"]).read_text(encoding="utf-8")))
    data = dossier_from_dict(dossier)
    if data.content_type != kind:
        raise ValueError("Dossier content type mismatch")
    report = run_pipeline(kind, data.topic, data, cfg)
    decision = report.get("quality")
    if report.get("video_ready") is not True:
        raise RuntimeError("Production V2 did not produce a ready video")
    if not isinstance(decision, dict) or decision.get("upload_eligibility") != "PASS":
        raise RuntimeError("Production V2 failed one or more quality gates")
    return {"run_dir": report.get("artifact_dir"), "quality": report.get("quality"),
            "editorial": "REVIEW_REQUIRED", "upload": "DISABLED"}


def _failure_record(exc, *, mode, content_type, root, state):
    # Structured failure diagnostics (mission §4.6). No secrets/tracebacks.
    import subprocess as _subprocess
    # Never persist raw exception text: it may contain secrets/tokens/PII.
    msg = type(exc).__name__
    is_timeout = isinstance(exc, (TimeoutError, getattr(_subprocess, "TimeoutExpired", TimeoutError)))
    is_dep = isinstance(exc, (FileNotFoundError, ImportError, ModuleNotFoundError))
    is_validation = isinstance(exc, (ValueError,))
    if is_timeout:
        category = "timeout"
    elif is_dep:
        category = "dependency"
    elif is_validation:
        category = "validation"
    else:
        category = "runtime"
    recoverable = isinstance(exc, (OSError, _subprocess.SubprocessError, RuntimeError, TimeoutError))
    suggestion = {
        "timeout": "Increase bounded timeout or split work into smaller scenes/steps; retry from last checkpoint.",
        "dependency": "Install missing dependency/renderer and re-run; check environment diagnostics.",
        "validation": "Fix the input specification or source artifact and re-run.",
        "runtime": "Inspect sanitized logs and last checkpoint; re-run to retry recoverable steps.",
    }.get(category, "Inspect logs and retry.")
    checkpoint = None
    state_path = Path(state)
    if state_path.is_file():
        try:
            prev = json.loads(state_path.read_text(encoding="utf-8"))
            checkpoint = prev.get("status")
        except Exception:
            checkpoint = "unreadable"
    return {
        "stage": mode,
        "error_category": category,
        "component": mode,
        "content_type": content_type,
        "message": msg,
        "retry_count": 0,
        "recoverable": bool(recoverable),
        "last_checkpoint_state": checkpoint,
        "suggested_action": suggestion,
    }


def run(spec_path, *, approve_stills=False):
    root, job, mode, digest = load_job(spec_path)
    marker = root / ".studio-run.lock"
    # Distinct immutable Docuframe stages use separate checkpoints. A single
    # SHA-bound state file would otherwise reject the necessary preview and
    # finish specifications after an earlier research step.
    stage = job["inputs"].get("stage") if mode == "docuframe" else None
    state = root / (f"studio_state.{stage}.json" if stage else "studio_state.json")
    from filelock import FileLock, Timeout
    # Kernel-backed file ownership is released when a process crashes. The
    # lock file itself can remain; unlinking it risks two processes locking
    # different inodes under the same name.
    lock = FileLock(str(marker), timeout=0)
    try:
        lock.acquire(timeout=0)
    except Timeout as exc:
        raise RuntimeError("Project has another running build") from exc
    try:
        if state.is_file():
            previous = _object(json.loads(state.read_text(encoding="utf-8")))
            if previous.get("job_sha256") != digest:
                raise ValueError("A different job specification already owns this workspace")
            if previous.get("status") in ("REVIEW_REQUIRED", "STILLS_REVIEW_REQUIRED") and mode == "docuframe":
                return previous["result"]
            if previous.get("status") == "REVIEW_REQUIRED" and mode == "original_shorts":
                from src.studio_original_shorts import verify_review
                return verify_review(root, job["content_type"], previous["result"])
            if previous.get("status") == "REVIEW_REQUIRED" and mode == "code_video":
                final = root / "final.mp4"
                if final.is_file():
                    return _media_gate(final, job["content_type"])
        _save_json(state, {"version": 1, "job_sha256": digest, "mode": mode,
                           "status": "IN_PROGRESS"})
        try:
            result = _dispatch(root, job, mode, approve_stills=approve_stills)
            if load_job(spec_path)[3] != digest:
                raise RuntimeError("Production inputs changed during rendering")
        except Exception as exc:
            _save_json(state, {
                "version": 1, "job_sha256": digest, "mode": mode,
                "status": "FAILED", "error_type": type(exc).__name__,
                "failure": _failure_record(exc, mode=mode, content_type=job["content_type"], root=root, state=state),
            })
            raise
        _save_json(state, {"version": 1, "job_sha256": digest, "mode": mode,
                           "status": result["editorial"], "result": result})
        return result
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# Unified production request path (schema v2, mission §5.1-§5.6)
# ---------------------------------------------------------------------------

def _read_spec_json(spec_path):
    spec_path = Path(spec_path).resolve(strict=True)
    if spec_path.stat().st_size > 65536:
        raise ValueError("Specification too large")
    return spec_path, _object(json.loads(spec_path.read_bytes()))


def is_v2_request(data) -> bool:
    return isinstance(data, dict) and data.get("schema_version") == 2


def load_production_request(spec_path):
    """Load a v2 production request (or migrate a v1 job spec) and plan it.

    Returns ``(root, request, plan)``.  Never executes a pipeline.
    """
    from src.studio_modes import resolve_plan
    from src.studio_request import migrate_v1_job, validate_request
    spec_path, data = _read_spec_json(spec_path)
    root = spec_path.parent
    if is_v2_request(data):
        request = validate_request(data)
    elif data.get("version") == 1:
        request = migrate_v1_job(data)
    else:
        raise ValueError("Unsupported specification schema; expected v1 job or v2 production request")
    return root, request, resolve_plan(request)


def request_to_job(request, plan) -> dict:
    """Convert a planned v2 request into the v1 job spec the engines accept."""
    if plan["engine"] == "original_shorts":
        # The Shorts engine accepts exactly these two options; narration
        # preferences come from the request, never from free-form options.
        options = {"language": request.language,
                   "voice_gender": request.narration.get("voice_gender", "male")}
    else:
        options = dict(request.options)
    return {"version": 1, "mode": plan["engine"], "content_type": plan["content_type"],
            "inputs": dict(request.inputs), "options": options}


def run_request(spec_path, *, approve_stills=False):
    """Execute a v2 production request through the existing safe machinery.

    The request is planned first; a non-invocable plan is refused.  The
    derived v1 job spec is written next to the request and executed with
    :func:`run`, so locks, input fingerprints, checkpoints and media gates
    behave exactly as for v1 specs.  A stage manifest is written afterwards.
    """
    root, request, plan = load_production_request(spec_path)
    if not plan["invocable"]:
        raise ValueError("Production plan is not invocable: " + "; ".join(plan["issues"]))
    if request.publishing_policy not in ("review_only", "private_after_review"):
        raise ValueError("Publishing policy is not permitted by the controller")
    job = request_to_job(request, plan)
    derived = root / "studio_job.json"
    _save_json(derived, job)
    request_digest = hashlib.sha256(Path(spec_path).read_bytes()).hexdigest()
    result = run(derived, approve_stills=approve_stills)
    if hashlib.sha256(Path(spec_path).read_bytes()).hexdigest() != request_digest:
        raise RuntimeError("Production request changed during rendering")
    _write_stage_manifest(root, request, plan, result,
                          [str(spec_path), str(derived)])
    return result


def _stage_manifest(request, plan, result, intake_artifacts=None) -> dict:
    """Unified per-stage artifact manifest (mission §5.4).

    Stages an engine does not implement are reported honestly as delegated
    or not_applicable instead of being silently marked done.
    """
    from src.studio_modes import STAGES
    engine = plan["engine"]
    done = {"intake"}
    delegated: set[str] = set()
    not_applicable: set[str] = set()
    artifacts: dict[str, list[str]] = {"intake": list(intake_artifacts or [])}

    if engine == "code_video":
        done.update({"narration", "scene_generation", "scene_verification",
                     "editing", "quality_assurance", "packaging"})
        delegated.update({"research", "evidence_verification", "editorial_planning",
                          "scriptwriting", "storyboarding", "visual_planning",
                          "renderer_selection", "timing_alignment", "audio_mixing"})
        video = Path(result["path"]) if result.get("path") else None
        build_dir = video.parent if video else Path()
        artifacts["scene_generation"] = [str(video)] if video else []
        if build_dir.joinpath("scene_cache").is_dir():
            artifacts["scene_generation"].append(str(build_dir / "scene_cache"))
        artifacts["quality_assurance"] = [result.get("quality_report", "")]
        if video and build_dir.joinpath("captions.srt").is_file():
            done.add("subtitles")
            artifacts["subtitles"] = [str(build_dir / "captions.srt")]
        else:
            not_applicable.add("subtitles")
    elif engine == "production_v2":
        run_dir = result.get("run_dir", "")
        done.update({"research", "scriptwriting", "narration", "visual_planning",
                     "scene_generation", "editing", "audio_mixing", "subtitles",
                     "quality_assurance", "packaging"})
        delegated.update({"evidence_verification", "editorial_planning",
                          "storyboarding", "timing_alignment", "renderer_selection",
                          "scene_verification"})
        artifacts["packaging"] = [run_dir] if run_dir else []
    elif engine == "docuframe":
        done.update({"research", "packaging"})
        delegated.update({"evidence_verification", "editorial_planning",
                          "scriptwriting", "storyboarding", "narration",
                          "timing_alignment", "visual_planning", "renderer_selection",
                          "scene_generation", "scene_verification", "editing",
                          "audio_mixing", "subtitles", "quality_assurance"})
        artifacts["research"] = [result.get("research_packet", "")]
    elif engine == "original_shorts":
        done.update({"packaging"})
        delegated.update({"research", "evidence_verification", "editorial_planning",
                          "scriptwriting", "storyboarding", "narration",
                          "timing_alignment", "visual_planning", "renderer_selection",
                          "scene_generation", "scene_verification", "editing",
                          "audio_mixing", "subtitles", "quality_assurance"})
        artifacts["packaging"] = [result.get("path", "")]
    else:
        delegated.update(STAGES)

    stages = {}
    for stage in STAGES:
        if stage in done:
            status = "done"
        elif stage in delegated:
            status = "delegated"
        elif stage in not_applicable:
            status = "not_applicable"
        elif stage == "repair":
            status = "not_required"
        elif stage == "approval":
            status = "review_required"
        elif stage == "publishing":
            status = "disabled"
        else:
            status = "not_applicable"
        stages[stage] = {"status": status, "artifacts": artifacts.get(stage, [])}
    return {
        "schema_version": 1,
        "topic": request.topic,
        "production_mode": plan["production_mode"],
        "engine": engine,
        "content_type": plan["content_type"],
        "language": request.language,
        "aspect_ratio": request.aspect_ratio,
        "target_duration_seconds": request.target_duration_seconds,
        "stages": stages,
        "publishing_policy": request.publishing_policy,
        "upload": "DISABLED",
    }


def _write_stage_manifest(root, request, plan, result, intake_artifacts=None):
    manifest = _stage_manifest(request, plan, result, intake_artifacts)
    _save_json(Path(root) / "studio_stages.json", manifest)
    return manifest


def diagnostics() -> dict:
    """Environment, renderer and contract diagnostics (mission §5.6)."""
    import shutil
    import sys
    from src.studio_contracts import contract_versions
    from src.studio_modes import PRODUCTION_MODES
    from src.studio_renderers import probe_renderers
    checks = [
        {"name": "python", "status": "PASS", "detail": sys.version.split()[0]},
        {"name": "ffmpeg", "status": "PASS" if shutil.which("ffmpeg") else "FAIL",
         "detail": shutil.which("ffmpeg") or "ffmpeg not found on PATH"},
        {"name": "ffprobe", "status": "PASS" if shutil.which("ffprobe") else "FAIL",
         "detail": shutil.which("ffprobe") or "ffprobe not found on PATH"},
    ]
    renderers = probe_renderers()
    return {
        "checks": checks,
        "renderers": renderers,
        "renderer_summary": {r["renderer"]: r["available"] for r in renderers},
        "production_modes": {mode_id: mode.as_dict() for mode_id, mode in PRODUCTION_MODES.items()},
        "contract_versions": contract_versions(),
        "controller_engines": sorted(ALLOWED_MODES - {"auto"}),
    }


def _find_review_package(directory: Path) -> Path | None:
    """Locate the shared review package (production_manifest.json) for a build."""
    candidates = [directory, directory / "shared_review_package"]
    candidates.extend(sorted(directory.glob("*/shared_review_package")))
    candidates.extend(sorted(directory.glob("*")))
    for candidate in candidates:
        if candidate.is_dir() and (candidate / "production_manifest.json").is_file():
            return candidate
    return None


def build_package(directory) -> dict:
    """Assemble a review publishing package manifest from a build directory.

    The package records the shared review package when one exists so
    :func:`verify_approval` can bind approval to the established human
    review contract instead of trusting a status field.
    """
    from src.studio_contracts import validate_contract
    directory = Path(directory)
    video = directory / "final.mp4"
    if not video.is_file():
        raise ValueError("Package directory must contain final.mp4")
    review = _find_review_package(directory)
    package = {
        "schema_version": 1,
        "video_path": str(video),
        "privacy": "private",
        "approval": {"status": "REVIEW_REQUIRED"},
        "review_package": str(review) if review else "",
        "captions_path": str(directory / "captions.srt") if (directory / "captions.srt").is_file() else "",
        "quality_report_path": str(directory / (video.stem + ".studio_quality.json"))
        if (directory / (video.stem + ".studio_quality.json")).is_file() else "",
    }
    violations = validate_contract("publishing_package", package)
    if violations:
        raise ValueError("Publishing package failed contract validation: " + "; ".join(violations))
    return package


def verify_approval(package_path) -> dict:
    """Verify a publishing package against the established review contract.

    Never uploads.  A bare ``approval.status`` field is never sufficient:
    approval must be re-evaluated with ``core.review_contract`` against the
    bound shared review package (manifest, human decisions, QA, video hash).
    """
    from src.studio_contracts import validate_contract
    from core import review_contract
    package_path = Path(package_path)
    package = json.loads(package_path.read_text(encoding="utf-8"))
    violations = validate_contract("publishing_package", package)
    if violations:
        raise ValueError("Publishing package failed contract validation: " + "; ".join(violations))
    if package["privacy"] not in ("private", "unlisted"):
        raise ValueError("Publishing package must be private or unlisted")
    review_dir = package.get("review_package") or ""
    if not review_dir:
        raise ValueError(
            "Publishing package has no bound review package; approval cannot be verified")
    report = review_contract.evaluate_release(review_dir)
    if not report.get("allowed"):
        blocking = "; ".join(report.get("blocking", [])[:4]) or "review incomplete"
        raise ValueError(f"Publishing package is not approved: {blocking}")
    if package["approval"]["status"] != "APPROVED":
        raise ValueError("Publishing package is not marked approved")
    if not Path(package["video_path"]).is_file():
        raise ValueError("Packaged video is missing")
    return {"approved": True, "privacy": package["privacy"],
            "video_path": package["video_path"],
            "reviewer": report.get("reviewer"),
            "job_id": report.get("job_id"),
            "video_sha256": report.get("video_sha256"),
            "upload": "DISABLED"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "run", "resume", "status", "diagnostics",
                                            "plan", "validate", "quality", "package",
                                            "approval-verify"))
    parser.add_argument("spec", nargs="?", type=Path)
    parser.add_argument("--approve-stills", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "diagnostics":
        print(json.dumps(diagnostics(), ensure_ascii=False, indent=2))
        return
    if args.spec is None:
        parser.error("a specification path is required for this command")
    if args.command == "quality":
        from src.studio_quality import inspect
        media = Path(args.spec)
        if not media.is_file():
            raise ValueError("Media file missing")
        info = probe_streams(media)
        content_type = "documentary" if info["width"] > info["height"] else "physics_short"
        report_file = media.parent / (media.stem + ".studio_quality.json")
        result = inspect(media, content_type, report_file=report_file)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.command == "package":
        print(json.dumps(build_package(args.spec), ensure_ascii=False, indent=2))
        return
    if args.command == "approval-verify":
        print(json.dumps(verify_approval(args.spec), ensure_ascii=False, indent=2))
        return
    if args.command == "validate":
        from src.studio_contracts import validate_contract
        _path, data = _read_spec_json(args.spec)
        if is_v2_request(data):
            violations = validate_contract("production_request", data)
            if not violations:
                from src.studio_request import validate_request
                validate_request(data)
        elif data.get("version") == 1:
            violations = []
            load_job(args.spec)
        else:
            raise ValueError("Unsupported specification schema")
        print(json.dumps({"valid": not violations, "violations": violations},
                         ensure_ascii=False, indent=2))
        return
    if args.command == "plan":
        _root, request, plan = load_production_request(args.spec)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return
    _spec_path, data = _read_spec_json(args.spec)
    if is_v2_request(data):
        if args.command == "check":
            _root, request, plan = load_production_request(args.spec)
            result = {"mode": plan["engine"], "content_type": plan["content_type"],
                      "production_mode": plan["production_mode"], "valid": plan["invocable"],
                      "issues": plan["issues"]}
        elif args.command == "status":
            root = Path(args.spec).resolve().parent
            states = sorted(root.glob("studio_state*.json"))
            result = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in states} if states else {"status": "NOT_STARTED"}
        else:  # run / resume share the checkpointed execution path
            result = run_request(args.spec, approve_stills=args.approve_stills)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    root, job, mode, digest = load_job(args.spec)
    if args.command == "check":
        result = {"mode": mode, "content_type": job["content_type"], "valid": True}
    elif args.command == "status":
        states = sorted(root.glob("studio_state*.json"))
        result = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in states} if states else {"status": "NOT_STARTED"}
    else:
        result = run(args.spec, approve_stills=args.approve_stills)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
