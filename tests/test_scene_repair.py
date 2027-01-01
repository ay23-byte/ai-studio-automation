"""Fault-injection tests for the scene-level recovery engine (Mission 06).

Every test injects a *real* defect — a genuinely mis-mastered file, a genuinely truncated container, a
genuinely out-of-range caption cue, a genuinely interrupted render — and then asks whether the engine
repaired the right thing, preserved the wrong things, and told the truth about both. The failure mode
this suite is written against is a recovery system that reports success: so several tests assert the
*opposite*, that a repair which did not happen is reported as not having happened.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import scene_repair as sr
from src.scene_repair import (APPLIED, DEFECT_CLASSES, NOOP, REFUSED, REPLAYED, RepairContext,
                              RepairOutcome, STRATEGIES, Checkpoint, assert_publish_once, claim_repair,
                              classify, downstream, load_history, max_attempts, repair_package,
                              release_repair, resume_chapter_render, stage_checkpoint)
from tests.review_package_fixture import have_ffmpeg

requires_media = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg is required for artifact tests")

SCENES = [
    {"scene_id": "scene-1", "narration": "The satellite completed its first orbit over the southern array.",
     "start_seconds": 0.0, "end_seconds": 2.0,
     "assets": [{"asset_id": "a1", "path": "assets/a1.jpg", "sha256": "a" * 64,
                 "provenance": {"origin": "nasa"}, "rights": {"status": "ok"}}]},
    {"scene_id": "scene-2", "narration": "Ground stations confirmed the downlink within tolerance.",
     "start_seconds": 2.0, "end_seconds": 4.0,
     "assets": [{"asset_id": "a2", "path": "assets/a2.jpg", "sha256": "b" * 64,
                 "provenance": {"origin": "esa"}, "rights": {"status": "ok"}}]},
    {"scene_id": "scene-3", "narration": "Engineers uploaded corrections before the second pass.",
     "start_seconds": 4.0, "end_seconds": 6.0,
     "assets": [{"asset_id": "a3", "path": "assets/a3.jpg", "sha256": "c" * 64,
                 "provenance": {"origin": "jaxa"}, "rights": {"status": "ok"}}]},
    {"scene_id": "scene-4", "narration": "The mission team declared the experiment a success.",
     "start_seconds": 6.0, "end_seconds": 8.0,
     "assets": [{"asset_id": "a4", "path": "assets/a4.jpg", "sha256": "d" * 64,
                 "provenance": {"origin": "csa"}, "rights": {"status": "ok"}}]},
]


# ----------------------------------------------------------------------------------------------
# fixtures and helpers
# ----------------------------------------------------------------------------------------------

def render(path: Path, *, seconds: int = 4, audio_filter: str | None = None, size: str = "640x360",
           silent: bool = False, video: str = "testsrc2", extra: tuple[str, ...] = ()) -> Path:
    from core.ffmpeg_utils import ffmpeg_bin
    audio = ("anullsrc=r=48000:cl=mono" if silent else "sine=frequency=440:sample_rate=48000")
    command = [ffmpeg_bin(), "-loglevel", "error", "-y",
               "-f", "lavfi", "-i", f"{video}=size={size}:rate=30:duration={seconds}",
               "-f", "lavfi", "-i", f"{audio}:duration={seconds}"]
    if audio_filter:
        command += ["-af", audio_filter]
    command += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                "-shortest", *extra, str(path)]
    subprocess.run(command, check=True, capture_output=True, timeout=600)
    return path


def qa_report(*findings: dict) -> dict:
    return {"status": "FAIL", "blocking_failures": list(findings), "gates": {}, "warnings": [],
            "unverified": []}


def finding(gate: str, message: str, *, scene_id: str | None = None, t_start: float | None = None,
            evidence: tuple[str, ...] = (), measured: dict | None = None) -> dict:
    return {"gate": gate, "message": message, "severity": "CRITICAL", "scene_id": scene_id,
            "t_start": t_start, "evidence": list(evidence), "measured": measured or {}}


@pytest.fixture
def package(tmp_path: Path) -> Path:
    root = tmp_path / "job_1"
    root.mkdir()
    return root


def context(package: Path, *, video: Path | None = None, scenes=None, providers=None, plan=None,
            manifest=None, dry_run: bool = False) -> RepairContext:
    return RepairContext(package_dir=package, video=video, scenes=list(SCENES if scenes is None else scenes),
                         manifest=dict(manifest or {}), build_dir=package, providers=dict(providers or {}),
                         plan=dict(plan or {}), dry_run=dry_run)


def defect_of(class_id: str, *, scene_id: str | None = None, message: str = "injected",
              measured: dict | None = None) -> sr.Defect:
    """A single classified defect, for exercising one strategy in isolation."""
    return sr.Defect(class_id=class_id, gate=DEFECT_CLASSES[class_id].stage, message=message,
                     scene_id=scene_id, measured=dict(measured or {}))


# ----------------------------------------------------------------------------------------------
# 1. the defect taxonomy (requirement 1)
# ----------------------------------------------------------------------------------------------

REQUIRED_CLASSES = ("research_failure", "unsupported_claim", "script_defect", "narration_defect",
                    "pronunciation_error", "speaker_inconsistency", "audio_mastering",
                    "missing_visual_asset", "animation_failure", "rendering_failure", "sync_defect",
                    "subtitle_error", "transition_failure", "resource_exhaustion",
                    "provider_unavailable", "publishing_failure")


@pytest.mark.parametrize("class_id", REQUIRED_CLASSES)
def test_required_defect_class_exists_and_is_routable(class_id: str) -> None:
    spec = DEFECT_CLASSES[class_id]
    assert spec.stage in sr.STAGES, f"{class_id} points at a stage outside the production graph"
    assert spec.root_cause.strip(), f"{class_id} has no root-cause statement"
    if spec.recoverable:
        assert spec.strategy in STRATEGIES, f"{class_id} is recoverable but has no strategy"


def test_taxonomy_separates_recoverable_from_permanent() -> None:
    permanent = {key for key, spec in DEFECT_CLASSES.items() if not spec.recoverable}
    assert "publishing_failure" in permanent, "a release block must never be blindly retried"
    assert "unclassified_critical" in permanent, "an unknown defect must not be silently 'repaired'"
    assert {"rendering_failure", "audio_mastering", "subtitle_error"} <= {
        key for key, spec in DEFECT_CLASSES.items() if spec.recoverable}


def test_strategies_cover_every_required_repair_action() -> None:
    required = {"repair_claims", "rewrite_script_segment", "regenerate_narration_phrase",
                "replace_visual_asset", "regenerate_animation", "repair_scene_timing",
                "repair_subtitle_timing", "renorm_mix", "rerender_scenes"}
    assert required <= set(STRATEGIES), f"missing targeted strategies: {sorted(required - set(STRATEGIES))}"


def test_stage_graph_is_dependency_aware() -> None:
    """A script change cannot leave narration, captions, mix or the technical verdict standing."""
    from_script = downstream({"script"})
    assert {"narration", "visuals", "animation", "captions", "assembly", "mix", "technical", "publish"} <= from_script
    assert "script" not in from_script and "research" not in from_script
    assert downstream({"mix"}) == {"technical", "publish"}, "a mix fix must not invalidate the picture"
    assert downstream({"publish"}) == set(), "nothing depends on publishing"


# ----------------------------------------------------------------------------------------------
# 2. classification of real QA output (requirements 1, 13, 15)
# ----------------------------------------------------------------------------------------------

@requires_media
def test_silent_artifact_classifies_as_audio_mastering(tmp_path: Path) -> None:
    from src.final_video_qa import validate
    video = render(tmp_path / "silent.mp4", silent=True)
    report = validate(video, scenes=SCENES, claims={"language": "english", "scenes": SCENES},
                      evidence_dir=tmp_path / "qa")
    defects = classify(report)
    assert any(defect.class_id == "audio_mastering" for defect in defects), defects
    matched = [defect for defect in defects if defect.class_id == "audio_mastering"][0]
    assert matched.spec.recoverable and matched.spec.strategy == "renorm_mix"


@requires_media
def test_truncated_artifact_classifies_as_rendering_failure(tmp_path: Path) -> None:
    from src.final_video_qa import validate
    video = render(tmp_path / "good.mp4")
    broken = tmp_path / "truncated.mp4"
    raw = video.read_bytes()
    broken.write_bytes(raw[: int(len(raw) * 0.45)])
    defects = classify(validate(broken, scenes=SCENES, claims={"language": "english", "scenes": SCENES},
                                evidence_dir=tmp_path / "qa"))
    assert defects
    assert "rendering_failure" in [defect.class_id for defect in defects]
    # The gates that decode pixels and samples genuinely cannot run on half a file, so the honest
    # report carries those as verification gaps next to the measured container failure.
    assert {defect.class_id for defect in defects} <= {"rendering_failure", "verification_gap"}


@requires_media
def test_all_black_artifact_classifies_as_animation_failure(tmp_path: Path) -> None:
    from src.final_video_qa import validate
    video = render(tmp_path / "black.mp4", video="color", size="640x360",
                   extra=("-g", "1", "-b:v", "4M"))
    defects = [defect.class_id for defect in
               classify(validate(video, scenes=SCENES, claims={"language": "english", "scenes": SCENES},
                                 evidence_dir=tmp_path / "qa"))]
    assert "animation_failure" in defects


def test_one_root_cause_reported_by_two_gates_becomes_one_defect() -> None:
    """'no audio stream' comes from the container probe and the mixer; two repairs for one cause is waste."""
    report = qa_report(finding("technical_container", "no audio stream: narration is absent from the file"),
                       finding("audio_mix", "no audio stream to measure"))
    defects = classify(report)
    assert len(defects) == 1, defects
    assert defects[0].class_id == "rendering_failure"
    assert set(defects[0].as_dict()["gates"]) == {"technical_container", "audio_mix"}


@pytest.mark.parametrize("error,class_id", [
    ("ConnectionError: 429 Too Many Requests from provider", "provider_unavailable"),
    ("MemoryError: cannot allocate buffer", "resource_exhaustion"),
    ("OSError: [Errno 28] No space left on device", "resource_exhaustion"),
    ("VoiceProviderUnavailable: chatterbox unreachable", "provider_unavailable"),
    ("ReleaseBlocked: Upload blocked: human review required", "publishing_failure"),
    ("DuplicateUpload: this artifact is already linked", "publishing_failure"),
    ("FFmpegError: moov atom not found", "rendering_failure"),
    ("RuntimeError: scene s3 has no asset file", "missing_visual_asset"),
    ("RuntimeError: quality gate failed: integrated loudness -31.0 LUFS is 15.0 dB from the target",
     "audio_mastering"),
    ("FFmpegUnavailable: ffmpeg is not installed on this runner", "tool_unavailable"),
    ("AssertionError: unsupported claim CL-9 cites unknown source", "unsupported_claim"),
])
def test_build_errors_classify_into_their_defect_family(error: str, class_id: str) -> None:
    assert classify(build_error=error)[0].class_id == class_id


def test_unrecognised_build_error_is_permanent_not_guessed() -> None:
    """Mapping an unknown failure onto a repair we happen to have would 'fix' the wrong thing."""
    defect = classify(build_error="SomethingUnexplained: nobody knows what happened")[0]
    assert defect.class_id == "unclassified_critical"
    assert defect.spec.recoverable is False


def test_unclassified_critical_finding_is_reported_not_dropped() -> None:
    defects = classify(qa_report(finding("brand_new_gate", "an entirely novel failure nobody mapped")))
    assert len(defects) == 1
    assert defects[0].class_id == "unclassified_critical"
    assert defects[0].status == "permanent"


# ----------------------------------------------------------------------------------------------
# 3. targeted repair on real artifacts (requirements 2, 4, 6, 14)
# ----------------------------------------------------------------------------------------------

@requires_media
def test_mastering_defect_is_repaired_in_place_and_revalidated(tmp_path: Path) -> None:
    """The full loop: measure, repair, re-measure independently, then decide."""
    from src.final_video_qa import _sha256, validate
    package = tmp_path / "job_5"
    package.mkdir()
    video = render(package / "final.mp4", audio_filter="loudnorm=I=-30:TP=-2")
    expected = {"target_lufs": -16.0, "target_lufs_declared": True}

    def revalidate():
        return validate(video, scenes=SCENES, claims={"language": "english", "scenes": SCENES},
                        expected=expected, manifest={"video": {"sha256": _sha256(video), "file": video.name}},
                        evidence_dir=package / "qa")

    before = revalidate()
    assert before["status"] == "FAIL" and len(before["blocking_failures"]) == 1
    before_sha, before_probe = _sha256(video), _probe(video)

    report = repair_package(package, video=video, qa_report=before, revalidate=revalidate,
                           plan=expected, limit=2)
    assert report["counts"]["repaired"] == 1, report["remaining_blockers"]
    assert report["revalidated"] is True
    assert report["publish_allowed"] is True, "a fully repaired artifact must be publishable"
    assert report["video_changed_bytes"] is True, "the shipped file must actually change"
    assert report["artifacts_replaced"], "the repair must record what it put where"
    after = revalidate()
    assert after["status"] != "FAIL" and not after["blocking_failures"]
    # A mastering repair must not touch the picture: geometry and frame count are asserted unchanged.
    after_probe = _probe(video)
    assert (after_probe["width"], after_probe["height"], after_probe["duration"]) == \
           (before_probe["width"], before_probe["height"], before_probe["duration"])
    assert after_probe["video_codec"] == before_probe["video_codec"]
    assert (package / "repair" / "backup" / "final.mp4.pre-repair").is_file(), \
        "superseded bytes must be recoverable"


@requires_media
def test_mastering_repairs_delivery_even_with_voice_mix_sidecar(package: Path) -> None:
    """A repair of the voice stem alone leaves the actual MP4 defective."""
    from core.audio_quality import inspect_audio
    from core.ffmpeg_utils import ffmpeg_bin

    video = render(package / "final.mp4", audio_filter="loudnorm=I=-30:TP=-2")
    stem = package / "voice_mix.wav"
    subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=4", str(stem)],
                   check=True, capture_output=True, timeout=60)
    stem_hash = sr._sha(stem)
    def picture_digest():
        return subprocess.check_output([ffmpeg_bin(), "-v", "error", "-i", str(video),
                                        "-map", "0:v:0", "-c", "copy", "-f", "hash", "-"],
                                       text=True, timeout=60)
    before = picture_digest()
    ctx = context(package, video=video, plan={"target_lufs": -16.0})
    outcome = STRATEGIES["renorm_mix"](defect_of("audio_mastering"), ctx)
    assert outcome.applied, outcome.detail
    assert sr._sha(stem) == stem_hash
    assert picture_digest() == before
    metrics = inspect_audio(video, target_lufs=-16.0)["metrics"]
    assert abs(metrics["integrated_lufs"] + 16) <= 2
    assert metrics["true_peak_dbfs"] <= -1.0
    assert metrics["clipped_samples"] == 0
    assert (package / "repair" / "backup" / "final.mp4.pre-repair").is_file()


def _probe(path: Path) -> dict:
    from core.ffmpeg_utils import ffprobe_bin
    out = subprocess.run([ffprobe_bin(), "-v", "error", "-select_streams", "v:0",
                          "-show_entries", "stream=width,height,codec_name:format=duration",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    payload = json.loads(out)
    stream = payload["streams"][0]
    return {"width": int(stream["width"]), "height": int(stream["height"]),
            "video_codec": stream["codec_name"], "duration": round(float(payload["format"]["duration"]), 2)}


@requires_media
def test_no_revalidate_callable_means_no_claim_of_repair(tmp_path: Path) -> None:
    """Without an independent re-measurement the engine may not assert that it fixed anything."""
    from src.final_video_qa import validate
    package = tmp_path / "job_6"
    package.mkdir()
    video = render(package / "final.mp4", audio_filter="loudnorm=I=-30:TP=-2")
    report = repair_package(package, video=video, limit=1,
                            qa_report=validate(video, scenes=SCENES,
                                               claims={"language": "english", "scenes": SCENES},
                                               expected={"target_lufs": -16.0, "target_lufs_declared": True},
                                               evidence_dir=package / "qa"),
                            plan={"target_lufs": -16.0})
    assert report["revalidated"] is False
    assert report["publish_allowed"] is False, "an unverified repair must not unlock publishing"


def test_strategy_that_changes_nothing_is_a_noop_not_a_fix(package: Path) -> None:
    """A strategy reporting 'applied' while writing no artifact is exactly how defects get hidden."""
    def lying(defect, ctx):
        return RepairOutcome(APPLIED, "pretended to fix it")

    original = STRATEGIES["renorm_mix"]
    STRATEGIES["renorm_mix"] = lying
    try:
        report = repair_package(package, video=None, limit=2,
                                qa_report=qa_report(finding("audio_mix", "no audible content in the mix")))
    finally:
        STRATEGIES["renorm_mix"] = original
    assert report["counts"]["repaired"] == 0
    assert report["actions"][0]["outcome"]["status"] == NOOP
    assert report["publish_allowed"] is False


@requires_media
def test_only_the_defective_segment_cache_is_invalidated(package: Path) -> None:
    """Requirement 4: unaffected scenes survive byte-for-byte; only the faulty one is rebuilt."""
    for index in range(4):                      # four rendered segments, as the cache would leave them
        render(package / f"lseg{index}.mp4", seconds=1, size="320x240")
        (package / f"lseg{index}.key").write_text(json.dumps({"schema": 2, "marker": index}), encoding="utf-8")
    keys_before = {index: sr._sha(package / f"lseg{index}.key") for index in range(4)}
    segs_before = {index: sr._sha(package / f"lseg{index}.mp4") for index in range(4)}
    calls: list[int] = []

    def rebuild(*, position: int, scene, build_dir, plan):
        calls.append(position)
        out = Path(build_dir) / f"lseg{position}.mp4"
        out.write_bytes(out.read_bytes() + b"rebuilt")
        Path(build_dir, f"lseg{position}.key").write_text(json.dumps({"schema": 2, "marker": position,
                                                                    "rebuilt": True}), encoding="utf-8")
        return out

    clean = qa_report()
    report = repair_package(package, video=None, limit=2, providers={"render_segment": rebuild},
                            scenes=SCENES, revalidate=lambda: clean,
                            qa_report=qa_report(finding("visual_scenes", "FFmpeg failed to render this scene",
                                                        scene_id="scene-2")))
    assert report["counts"]["repaired"] == 1, report["remaining_blockers"]
    assert calls == [1], f"expected exactly one scene rebuild, got {calls}"
    assert not (package / "lseg1.key").exists() or sr._sha(package / "lseg1.key") != keys_before[1]
    for index in (0, 2, 3):
        assert sr._sha(package / f"lseg{index}.key") == keys_before[index], f"segment {index} was touched"
        assert sr._sha(package / f"lseg{index}.mp4") == segs_before[index], f"segment {index} was rebuilt"
    receipt = json.loads((package / "repair" / "segment_renders.json").read_text(encoding="utf-8"))
    assert len(receipt) == 1 and receipt[0]["scene_index"] == 1 and receipt[0]["sha256"]


def test_applied_but_unmeasured_repair_is_not_reported_as_repaired(package: Path) -> None:
    """Re-rendering a scene without re-running QA proves nothing, so the engine must not claim it."""
    def rebuild(*, position: int, scene, build_dir, plan):
        return package / f"lseg{position}.mp4"

    for index in range(2):
        (package / f"lseg{index}.mp4").write_bytes(b"segment")
        (package / f"lseg{index}.key").write_text("k", encoding="utf-8")
    report = repair_package(package, video=None, limit=1, providers={"render_segment": rebuild}, scenes=SCENES,
                            qa_report=qa_report(finding("visual_scenes", "FFmpeg failed to render this scene",
                                                        scene_id="scene-1")))
    assert report["revalidated"] is False
    assert report["counts"]["repaired"] == 0
    assert report["publish_allowed"] is False


def test_unknown_scene_invalidates_every_segment(package: Path) -> None:
    """Fail-safe: when the defective scene cannot be identified, no segment may be trusted."""
    for index in range(3):
        (package / f"lseg{index}.mp4").write_bytes(b"segment" * (index + 1))
        (package / f"lseg{index}.key").write_text("k", encoding="utf-8")
    calls: list[int] = []

    def rebuild(*, position: int, scene, build_dir, plan):
        calls.append(position)
        return Path(build_dir) / f"lseg{position}.mp4"

    repair_package(package, video=None, limit=1, providers={"render_segment": rebuild}, scenes=SCENES,
                   qa_report=qa_report(finding("technical_container", "the output file is corrupted or truncated")))
    assert calls == [0, 1, 2, 3], calls


def test_asset_substitution_refuses_an_unattributable_candidate(package: Path) -> None:
    """Requirement 14: never clear a gate by swapping in a visual nobody can account for."""
    stray = package / "stray.jpg"
    stray.write_bytes(b"jpeg-bytes")
    ctx = context(package, providers={"asset_candidates": [{"path": str(stray)}]})
    outcome = STRATEGIES["replace_visual_asset"](defect_of("missing_visual_asset", scene_id="scene-2"), ctx)
    assert outcome.status == REFUSED
    assert "provenance" in outcome.detail
    assert not (package / "repair" / "asset_replacements.json").exists()


def test_asset_substitution_refuses_a_licence_violation(package: Path) -> None:
    stray = package / "stolen.jpg"
    stray.write_bytes(b"jpeg-bytes")
    ctx = context(package, providers={"asset_candidates": [
        {"path": str(stray), "provenance": {"origin": "scraped"}, "rights": {"status": "denied"}}]})
    outcome = STRATEGIES["replace_visual_asset"](defect_of("missing_visual_asset", scene_id="scene-2"), ctx)
    assert outcome.status == REFUSED and outcome.permanent is True


def test_asset_substitution_updates_only_the_defective_scene(package: Path) -> None:
    candidate = package / "candidate.jpg"
    candidate.write_bytes(b"licensed-jpeg")
    scenes = [dict(row) for row in SCENES]
    ctx = context(package, scenes=scenes, providers={"asset_candidates": [
        {"path": str(candidate), "provenance": {"origin": "nasa"}, "rights": {"status": "ok"}}]})
    outcome = STRATEGIES["replace_visual_asset"](defect_of("missing_visual_asset", scene_id="scene-2"), ctx)
    assert outcome.applied, outcome.detail
    assert outcome.invalidated == ("visuals", "assembly", "technical")
    replaced = json.loads((package / "repair" / "asset_replacements.json").read_text(encoding="utf-8"))
    assert [row["scene_id"] for row in replaced] == ["scene-2"]
    assert ctx.scenes[1]["assets"][0]["sha256"] == sr._sha(candidate)
    for position in (0, 2, 3):
        assert ctx.scenes[position]["assets"] == SCENES[position]["assets"], f"scene {position} was altered"


@requires_media
def test_subtitle_repair_clamps_cues_and_installs_the_file(package: Path) -> None:
    video = render(package / "final.mp4", seconds=3)
    captions = package / "subs.srt"
    captions.write_text("1\n00:00:00,000 --> 00:00:02,000\nFirst line\n\n"
                        "2\n00:00:02,500 --> 00:00:09,750\nSecond line runs past the end\n\n", encoding="utf-8")
    ctx = context(package, video=video, plan={"video_seconds": 3.0})
    outcome = STRATEGIES["repair_subtitle_timing"](defect_of("subtitle_error", scene_id="scene-2"), ctx)
    assert outcome.applied, outcome.detail
    text = captions.read_text(encoding="utf-8")
    assert "00:00:09" not in text, text
    assert "00:00:0" in text and "First line" in text and "Second line" in text


def test_subtitle_repair_without_captions_defers(package: Path) -> None:
    ctx = context(package, plan={"video_seconds": 3.0})
    outcome = STRATEGIES["repair_subtitle_timing"](defect_of("subtitle_error"), ctx)
    assert outcome.status == "unavailable" and "SRT" in outcome.requires


def test_scene_timing_repair_preserves_the_total_duration(package: Path) -> None:
    drifted = [dict(row, start_seconds=float(index) * 1.7, end_seconds=float(index) * 1.7 + 1.1)
               for index, row in enumerate(SCENES)]
    ctx = context(package, scenes=drifted, plan={"video_seconds": 8.0})
    outcome = STRATEGIES["repair_scene_timing"](defect_of("sync_defect"), ctx)
    assert outcome.applied, outcome.detail
    planned = json.loads((package / "repair" / "scenes_timed.json").read_text(encoding="utf-8"))
    assert planned["duration_seconds"] == 8.0
    assert abs(planned["scenes"][-1]["end_seconds"] - 8.0) <= 0.25
    assert all(first["end_seconds"] <= second["start_seconds"] + 1e-6
               for first, second in zip(planned["scenes"], planned["scenes"][1:]))


def test_reschedule_never_touches_delivery_geometry(package: Path) -> None:
    """Requirement 14: recovery may slow the render down, but may not shrink the deliverable."""
    ctx = context(package, plan={"scaling_allowed": True})
    outcome = STRATEGIES["reschedule_resource"](defect_of("resource_exhaustion"), ctx)
    assert outcome.applied, outcome.detail
    written = json.loads((package / "repair" / "reschedule.json").read_text(encoding="utf-8"))
    assert set(written) <= {"tier", "parallel_workers", "x264_preset", "qa_scan_frames", "render_scale",
                           "quality_scaling_allowed", "geometry_preserved", "reason"}, sorted(written)
    for forbidden in ("width", "height", "resolution", "aspect", "fps", "bitrate"):
        assert forbidden not in json.dumps(written).lower(), f"scheduling wrote delivery geometry: {forbidden}"
    assert written["geometry_preserved"] is True
    if not written["quality_scaling_allowed"]:
        assert written["render_scale"] == 1.0, "scale must stay at 1.0 unless the host authorises scaling"
    assert "assembly" in outcome.invalidated and "technical" in outcome.invalidated
    assert "script" not in outcome.invalidated, "rescheduling cannot invalidate the editorial work"


def test_reschedule_refuses_to_scale_without_authorisation(package: Path) -> None:
    """Same defect, but the host plan forbids quality scaling: the engine must not invent permission."""
    ctx = context(package, plan={"scaling_allowed": False})
    outcome = STRATEGIES["reschedule_resource"](defect_of("resource_exhaustion"), ctx)
    assert outcome.status == REFUSED and outcome.permanent is True and not outcome.changed
    assert not (package / "repair" / "reschedule.json").exists(), "a refused reschedule must write nothing"


def test_provider_fallback_only_uses_the_authorised_chain(package: Path) -> None:
    tried: list[str] = []

    def make(name: str, *, ok: bool):
        def call(**kwargs):
            tried.append(name)
            if not ok:
                raise ConnectionError(f"{name} is down")
            return {"text": f"research from {name}"}
        return call

    ctx = context(package, providers={"provider_chain": [
        {"name": "primary", "call": make("primary", ok=False)},
        {"name": "secondary", "call": make("secondary", ok=True)}]})
    outcome = STRATEGIES["provider_fallback"](defect_of("provider_unavailable"), ctx)
    assert outcome.applied, outcome.detail
    assert tried == ["primary", "secondary"]
    receipt = json.loads((package / "repair" / "provider_fallback.json").read_text(encoding="utf-8"))
    assert receipt["selected"] == "secondary" and len(receipt["tried"]) == 2


def test_provider_fallback_does_not_invent_an_unauthorised_provider(package: Path) -> None:
    outcome = STRATEGIES["provider_fallback"](defect_of("provider_unavailable"), context(package, providers={}))
    assert outcome.status == "unavailable"


def test_narration_repair_without_a_voice_provider_is_deferred_not_fabricated(package: Path) -> None:
    """The engine cannot synthesise speech here, so it must say so rather than reuse stale audio."""
    ctx = context(package)
    outcome = STRATEGIES["regenerate_narration_phrase"](defect_of("narration_defect", scene_id="scene-2"), ctx)
    assert outcome.status == "unavailable"
    assert "provider" in outcome.requires.lower()
    assert not (package / "repair").exists()


def test_publish_retry_refuses_to_bypass_a_policy_block(package: Path) -> None:
    ctx = context(package)
    for message in ("DuplicateUpload: artifact already linked to a video",
                    "ReleaseBlocked: Upload blocked: human review required"):
        outcome = STRATEGIES["retry_publish"](
            classify(qa_report(finding("release", message)))[0], ctx)
        assert outcome.status == REFUSED and outcome.permanent is True, message


# ----------------------------------------------------------------------------------------------
# 4. bounded retries and loop prevention (requirements 5, 6)
# ----------------------------------------------------------------------------------------------

def test_retry_limit_is_enforced(package: Path, monkeypatch) -> None:
    """A repair that applies but never clears the defect must stop at the limit, not spin."""
    calls: list[int] = []

    def forever(defect, ctx):
        calls.append(len(calls))
        (Path(ctx.package_dir) / f"artifact-{len(calls)}.bin").write_bytes(os.urandom(8))
        ctx.changed.add(str(Path(ctx.package_dir) / f"artifact-{len(calls)}.bin"))
        return RepairOutcome(APPLIED, "changed bytes, defect remains")

    STRATEGIES["renorm_mix"] = forever
    try:
        started = time.time()
        report = repair_package(package, video=None, limit=3,
                                qa_report=qa_report(finding("audio_mix", "no audible content in the mix")),
                                revalidate=lambda: qa_report(finding("audio_mix", "no audible content")))
    finally:
        STRATEGIES["renorm_mix"] = sr.strategy_renorm_mix
    assert len(calls) == 3, f"expected exactly the configured limit of attempts, got {len(calls)}"
    assert report["counts"]["attempts"] == 3
    assert report["counts"]["repaired"] == 0
    assert time.time() - started < 30, "the loop must be bounded in time as well as in attempts"


def test_limit_zero_disables_repair_without_inventing_a_result(package: Path) -> None:
    report = repair_package(package, video=None, limit=0,
                            qa_report=qa_report(finding("audio_mix", "no audible content in the mix")))
    assert report["counts"]["repaired"] == 0
    assert report["counts"]["deferred"] == 1
    assert report["publish_allowed"] is False


def test_attempts_default_and_clamp(monkeypatch) -> None:
    monkeypatch.delenv("SCENE_REPAIR_ATTEMPTS", raising=False)
    assert max_attempts() == 2
    monkeypatch.setenv("SCENE_REPAIR_ATTEMPTS", "1")
    assert max_attempts() == 1
    monkeypatch.setenv("SCENE_REPAIR_ATTEMPTS", "99")
    assert max_attempts() == 4, "an unbounded retry budget is an infinite loop with extra steps"
    monkeypatch.setenv("SCENE_REPAIR_ATTEMPTS", "nonsense")
    assert max_attempts() == 2


@requires_media
def test_history_carries_across_passes_so_a_restarting_job_cannot_loop_forever(tmp_path: Path) -> None:
    """CI restarts the whole script; the retry budget must survive that, or recovery is unbounded."""
    package = tmp_path / "job_9"
    package.mkdir()
    video = render(package / "final.mp4", seconds=2)
    calls: list[int] = []

    def forever(defect, ctx):
        calls.append(1)
        (Path(ctx.package_dir) / f"scratch-{len(calls)}.bin").write_bytes(os.urandom(8))
        ctx.changed.add(str(Path(ctx.package_dir) / f"scratch-{len(calls)}.bin"))
        return RepairOutcome(APPLIED, "no improvement")

    qa = qa_report(finding("audio_mix", "no audible content in the mix"))
    STRATEGIES["renorm_mix"] = forever
    try:
        first = repair_package(package, video=video, qa_report=qa, limit=1,
                               revalidate=lambda: qa)
        fingerprint = first["attempts"][0]["fingerprint"]
        second = repair_package(package, video=video, qa_report=qa, limit=1, revalidate=lambda: qa)
        third = repair_package(package, video=video, qa_report=qa, limit=1, revalidate=lambda: qa,
                               carry_history=False)
    finally:
        STRATEGIES["renorm_mix"] = sr.strategy_renorm_mix
    assert len(calls) == 2, f"the second pass must not re-spend the budget, got {len(calls)} attempts"
    assert second["counts"]["attempts"] == 0
    assert second["remaining_blockers"][0]["status"] == "permanent"
    assert "earlier passes" in second["remaining_blockers"][0]["detail"]
    assert load_history(package)[fingerprint] == 1
    assert third["counts"]["attempts"] == 1, "the history carry-over is what stopped pass two"


def test_duplicate_repair_job_is_refused(package: Path) -> None:
    """Two passes claiming the same defect at once would double-write evidence and re-encode twice."""
    claimed, _ = claim_repair(package, "f" * 64, owner="pass-a")
    assert claimed
    again, reason = claim_repair(package, "f" * 64, owner="pass-b")
    assert not again and "pass-a" in reason


def test_a_held_claim_makes_the_second_pass_report_a_replay(package: Path, monkeypatch) -> None:
    """The skipped pass reports REPLAYED and changes nothing, so the log says why there is no work."""
    def fingerprint_it(defect, ctx):
        return "c" * 64

    monkeypatch.setattr(sr, "fingerprint", fingerprint_it)
    claim_repair(package, "c" * 64, owner="the-other-pass")
    report = repair_package(package, video=None, limit=2,
                            qa_report=qa_report(finding("audio_mix", "no audible content in the mix")))
    assert report["counts"]["skipped"] == 1
    assert report["actions"][0]["outcome"]["status"] == REPLAYED
    assert "the-other-pass" in report["actions"][0]["outcome"]["detail"]
    assert report["publish_allowed"] is False


def test_completed_repair_is_never_repeated(package: Path) -> None:
    claim_repair(package, "a" * 64, owner="pass-a")
    release_repair(package, "a" * 64, status="repaired", detail="loudness back inside the envelope")
    claimed, reason = claim_repair(package, "a" * 64, owner="pass-b")
    assert not claimed and "already repaired" in reason


def test_stale_claim_from_a_dead_process_does_not_wedge_recovery(package: Path) -> None:
    key = "b" * 64
    claim_repair(package, key, owner="dead-process", now=time.time() - 3 * 3600)
    claimed, _ = claim_repair(package, key, owner="me", now=time.time())
    assert claimed, "a crashed pass must not block recovery forever"


def test_duplicate_publish_is_refunded_only_when_it_actually_happened(package: Path) -> None:
    video = package / "final.mp4"
    video.write_bytes(b"artifact")
    allowed, digest = assert_publish_once(package, video, record=False)
    assert allowed
    assert assert_publish_once(package, video, record=False)[0] is True, "a check must not consume the allowance"
    assert assert_publish_once(package, video)[0] is True
    assert sr.published_artifacts(package), "the receipt must be readable afterwards"
    allowed, reason = assert_publish_once(package, video)
    assert not allowed and "already published" in reason
    video.write_bytes(b"repaired artifact")
    assert assert_publish_once(package, video)[0] is True, "a repaired file is a different artifact"


# ----------------------------------------------------------------------------------------------
# 5. structured failure reports (requirements 12, 13, 15)
# ----------------------------------------------------------------------------------------------

def test_permanent_failure_report_is_actionable(package: Path) -> None:
    report = repair_package(package, video=None, limit=2,
                            qa_report=qa_report(finding("release", "DuplicateUpload: already linked",
                                                        scene_id="scene-3")))
    blocker = report["remaining_blockers"][0]
    for field in ("class", "root_cause", "scene_id", "attempted_repair", "attempts",
                  "revalidation_result", "status", "detail", "action"):
        assert field in blocker, f"requirement 12 field missing from the report: {field}"
    assert blocker["class"] == "publishing_failure"
    assert blocker["action"], "the report must tell a human what to do next"
    assert report["publish_allowed"] is False


def test_publish_is_blocked_while_any_critical_defect_remains(package: Path) -> None:
    """Requirement 15, stated as the invariant the whole mission exists for."""
    report = repair_package(package, video=None, limit=1,
                            revalidate=lambda: qa_report(finding("visual_frames", "render is 100% black frames")),
                            qa_report=qa_report(finding("visual_frames", "render is 100% black frames"),
                                                finding("audio_mix", "no audible content in the mix")))
    assert report["publish_allowed"] is False
    assert report["remaining_blockers"]
    assert (package / "recovery_report.json").is_file()


def test_report_records_invalidation_and_policy(package: Path) -> None:
    report = repair_package(package, video=None, limit=1,
                            scenes=SCENES, providers={"render_segment": lambda **kw: None},
                            qa_report=qa_report(finding("audio_mix", "no audible content in the mix")))
    assert report["policy"]["never_substitute_lower_quality"] is True
    assert "publishing_failure" in report["policy"]["permanent_classes"]
    assert report["schema_version"] == sr.SCHEMA_VERSION
    assert isinstance(report["invalidated_stages"], list)


def test_empty_qa_report_produces_no_invented_repair(package: Path) -> None:
    report = repair_package(package, video=None, qa_report={"status": "PASS", "blocking_failures": []})
    assert report["counts"] == {"classified": 0, "repaired": 0, "deferred": 0, "permanent": 0,
                                "skipped": 0, "planned": 0, "attempts": 0}, "the report schema drifted"
    assert report["status"] == "CLEAN"
    assert report["publish_allowed"] is False, "nothing was revalidated, so nothing is certified"


# ----------------------------------------------------------------------------------------------
# 6. checkpoint-based recovery and resumable renders (requirements 7, 8)
# ----------------------------------------------------------------------------------------------

def test_interrupted_chapter_render_resumes_without_repeating_finished_work(tmp_path: Path) -> None:
    chapters = [{"chapter_id": f"ch-{index}"} for index in range(1, 5)]
    calls: list[str] = []
    cache, out = tmp_path / "cache", tmp_path / "out"

    def render_once(chapter, target: Path) -> Path:
        calls.append(chapter["chapter_id"])
        if chapter["chapter_id"] == "ch-3" and len(calls) <= 3:
            raise RuntimeError("host lost power mid-render")
        Path(target).write_bytes(b"chapter-video-" + chapter["chapter_id"].encode())
        return Path(target)

    first = resume_chapter_render(chapters, render=render_once, cache_dir=cache, out_dir=out)
    assert [row["status"] for row in first["results"]] == ["rendered", "rendered", "failed", "rendered"]
    assert first["summary"]["done"] == 3, first["summary"]

    resumed = resume_chapter_render(chapters, render=render_once, cache_dir=cache, out_dir=out)
    assert calls.count("ch-1") == 1 and calls.count("ch-2") == 1, "completed chapters must not re-render"
    assert calls.count("ch-3") == 2, "the interrupted chapter must be retried"
    assert [row["status"] for row in resumed["results"]] == ["reused", "reused", "rendered", "reused"]
    assert resumed["summary"]["done"] == 4


def test_checkpoint_rejects_a_recorded_artifact_that_no_longer_matches(tmp_path: Path) -> None:
    chapters = [{"chapter_id": "ch-1"}]
    cache, out = tmp_path / "cache", tmp_path / "out"
    calls = []

    def render_once(chapter, target: Path) -> Path:
        calls.append(1)
        Path(target).write_bytes(b"original")
        return Path(target)

    resume_chapter_render(chapters, render=render_once, cache_dir=cache, out_dir=out)
    (out / "ch-1.mp4").write_bytes(b"someone truncated this")
    result = resume_chapter_render(chapters, render=render_once, cache_dir=cache, out_dir=out)
    assert len(calls) == 2, "a mutated artifact must be re-rendered, not trusted"
    assert result["results"][0]["status"] == "rendered"


def test_corrupt_checkpoint_never_resumes_from_unknown_state(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "chapter_checkpoint.json").write_text("{not json", encoding="utf-8")
    def scribble(chapter, target: Path) -> int:
        return Path(target).write_bytes(b"chapter bytes")   # returns a byte count, not a path

    result = resume_chapter_render([{"chapter_id": "ch-1"}], render=scribble,
                                  cache_dir=cache, out_dir=tmp_path / "out")
    assert result["results"][0]["status"] == "rendered"


def test_checkpoint_marks_and_reads_units(tmp_path: Path) -> None:
    target = tmp_path / "cp.json"
    artifact = tmp_path / "a.wav"
    artifact.write_bytes(b"audio")
    state = Checkpoint.load(target, label="voice")
    assert state.pending(["a", "b"]) == ["a", "b"]
    state.mark("a", status="done", artifact=str(artifact))
    again = Checkpoint.load(target, label="voice")
    assert again.done("a") and not again.done("b")
    assert again.pending(["a", "b"]) == ["b"]
    assert again.payload["units"]["a"]["sha256"] == sr._sha(artifact)
    other_label = Checkpoint.load(target, label="subtitles")
    assert not other_label.done("a"), "progress from a different stage is not progress here"


def test_stage_checkpoint_names_the_resume_point(tmp_path: Path) -> None:
    """The resume point is the first stage that cannot be *proved* complete from its artifacts."""
    stages = (("research", ("research.json",)), ("audio", ("audio.json",)), ("certification", ("quality.json",)))
    verdict = stage_checkpoint(tmp_path, stages=stages, record=False)
    assert verdict["resume_from"] == "research"
    (tmp_path / "research.json").write_text("{}", encoding="utf-8")
    verdict = stage_checkpoint(tmp_path, stages=stages, record=False)
    assert verdict["stages"]["research"]["complete"] is True
    assert verdict["stages"]["research"]["artifacts"]["research.json"]["sha256"]
    assert verdict["resume_from"] == "audio"
    assert verdict["invalidated"], "the resume point must invalidate the stages that depend on it"
    assert "research" not in verdict["invalidated"], "a completed stage may not be invalidated"
    for name in ("audio.json", "quality.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    assert stage_checkpoint(tmp_path, stages=stages, record=False)["resume_from"] is None


def test_stage_checkpoint_detects_a_tampered_artifact(tmp_path: Path) -> None:
    stages = (("research", ("research.json",)),)
    (tmp_path / "research.json").write_text('{"fact_check_complete": true}', encoding="utf-8")
    first = stage_checkpoint(tmp_path, stages=stages, record=False)
    assert first["resume_from"] is None
    (tmp_path / "research.json").write_text('{"fact_check_complete": false}', encoding="utf-8")
    second = stage_checkpoint(tmp_path, stages=stages, record=False)
    assert second["stages"]["research"]["artifacts"]["research.json"]["sha256"] != \
        first["stages"]["research"]["artifacts"]["research.json"]["sha256"], "hashes must track content"


# ----------------------------------------------------------------------------------------------
# 7. pipeline integration (requirement 17)
# ----------------------------------------------------------------------------------------------

@requires_media
def test_recover_build_fixes_a_real_build_directory(tmp_path: Path) -> None:
    """The exact call the three workflows make: package on disk in, verdict out."""
    job = tmp_path / "job_42"
    package = job / "shared_review_package"
    package.mkdir(parents=True)
    video = render(job / "shorts_42.mp4", seconds=4, audio_filter="loudnorm=I=-31:TP=-2", size="1080x1920")
    (package / "narration_scenes.json").write_text(json.dumps(SCENES), encoding="utf-8")
    _seal(package, video, seconds=4)

    inputs = sr.load_build_inputs(job, video)
    assert inputs["expected"]["target_lufs"] == -16.0, "the declared delivery target must reach the QA call"
    assert [row["scene_id"] for row in inputs["scenes"]] == [row["scene_id"] for row in SCENES]

    report = sr.recover_build(job, video=video)
    assert report["qa_status"] == "FAIL"
    assert report["counts"]["repaired"] == 1, report["remaining_blockers"]
    assert report["publish_allowed"] is True

    from src.final_video_qa import validate
    after = validate(video, scenes=SCENES, claims={"language": "english", "scenes": SCENES},
                    expected={"target_lufs": -16.0, "target_lufs_declared": True},
                    evidence_dir=tmp_path / "qa-after")
    assert not after["blocking_failures"]


@requires_media
def test_recover_build_without_loudness_declaration_keeps_mastering_advisory(tmp_path: Path) -> None:
    """An undeclared target must not become a blocking defect the engine 'repairs' into a new sound."""
    job = tmp_path / "job_43"
    job.mkdir()
    video = render(job / "final.mp4", audio_filter="loudnorm=I=-31:TP=-2")
    (job / "production_manifest.json").write_text(json.dumps({"language": "english",
                                                             "video": {"file": video.name}}), encoding="utf-8")
    inputs = sr.load_build_inputs(job, video)
    assert "target_lufs" not in inputs["expected"]
    report = sr.recover_build(job, video=video)
    assert "audio_mastering" not in [row["class"] for row in report.get("remaining_blockers") or []]


def test_recover_build_without_an_artifact_fails_transparently(tmp_path: Path) -> None:
    job = tmp_path / "job_44"
    job.mkdir()
    report = sr.recover_build(job, build_error="ConnectionError: 429 Too Many Requests")
    assert report["defects"] and report["defects"][0]["class"] == "provider_unavailable"
    assert report["qa_status"] == "SKIPPED"
    assert report["publish_allowed"] is False


def test_recover_build_reports_qa_tool_absence_as_blocked(tmp_path: Path, monkeypatch) -> None:
    """If independent QA cannot run, recovery must not hand back a publishable verdict."""
    job = tmp_path / "job_45"
    job.mkdir()
    (job / "final.mp4").write_bytes(b"not really a video")
    import src.final_video_qa as fq
    monkeypatch.setattr(fq, "validate", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no ffmpeg")))
    report = sr.recover_build(job, video=job / "final.mp4")
    assert report["qa_status"] == "UNAVAILABLE"
    assert report["publish_allowed"] is False, "an unrunnable QA check may never certify an artifact"
    assert report["remaining_blockers"][0]["class"] == "unclassified_critical"
    assert "ffmpeg" in report["reason"]


def test_wrapper_exposes_the_recovery_hook_for_all_three_pipelines() -> None:
    """The single convergence point all three workflows already share must call the repair engine."""
    text = (ROOT / "scripts" / "build_with_recovery.py").read_text(encoding="utf-8")
    assert "recover_build" in text and "_scene_recovery" in text and "_finished" in text
    assert "assert_publish_once" in text, "the wrapper must refuse a duplicate publish of the same bytes"
    workflows = ["make_longform.yml", "make_shorts.yml", "daily-news-auto-short.yml"]
    for name in workflows:
        body = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert "build_with_recovery.py" in body, f"{name} does not route through the recovery wrapper"


def test_wrapper_success_path_cannot_hide_a_permanent_defect(tmp_path: Path, monkeypatch, capsys) -> None:
    from scripts import build_with_recovery as bwr
    blockers = [{"class": "unclassified_critical", "scene_id": None, "attempts": 0,
                 "status": "permanent", "detail": "no strategy matched", "action": "read the evidence"}]
    monkeypatch.setattr(bwr, "_latest_artifact", lambda before: (11, None))
    monkeypatch.setattr(bwr, "_scene_recovery", lambda *a, **k: {"remaining_blockers": blockers,
                                                                "counts": {"classified": 1, "repaired": 0,
                                                                           "deferred": 0, "permanent": 1,
                                                                           "skipped": 0},
                                                                "revalidated": True, "publish_allowed": False})
    monkeypatch.setattr(bwr, "_guard_success", lambda code, started: code)
    assert bwr._finished(0, time.time(), set()) == 1
    assert "NOT publishable" in capsys.readouterr().out


def test_wrapper_passes_through_a_blocked_upload_without_repair(tmp_path: Path, monkeypatch) -> None:
    """Exit 3 means the release gate answered 'no'. Recovery must not treat that as a defect to fix."""
    from scripts import build_with_recovery as bwr
    called = []
    monkeypatch.setattr(bwr, "_scene_recovery", lambda *a, **k: called.append(1) or None)
    monkeypatch.setattr(bwr, "_guard_success", lambda code, started: code)
    assert bwr._finished(3, time.time(), set()) == 3
    assert called == []


def test_repair_engine_can_be_disabled_for_diagnostics(tmp_path: Path, monkeypatch) -> None:
    from scripts import build_with_recovery as bwr
    monkeypatch.setenv("SCENE_REPAIR_ENABLED", "0")
    monkeypatch.setattr(bwr, "_latest_artifact", lambda before: (7, None))
    assert bwr._scene_recovery(7, None) is None


# ----------------------------------------------------------------------------------------------
# 8. the wrapper: real recovery, and recovery that degrades to the pipeline's own resume
# ----------------------------------------------------------------------------------------------

def _wrapper_environment(tmp_path: Path, monkeypatch, *, audio_filter: str, job_id: int = 300) -> tuple[Path, Path]:
    """Point the shared wrapper at a throwaway build root holding one defective job."""
    from core import config
    build_root = tmp_path / "build"
    build_root.mkdir()
    monkeypatch.setattr(config, "BUILD_DIR", build_root)
    job = build_root / f"job_{job_id}"
    package = job / "shared_review_package"
    package.mkdir(parents=True)
    video = render(job / f"shorts_{job_id}.mp4", seconds=3, size="1080x1920", audio_filter=audio_filter)
    (package / "narration_scenes.json").write_text(json.dumps(SCENES), encoding="utf-8")
    _seal(package, video)
    return job, video


def _seal(package: Path, video: Path, *, seconds: float = 3.0) -> None:
    """Bind the manifest to the artifact, exactly as a real build does.

    Independent QA refuses to certify an unbound package, and that is the point: a test fixture that
    skips the binding is asserting behaviour production would never see.
    """
    from src.final_video_qa import _sha256
    (package / "production_manifest.json").write_text(json.dumps({
        "language": "english",
        "video": {"file": video.name, "sha256": _sha256(video), "bytes": video.stat().st_size},
        "delivery": {"target_lufs": -16.0, "resolution": "1080x1920", "duration_seconds": seconds},
    }), encoding="utf-8")


def _stub_recovery(monkeypatch, row: dict) -> dict:
    from core import recovery
    from scripts import build_with_recovery as bwr
    calls = {"resume": 0, "guard": 0}
    monkeypatch.setattr(recovery, "job_ids", lambda: set())
    monkeypatch.setattr(recovery, "max_attempts", lambda: 1)
    monkeypatch.setattr(recovery, "find_failed_job", lambda before: row)
    monkeypatch.setattr(recovery, "can_resume", lambda failed: (True, "transient build failure"))
    monkeypatch.setattr(recovery, "created_jobs", lambda before: [row])
    monkeypatch.setattr(bwr, "_guard_success", lambda code, started: calls.__setitem__("guard", code) or code)

    def resume(failed):
        calls["resume"] += 1
        raise AssertionError("the pipeline rebuild must not run when scene repair already fixed the artifact")

    monkeypatch.setattr(recovery, "resume", resume)
    monkeypatch.setattr(recovery, "finalise", lambda row: None)
    monkeypatch.setattr(bwr, "_delay", lambda: 0.0)
    return calls


@requires_media
def test_wrapper_recovers_a_mis_mastered_build_without_rebuilding_it(tmp_path: Path, monkeypatch,
                                                                    capsys) -> None:
    """Acceptance criterion: a recoverable failure is repaired in place, with no full-video regeneration."""
    from scripts import build_with_recovery as bwr
    job, video = _wrapper_environment(tmp_path, monkeypatch, audio_filter="loudnorm=I=-31:TP=-2")
    calls = _stub_recovery(monkeypatch, {"id": 300, "format": "shorts",
                                        "video_path": str(video), "error": "QualityGate: loudness off target"})
    before = video.stat().st_size
    monkeypatch.setattr(bwr, "_run", lambda command: (1, "RuntimeError: quality gate failed"))
    assert bwr.main(["--", "python", "fake_build.py"]) == 0
    out = capsys.readouterr().out
    assert calls["resume"] == 0, "the repair must not fall through to a full rebuild"
    assert "recovered by targeted scene repair" in out, out[-800:]
    assert video.stat().st_size != before, "the delivered artifact itself must change"
    report = json.loads((job / "recovery_report.json").read_text(encoding="utf-8"))
    assert report["publish_allowed"] is True and report["revalidated"] is True
    assert report["counts"]["repaired"] == 1


@requires_media
def test_wrapper_falls_back_to_the_pipelines_resume_when_repair_cannot_help(tmp_path: Path, monkeypatch,
                                                                           capsys) -> None:
    """Recovery must degrade, never dead-end: if repair fails, the existing resume path still runs."""
    from core import recovery
    from scripts import build_with_recovery as bwr
    job, video = _wrapper_environment(tmp_path, monkeypatch, audio_filter="loudnorm=I=-31:TP=-2", job_id=301)
    _stub_recovery(monkeypatch, {"id": 301, "format": "shorts", "video_path": str(video),
                                 "error": "FFmpegError: moov atom not found"})
    rebuilt = []

    def resume(failed):
        rebuilt.append(failed["id"])
        return str(video)

    monkeypatch.setattr(recovery, "resume", resume)
    # Make scene repair unable to help, so the wrapper has to fall through to the pipeline's resume.
    monkeypatch.setattr(sr, "STRATEGIES", {**sr.STRATEGIES,
                                          "rerender_scenes": lambda defect, ctx: RepairOutcome(
                                              FAILED, "renderer unavailable in this environment")})
    monkeypatch.setattr(bwr, "_run", lambda command: (1, "FFmpegError: moov atom not found"))
    assert bwr.main(["--", "python", "fake_build.py"]) in (0, 1)
    assert rebuilt == [301], "the wrapper must still offer the pipeline's own checkpoint resume"


@requires_media
def test_wrapper_refuses_to_publish_a_repaired_artifact_twice(tmp_path: Path, monkeypatch, capsys) -> None:
    """Requirement 11: identical bytes may reach the channel only once, even across wrapper retries."""
    from scripts import build_with_recovery as bwr
    job, video = _wrapper_environment(tmp_path, monkeypatch, audio_filter="loudnorm=I=-16:TP=-1", job_id=302)
    published, notified = [], []

    def fake_publish(job_id, *, wait=True):
        published.append(job_id)
        return {"url": "https://example.invalid/watch"}

    import core.notify as notify_module
    import core.publish as publish_module
    monkeypatch.setattr(publish_module, "publish_job", fake_publish)
    monkeypatch.setattr(notify_module, "send", lambda *a, **k: notified.append(a))
    report = {"video": str(video), "remaining_blockers": [], "publish_allowed": True}
    assert bwr._publish(302, report) == 0
    assert bwr._publish(302, report) == 3, "the second publish of the same bytes must be refused"
    assert len(published) == 1, published
    assert "published twice" in capsys.readouterr().out


def test_wrapper_refuses_to_publish_while_defects_remain(tmp_path: Path, monkeypatch, capsys) -> None:
    import core.notify as notify_module
    from scripts import build_with_recovery as bwr
    from core import config
    monkeypatch.setattr(config, "BUILD_DIR", tmp_path / "build")
    monkeypatch.setattr(notify_module, "send", lambda *a, **k: None)
    report = {"video": None, "publish_allowed": False,
              "remaining_blockers": [{"class": "rendering_failure", "scene_id": None, "attempts": 2,
                                      "status": "permanent", "detail": "x", "action": "y"}]}
    assert bwr._publish(303, report) == 3
    assert "will not be published" in capsys.readouterr().out


# ----------------------------------------------------------------------------------------------
# 9. the command-line surface (operator evidence, CI exit codes)
# ----------------------------------------------------------------------------------------------

from scripts import scene_repair as scene_repair_cli  # noqa: E402


@requires_media
def test_cli_repairs_a_real_package_and_exits_zero(tmp_path: Path, capsys) -> None:
    job, video = _cli_job(tmp_path)
    code = scene_repair_cli.main([str(job), "--json-out", str(tmp_path / "report.json")])
    printed = capsys.readouterr().out
    assert code == 0, printed
    assert "RECOVERY status=REPAIRED" in printed
    assert "publishable=True" in printed
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["revalidated"] is True and report["publish_allowed"] is True
    assert report["defects"][0]["class"] == "audio_mastering"


def _cli_job(tmp_path: Path) -> tuple[Path, Path]:
    from core.ffmpeg_utils import ffmpeg_bin
    job = tmp_path / "job_cli"
    package = job / "shared_review_package"
    package.mkdir(parents=True)
    video = job / "final.mp4"
    subprocess.run([ffmpeg_bin(), "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=1080x1920:rate=30:duration=3", "-f", "lavfi", "-i",
                    "sine=frequency=440:sample_rate=48000:duration=3", "-af", "loudnorm=I=-30:TP=-2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-shortest", str(video)], check=True, capture_output=True, timeout=600)
    (package / "narration_scenes.json").write_text(json.dumps(SCENES), encoding="utf-8")
    _seal(package, video)
    return job, video


@requires_media
def test_cli_dry_run_writes_nothing_to_the_artifact(tmp_path: Path, capsys) -> None:
    job, video = _cli_job(tmp_path)
    before = sr._sha(video)
    code = scene_repair_cli.main([str(job), "--dry-run"])
    assert code == 0
    assert sr._sha(video) == before, "a dry run must not touch the deliverable"
    assert "PLANNED" in capsys.readouterr().out


@requires_media
def test_cli_exits_one_when_a_defect_survives(tmp_path: Path, capsys) -> None:
    job, video = _cli_job(tmp_path)
    code = scene_repair_cli.main([str(job), "--error", "FFmpegError: moov atom not found"])
    captured = capsys.readouterr()
    assert code == 1
    assert "::error::" in captured.err
    assert "BLOCKED" in captured.out


def test_cli_exits_two_when_the_directory_is_missing(tmp_path: Path, capsys) -> None:
    assert scene_repair_cli.main([str(tmp_path / "nothing_here")]) == 2
    assert "no build directory" in capsys.readouterr().err


def test_cli_can_classify_a_build_error_with_no_build_at_all(tmp_path: Path, capsys) -> None:
    job = tmp_path / "job_dead"
    code = scene_repair_cli.main([str(job), "--error", "MemoryError: cannot allocate buffer"])
    assert code == 1, "an unrepaired resource failure may never exit as success"
    out = capsys.readouterr().out
    assert "resource_exhaustion" in out
    assert "publishable=False" in out


def test_cli_taxonomy_lists_every_required_class(capsys) -> None:
    assert scene_repair_cli.main(["--taxonomy"]) == 0
    printed = capsys.readouterr().out
    for class_id in REQUIRED_CLASSES:
        assert class_id in printed, f"{class_id} missing from the printed taxonomy"


@requires_media
def test_artifact_is_discovered_from_the_package_without_a_database_row(tmp_path: Path) -> None:
    """The daily-news path records no video_path, so package discovery carries the repair."""
    job, video = _cli_job(tmp_path)
    inputs = sr.load_build_inputs(job)
    assert inputs["video"] == video, inputs["video"]
    assert inputs["expected"]["target_lufs"] == -16.0


@requires_media
def test_discovery_falls_back_to_the_newest_render_but_not_evidence_frames(tmp_path: Path) -> None:
    job = tmp_path / "job_unnamed"
    package = job / "shared_review_package"
    package.mkdir(parents=True)
    stale = job / "older.mp4"
    stale.write_bytes(b"older render")
    time.sleep(0.02)      # mtime ordering is what the fallback keys on
    newest = job / "newer.mp4"
    newest.write_bytes(b"newest render")
    (package / "production_manifest.json").write_text(json.dumps({"language": "english"}), encoding="utf-8")
    (package / "qa_independent" / "frames").mkdir(parents=True)
    decoy = package / "qa_independent" / "frames" / "decoy.mp4"
    decoy.write_bytes(b"evidence frame dump, not the deliverable")
    time.sleep(0.02)
    decoy.touch()         # the decoy is the newest file on purpose: it must still be rejected
    assert sr.load_build_inputs(job)["video"] == newest, "evidence dumps must never be repaired as the artifact"


# ----------------------------------------------------------------------------------------------
# 10. the unmeasured path (added after review: "no defect found" is not "no defect could be found")
# ----------------------------------------------------------------------------------------------

def test_unverified_mandatory_gate_blocks_rather_than_passing() -> None:
    """A QA report with zero measured criticals but an uncertifiable gate is not a clean artifact."""
    report = {"status": "FAIL", "blocking_failures": [], "gates": {},
              "publish_blocking_unverified": [finding("artifact_binding",
                                                      "the manifest does not bind these bytes")]}
    defects = classify(report)
    assert [defect.class_id for defect in defects] == ["verification_gap"]
    assert defects[0].spec.recoverable is False
    assert defects[0].status == "permanent"


def test_verification_gap_report_names_the_gate_that_failed(package: Path) -> None:
    report = {"status": "FAIL", "blocking_failures": [],
              "publish_blocking_unverified": [finding("audio_mix", "no audio stream to measure")]}
    verdict = repair_package(package, video=None, qa_report=report, revalidate=lambda: report)
    assert verdict["status"] == "BLOCKED"
    assert verdict["publish_allowed"] is False
    assert verdict["qa_certified"] is False, "an unrun gate is not a passed gate"
    blocker = verdict["remaining_blockers"][0]
    assert blocker["gate"] == "audio_mix"
    assert "no automated repair exists" in blocker["attempted_repair"]
    assert "bind the manifest" in blocker["action"] or "measurement" in blocker["action"]


def test_verified_report_is_still_certified(package: Path) -> None:
    """The fix must not over-block: a QA pass that actually ran stays certifiable."""
    verdict = repair_package(package, video=None,
                             qa_report={"status": "PASS", "blocking_failures": [],
                                        "publish_blocking_unverified": []},
                             revalidate=lambda: {"status": "PASS", "blocking_failures": []})
    assert verdict["qa_certified"] is True
    assert verdict["publish_allowed"] is True and verdict["status"] == "CLEAN"


@requires_media
def test_a_clean_video_with_no_paperwork_is_not_certified(tmp_path: Path) -> None:
    """The operator case: nothing about this file failed, and nothing about it was verified either."""
    from src.final_video_qa import validate
    package = tmp_path / "job_77"
    package.mkdir()
    video = render(package / "final.mp4")
    report = validate(video, scenes=SCENES, claims={"language": "english", "scenes": SCENES},
                      manifest=None, evidence_dir=package / "qa")
    assert report["blocking_failures"] == [], "the artifact itself is fine"
    assert [row["gate"] for row in report["publish_blocking_unverified"]] == ["artifact_binding"]
    assert report["publish_allowed"] is False, "and independent QA already says so"

    verdict = repair_package(package, video=video, qa_report=report, revalidate=lambda: report)
    assert verdict["publish_allowed"] is False, "the repair engine may not overrule the gate it consumes"
    assert verdict["qa_certified"] is False
    assert verdict["remaining_blockers"][0]["class"] == "verification_gap"


@requires_media
def test_recover_build_refuses_a_build_directory_with_no_manifest(tmp_path: Path) -> None:
    """Same guarantee through the entry point the pipelines actually call."""
    job, video = _cli_job(tmp_path)
    (job / "shared_review_package" / "production_manifest.json").unlink()
    report = sr.recover_build(job, video=video)
    assert report["publish_allowed"] is False
    assert "verification_gap" in [row["class"] for row in report["remaining_blockers"]]


def test_verification_gap_is_listed_as_permanent(package: Path) -> None:
    verdict = repair_package(package, video=None, qa_report={"status": "PASS", "blocking_failures": []})
    assert "verification_gap" in verdict["policy"]["permanent_classes"]
    assert verdict["policy"]["unverified_mandatory_gate_blocks_publish"] is True


@requires_media
def test_final_remeasurement_blocks_a_repair_that_introduced_a_new_defect(tmp_path: Path) -> None:
    """The pass must be judged on what the artifact looks like *after* repair, not only on the defects
    it started with.

    Injected here is a repair that genuinely clears the loudness finding while destroying the audio
    stream — a *different* class, which a loop that only re-checked the classes it already knew about
    would certify as a success.
    """
    package = tmp_path / "job_88"
    package.mkdir()
    video = render(package / "final.mp4", audio_filter="loudnorm=I=-30:TP=-2")
    silent = render(package / "silent_ok.mp4", silent=True)

    def revalidate():
        # Measured after the repair: the loudness defect is gone, and the file has no audio at all.
        return qa_report(finding("technical_container",
                                 "no audio stream: narration is absent from the file being published"))

    def wreck(defect, ctx):
        Path(ctx.video).write_bytes(Path(silent).read_bytes())      # a real byte-level change
        ctx.changed.add(str(ctx.video))
        return RepairOutcome(APPLIED, "loudness normalised")

    STRATEGIES["renorm_mix"] = wreck
    try:
        report = repair_package(package, video=video, limit=1, revalidate=revalidate,
                                plan={"target_lufs": -16.0},
                                qa_report=qa_report(finding("audio_mix", "integrated loudness -30.0 LUFS "
                                                            "is 14.0 dB from the -16.0 LUFS target")))
    finally:
        STRATEGIES["renorm_mix"] = sr.strategy_renorm_mix
    assert report["counts"]["repaired"] == 1, "the original defect really was cleared"
    assert report["publish_allowed"] is False, "but the artifact is now worse in a new way"
    assert report["post_repair_findings"], "and the report has to say so"
    assert report["remaining_blockers"][0]["class"] == "rendering_failure"
    assert report["qa_certified"] is False


def test_manifest_is_not_rebound_when_the_paperwork_already_lied(tmp_path: Path) -> None:
    """Re-binding exists to keep bookkeeping truthful, never to launder a pre-existing mismatch."""
    package = tmp_path / "job_99"
    package.mkdir()
    (package / "shared_review_package").mkdir()
    video = package / "final.mp4"
    video.write_bytes(b"original artifact")
    (package / "shared_review_package" / "production_manifest.json").write_text(
        json.dumps({"video": {"file": video.name, "sha256": "0" * 64}}), encoding="utf-8")
    ctx = context(package, video=video, manifest={"video": {"file": video.name, "sha256": "0" * 64}})
    before = sr._sha(video)                 # what the artifact actually was before the repair
    video.write_bytes(b"repaired artifact")
    ctx.replaced.append({"from": "final.mp4", "to": "final.mp4", "purpose": "audio_mix"})
    outcome = sr.rebind_manifest(ctx, before_sha=before)
    assert outcome and "did not describe the pre-repair artifact" in outcome["skipped"]
    on_disk = json.loads((package / "shared_review_package" / "production_manifest.json")
                         .read_text(encoding="utf-8"))
    assert on_disk["video"]["sha256"] == "0" * 64, "a mismatching binding must stay visible"


def test_rebind_updates_the_binding_and_keeps_the_previous_manifest(tmp_path: Path) -> None:
    package = tmp_path / "job_100"
    package.mkdir()
    (package / "shared_review_package").mkdir()
    video = package / "final.mp4"
    video.write_bytes(b"original artifact")
    original = sr._sha(video)
    (package / "shared_review_package" / "production_manifest.json").write_text(
        json.dumps({"video": {"file": video.name, "sha256": original}}), encoding="utf-8")
    ctx = context(package, video=video, manifest={"video": {"file": video.name, "sha256": original}})
    video.write_bytes(b"repaired artifact")
    ctx.replaced.append({"from": "final.mp4", "to": "final.mp4", "purpose": "audio_mix"})
    record = sr.rebind_manifest(ctx, before_sha=original)
    assert record["previous_sha256"] == original and record["sha256"] == sr._sha(video)
    assert (package / "repair" / "manifest_rebind.json").is_file()
    assert (package / "repair" / "backup" / "production_manifest.json.pre-repair").is_file(), \
        "the superseded paperwork must be recoverable"


def test_a_contradicted_binding_is_its_own_defect_class(tmp_path: Path) -> None:
    """Paperwork that disagrees with the artifact is a known condition, not an unclassified surprise.

    It used to fall through to ``unclassified_critical``, which is the label this engine reserves for
    "we do not understand this" — and the mission's taxonomy requirement says an understood failure must
    be named. Naming it also keeps it out of every repairable family: no amount of re-encoding makes a
    manifest tell the truth.
    """
    for message in ("the manifest's SHA-256 does not match the file being validated",
                    "recorded byte size differs from the file on disk",
                    "the pipeline's quality report names this file but does not match these bytes "
                    "-- it describes a different render"):
        defects = classify(qa_report(finding("artifact_binding", message)))
        assert [defect.class_id for defect in defects] == ["binding_mismatch"], message
        assert defects[0].spec.recoverable is False
        assert not defects[0].spec.strategy, "no automated repair may rewrite this bookkeeping"


def test_an_unreadable_artifact_is_a_render_defect_not_a_paperwork_one(tmp_path: Path) -> None:
    """Same gate, opposite meaning: the file exists but cannot be opened, so re-rendering can help."""
    defects = classify(qa_report(finding("artifact_binding", "final video cannot be read")))
    assert [defect.class_id for defect in defects] == ["rendering_failure"]


@requires_media
def test_a_repair_never_launders_a_manifest_that_already_lied(tmp_path: Path) -> None:
    """The dangerous combination: a real fix applied to an artifact of unproven origin.

    Loudness repair genuinely works here, and the manifest could be made to match the new bytes with
    one more write. Doing that would turn "we do not know where this file came from" into "certified",
    which is exactly hiding a defect to obtain a successful status. So the pass must end BLOCKED.
    """
    job = tmp_path / "job_123"
    package = job / "shared_review_package"
    package.mkdir(parents=True)
    video = render(job / "shorts_123.mp4", seconds=4, audio_filter="loudnorm=I=-30:TP=-2", size="1080x1920")
    (package / "narration_scenes.json").write_text(json.dumps(SCENES), encoding="utf-8")
    _seal(package, video, seconds=4)
    stale = json.loads((package / "production_manifest.json").read_text(encoding="utf-8"))
    stale["video"]["sha256"] = "1" * 64          # the paperwork lied before this pass ever started
    (package / "production_manifest.json").write_text(json.dumps(stale), encoding="utf-8")

    report = sr.recover_build(job, video=video)
    assert report["status"] == "BLOCKED"
    assert "binding_mismatch" in [row["class"] for row in report["remaining_blockers"]]
    assert report["publish_allowed"] is False
    assert report["qa_certified"] is False
    assert report["manifest_rebind"]["skipped"], "the re-bind must refuse, and say why"
    on_disk = json.loads((package / "production_manifest.json").read_text(encoding="utf-8"))
    assert on_disk["video"]["sha256"] == "1" * 64, "the false claim must survive the pass, visibly"


def test_binding_mismatch_and_verification_gap_are_both_permanent() -> None:
    """Two different refusals, one shared property: neither can be repaired by producing new bytes."""
    permanent = [cid for cid, spec in DEFECT_CLASSES.items() if not spec.recoverable]
    assert {"binding_mismatch", "verification_gap", "unclassified_critical"} <= set(permanent)
    for class_id in ("binding_mismatch", "verification_gap", "unclassified_critical"):
        assert not DEFECT_CLASSES[class_id].strategy, f"{class_id} must offer no automated repair"


def test_rebind_refuses_when_the_pre_repair_artifact_was_never_measured(tmp_path: Path) -> None:
    """A guard that only runs when it has evidence is no guard at all."""
    package = tmp_path / "job_101"
    (package / "shared_review_package").mkdir(parents=True)
    video = package / "final.mp4"
    video.write_bytes(b"original artifact")
    (package / "shared_review_package" / "production_manifest.json").write_text(
        json.dumps({"video": {"file": video.name, "sha256": sr._sha(video)}}), encoding="utf-8")
    ctx = context(package, video=video)
    original = sr._sha(video)
    video.write_bytes(b"repaired artifact")
    ctx.replaced.append({"from": "final.mp4", "to": "final.mp4", "purpose": "audio_mix"})
    outcome = sr.rebind_manifest(ctx, before_sha=None)
    assert "never measured" in outcome["skipped"]
    on_disk = json.loads((package / "shared_review_package" / "production_manifest.json")
                         .read_text(encoding="utf-8"))
    # The recorded hash still describes the superseded bytes. That mismatch is the evidence a human
    # needs, so it stays on disk in plain sight instead of being tidied away.
    assert on_disk["video"]["sha256"] == original != sr._sha(video)


def test_report_policy_names_the_new_permanent_classes(tmp_path: Path) -> None:
    """The taxonomy is a public contract: CI logs and the audit doc read it out of the report."""
    report = repair_package(tmp_path / "job_102", video=None, limit=1,
                            qa_report=qa_report(finding("artifact_binding",
                                                        "recorded byte size differs from the file on disk")))
    assert {"binding_mismatch", "verification_gap"} <= set(report["policy"]["permanent_classes"])
    assert report["publish_allowed"] is False and report["status"] == "BLOCKED"


def _timeline_defect_report(video: Path) -> dict:
    """A finding that classifies as sync_defect: the plan and the delivered timeline disagree."""
    return {"status": "FAIL", "blocking_failures": [{"gate": "technical_container",
             "message": f"final video runs 12.00s against {video.stat().st_size and 8.00}s of planned timeline length is not preserved"}],
            "warnings": [], "unverified": [], "findings": []}


def test_a_timeline_repair_regenerates_the_delivered_artifact(tmp_path: Path) -> None:
    from src.final_video_qa import _sha256
    """Requirement 13: repair changes must reach the final delivered video, not only the paperwork.

    ``repair_scene_timing`` re-derives boundaries and invalidates assembly/captions/mix/technical. Before
    this hook nothing consumed that invalidation, so a timing repair left the MP4 byte-identical and the
    loop could only ever report the defect as still open.
    """
    root = tmp_path / "job_rebuild"
    root.mkdir()
    video = render(root / "final.mp4")
    calls: list[dict] = []

    def render_segment(**detail):
        calls.append(detail)
        with video.open("ab") as stream:      # the renderer genuinely produces different bytes
            stream.write(b"REBUILT")
        return video

    report = repair_package(root, video=video, qa_report=_timeline_defect_report(video), scenes=SCENES,
                           manifest={"video": {"sha256": _sha256(video), "file": video.name,
                                              "duration_seconds": 12.0}, "scenes": SCENES},
                           providers={"render_segment": render_segment}, plan={"video_seconds": 12.0},
                           revalidate=lambda: {"status": "PASS", "blocking_failures": [], "warnings": [],
                                               "unverified": [], "findings": []},
                           limit=2)
    assert calls, f"the renderer was never invoked: {report['actions']}"
    assert calls[0]["reason"], "the rebuild must say why it ran"
    assert report["video_changed_bytes"] is True, "the shipped artifact must actually change"
    assert any("artifact regenerated" in (action["outcome"].get("detail") or "")
               for action in report["actions"]), \
        "the report must state that the artifact was regenerated, not just re-planned"
    assert (root / "repair" / "scenes_timed.json").is_file()


def test_a_timeline_repair_without_a_renderer_says_the_artifact_was_not_regenerated(tmp_path: Path) -> None:
    from src.final_video_qa import _sha256
    """No silent success: with no renderer injected the report admits the delivered file is untouched.

    The strategy is still 'applied' — re-planning is real work — but the wording must not let a reader (or a
    downstream gate) conclude the video was fixed. Revalidation, not this engine, decides whether the defect
    cleared, and an unregenerated MP4 keeps it open.
    """
    root = tmp_path / "job_rebuild"
    root.mkdir()
    video = render(root / "final.mp4")
    before = _sha256(video)
    report = repair_package(root, video=video, qa_report=_timeline_defect_report(video), scenes=SCENES,
                           manifest={"video": {"sha256": before, "file": video.name,
                                              "duration_seconds": 12.0}, "scenes": SCENES},
                           plan={"video_seconds": 12.0},
                           revalidate=lambda: _timeline_defect_report(video), limit=1)
    assert _sha256(video) == before, "no renderer was available, so the artifact must be untouched"
    text = json.dumps(report)
    assert "not regenerated" in text, "the report must state plainly that the artifact was not rebuilt"
    assert report["publish_allowed"] is not True, "an artifact nobody re-rendered cannot be certified"


def test_an_in_place_repair_does_not_trigger_a_second_rebuild(tmp_path: Path) -> None:
    from src.final_video_qa import _sha256
    """A mix repair installs its own fixed artifact; rebuilding after that would discard the repair.

    This is the guard the first version of the hook violated and tests/test_scene_repair.py's wrapper test
    caught: the trigger is 'nothing shipped changed', not 'the strategy ran'.
    """
    root = tmp_path / "job_rebuild"
    root.mkdir()
    video = render(root / "final.mp4", audio_filter="loudnorm=I=-30:TP=-2")
    from src.final_video_qa import validate
    expected = {"target_lufs": -16.0, "target_lufs_declared": True}

    def revalidate():
        return validate(video, scenes=SCENES, claims={"language": "english", "scenes": SCENES},
                        expected=expected, manifest={"video": {"sha256": _sha256(video), "file": video.name}},
                        evidence_dir=root / "qa")

    calls: list[dict] = []

    def render_segment(**detail):
        calls.append(detail)
        return video

    report = repair_package(root, video=video, qa_report=revalidate(), scenes=SCENES,
                           manifest={"video": {"sha256": _sha256(video), "file": video.name},
                                     "scenes": SCENES},
                           providers={"render_segment": render_segment}, plan=expected,
                           revalidate=revalidate, limit=2)
    assert report["counts"]["repaired"] == 1, report["remaining_blockers"]
    assert not calls, "an artifact the strategy already replaced must not be rebuilt again"


@requires_media
def test_news_master_preserves_encoded_audio_headroom(package: Path) -> None:
    from core.audio_quality import inspect_audio
    from core.ffmpeg_utils import ffmpeg_bin
    from core.news_short_production import news_audio_master_filter

    # A synthetic high-crest-factor test signal, not provider speech or music.
    path = package / "master.m4a"
    subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", "anoisesrc=color=pink:seed=54:amplitude=0.9:r=48000:d=4",
                    "-af", news_audio_master_filter(), "-c:a", "aac", "-b:a", "192k", str(path)],
                   check=True, capture_output=True, timeout=60)
    metrics = inspect_audio(path)["metrics"]
    assert metrics["true_peak_dbfs"] <= -1.0, metrics
    assert metrics["clipped_samples"] == 0, metrics
    assert abs(metrics["integrated_lufs"] + 14) <= 3, metrics
