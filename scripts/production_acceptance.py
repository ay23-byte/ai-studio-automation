#!/usr/bin/env python3
"""Production acceptance: the authoritative matrix, ledger and readiness rule.

Mission 07 defines what "this system actually produces professional videos" means in evidence terms:
24 deterministic cases per cycle (General Shorts 30/60 s, Daily News 30/60 s, Documentary 5/10/20/30 min,
in English, Hindi and Hinglish), three consecutive cycles on an unchanged production revision (72 runs),
plus 9 live end-to-end cases (81 in total). Before this module the repository had two partially overlapping
matrices — the 15-case scorecard evaluator (``acceptance_matrix_report.py``) and the Phase 8 workflow
matrix — and no single artefact that could answer "are we ready, on which commit, with what evidence".

This module is that single answer, and it is built so that a green result cannot be asserted, only earned:

* ``BLOCKED`` is a first-class verdict, distinct from ``FAILED``, and it can only be recorded with measured
  preflight evidence (a probe that failed, a credential that is absent, a tool that is not installed). A
  blocked case never counts toward readiness, and never counts as passed. This is the difference between
  an infrastructure limit and a software defect, and collapsing them is how a pipeline learns to lie.
* Consecutive-cycle counts are **derived from the ledger**, never supplied by a caller. The old evaluator
  accepted ``consecutive_passes`` as an input dictionary, so the number that gates "ready" was whatever
  someone typed. Here a cycle only counts when its recorded production-code digest equals the previous
  counted cycle's digest; a production change resets the streak, and the report says which run broke it.
* Every case must carry the mandatory evidence artefacts, hashed. A ``PASSED`` verdict with missing evidence
  is downgraded to ``PENDING_MEASUREMENTS``, because an unverifiable pass is not a pass.
* Gate and score semantics are imported from ``acceptance_matrix_report`` rather than restated, so the two
  evaluators cannot disagree about what a passing scorecard means.

Run ``python scripts/production_acceptance.py --help`` for the subcommands: ``digest``, ``preflight``,
``record``, ``report``, ``selfcheck``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.acceptance_matrix_report import TARGET_SCORE, _load_json  # noqa: E402
from scripts.phase8_cases import DURATIONS as SHORT_DURATIONS, LANGUAGES, case_id  # noqa: E402

SCHEMA_VERSION = 1
LEDGER_NAME = "acceptance_ledger.jsonl"

# --- the matrix ---------------------------------------------------------------------------------

DOCUMENTARY_MINUTES = (5, 10, 20, 30)
LANGUAGE_TAGS = {"english": "EN", "hindi": "HI", "hinglish": "HG"}
PIPELINES = ("general_shorts", "daily_news", "documentary")


MATRIX_DOCUMENTARY_MINUTES = (5, 10, 20, 30)


def documentary_case_id(minutes: int, language: str) -> str:
    """Return the Mission 07 case id, or ``""`` when the build is not a matrix case.

    ``make_longform.yml`` accepts more durations than the matrix fixes (a producer may build a 15-minute
    episode). Callers must be able to tell "outside the acceptance matrix" apart from "bad input", so this
    returns an empty id rather than inventing a matrix slot that does not exist -- an invented id would
    either be rejected downstream or, worse, silently widen the matrix.
    """
    try:
        minutes_int = int(minutes)
    except (TypeError, ValueError):
        return ""
    if minutes_int not in MATRIX_DOCUMENTARY_MINUTES or language not in LANGUAGES:
        return ""
    return f"DC-{minutes_int}m-{LANGUAGE_TAGS[language]}"


def _suite_cases() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for suite, pipeline in (("shorts", "general_shorts"), ("news", "daily_news")):
        for duration in SHORT_DURATIONS:
            for language in LANGUAGES:
                rows.append({
                    "id": case_id("SH" if suite == "shorts" else "NW", duration, language),
                    "pipeline": pipeline, "suite": suite, "language": language,
                    "target_seconds": float(duration), "kind": "deterministic",
                    "entrypoint": "scripts/studio.py run (original Shorts engine)" if suite == "shorts"
                                  else "scripts/prepare_news_short_assets.py + render_review_copy",
                })
    for minutes in DOCUMENTARY_MINUTES:
        for language in LANGUAGES:
            rows.append({
                "id": documentary_case_id(minutes, language), "pipeline": "documentary", "suite": "longform",
                "language": language, "target_seconds": float(minutes * 60), "kind": "deterministic",
                "entrypoint": "make_longform.yml workflow_dispatch",
            })
    return rows


def _live_cases() -> list[dict[str, Any]]:
    live = [("daily_news", "news", "live news-to-video"), ("general_shorts", "shorts", "live topic-to-video")]
    rows = []
    for pipeline, suite, mode in live:
        for language in LANGUAGES:
            rows.append({
                "id": f"LIVE-{('NW' if suite == 'news' else 'SH')}-{LANGUAGE_TAGS[language]}",
                "pipeline": pipeline, "suite": suite, "language": language, "target_seconds": 60.0,
                "kind": "live", "entrypoint": mode,
            })
    for language in LANGUAGES:
        rows.append({
            "id": f"LIVE-DC-{LANGUAGE_TAGS[language]}", "pipeline": "documentary", "suite": "longform",
            "language": language, "target_seconds": 300.0, "kind": "live",
            "entrypoint": "live topic-to-research-to-video",
        })
    return rows


MATRIX_24: tuple[dict[str, Any], ...] = tuple(_suite_cases())
LIVE_9: tuple[dict[str, Any], ...] = tuple(_live_cases())
ALL_CASES: dict[str, dict[str, Any]] = {row["id"]: row for row in (*MATRIX_24, *LIVE_9)}

# Not an assert: -O must never be able to delete the rule that keeps the matrix honest.
if len(MATRIX_24) != 24 or len(LIVE_9) != 9:
    raise RuntimeError(f"acceptance matrix shape drifted: {len(MATRIX_24)} deterministic, {len(LIVE_9)} live "
                       f"(expected 24 and 9)")

# --- mandatory evidence artefacts (Mission 07) ---------------------------------------------------
#
# Each entry is (key, glob relative to the case directory, required). ``required`` is True for the
# artifacts that make a verdict auditable at all; optional ones are recorded when present so the evidence
# index shows what a given pipeline actually emits rather than what a spec hoped for.

# Each entry is (key, candidate patterns relative to the case directory, required). The first pattern of
# every item is the *canonical* bundle name that ``collect_case_evidence`` writes; the rest are the paths
# the raw pipeline directories use, so a build directory can also be graded directly without being copied
# first. Keeping one list means the spec and the collector cannot drift apart -- an earlier revision of
# this module wrote ``evidence/input_script.json`` while checking for ``evidence/input.*``, so every real
# pass it collected was graded as missing evidence.
EVIDENCE_ITEMS: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("commit_sha", ("evidence/commit.json",), True),
    ("configuration", ("evidence/configuration.json",), True),
    # Names below are read out of the engines that write them, not invented: the Shorts/News layouts come
    # from scripts/studio.py + core/news_private_release.py, and the documentary aliases come from
    # core/documentary_stage_gates.py, core/documentary_release_qa.py and the long-form writers in
    # core/pipeline.py. A tidy filename the pipeline never produces would downgrade every real pass to
    # PENDING_MEASUREMENTS, and a harness that manufactures its own blockers is worse than no harness.
    ("input_script", ("evidence/input_script.*", "reviewed_script.json", "request.json",
                     "shorts_script_draft.json", "reviewed_story.json", "script.json"), True),
    ("research_dossier", ("evidence/research_dossier.*", "research_dossier.json", "dossier.json",
                          "research_verification_report.json", "source_evidence_capture_report.json",
                          "research_source_text_audit.json"), False),
    ("narration", ("evidence/narration.*", "narration_scenes.json", "narration_synthesis_report.json",
                   "documentary_audio_contract.json"), True),
    ("word_timestamps", ("evidence/word_timestamps.*", "word_timestamps.json", "voice_timings.json",
                        "scene_timing.json"), False),
    ("storyboard", ("evidence/storyboard.*", "storyboard.json", "scene_plan.json",
                    "cinematic_shot_plan.json", "visual_style_bible.json"), False),
    ("visual_asset_manifest", ("evidence/visual_asset_manifest.*", "visual_asset_manifest.json",
                              "asset_manifest.json", "visual_coverage_report.json"), True),
    # Capability gap, recorded rather than papered over: the documentary engine has no separate animation
    # manifest (motion is described inside cinematic_shot_plan.json). Optional, so it never blocks a
    # verdict, and the readiness report lists it as a remaining risk instead of quietly claiming parity.
    ("animation_manifest", ("evidence/animation_manifest.*", "animation_manifest.json"), False),
    ("timeline", ("evidence/timeline.*", "timeline.json", "edit_decision_list.json", "edit_plan.json",
                  "documentary_finishing_report.json"), True),
    ("rendered_video", ("*.mp4", "evidence/*.mp4", "evidence/rendered_video_reference.json"), True),
    # ``qa_independent/report.json`` is where src/final_video_qa.validate actually writes its verdict, and
    # ``release_gate.json`` embeds the same object under "independent_qa". Naming a tidy file the pipeline
    # never produces would downgrade every real pass to PENDING_MEASUREMENTS -- a harness that manufactures
    # its own blockers is worse than one with no harness.
    # Only re-measuring verifiers belong here. core/documentary_release_qa.py re-probes the exact Stage 5
    # MP4 (hash, size binding, black/silence detection) instead of restating the pipeline's own opinion, so
    # it qualifies; quality_report.json and visual_review_report.json are the generator's self-assessment
    # and are deliberately excluded, because accepting them would let a producer grade its own homework.
    ("independent_qa_report", ("evidence/independent_qa_report.*", "qa_independent/report.json",
                               "release_gate.json", "shared_review_package/final_video_qa.json",
                               "final_video_qa.json", "documentary_release_qa.json"), True),
    ("repair_history", ("evidence/repair_history.*", "recovery_report.json"), True),
    # run_report.json is core/run_report.py's structured execution record; production_events.jsonl is the
    # stage-by-stage event stream. A documentary build used to write no log file at all (output lived only
    # in the transient Actions step log), which is why make_longform.yml now tees its build to build.log.
    ("execution_logs", ("evidence/execution_logs.*", "evidence/run.log", "run.log", "render.log",
                        "build.log", "run_report.json", "production_events.jsonl"), True),
    ("resource_usage", ("evidence/resources.json",), True),
    # Optional by design: a gate record is corroborating detail, and making it mandatory would let its
    # absence mask the items that actually certify the artifact.
    ("production_gates", ("evidence/production_gates.*", "gate.json", "production_scorecard.json"), False),
    ("verdict", ("evidence/verdict.json",), True),
)

PASSED, FAILED, BLOCKED, NOT_RUN, PENDING = "PASSED", "FAILED", "BLOCKED", "NOT_RUN", "PENDING_MEASUREMENTS"
VERDICTS = (PASSED, FAILED, BLOCKED, NOT_RUN, PENDING)

#: A case may only be recorded BLOCKED with one of these codes *and* the probe that measured it. Anything
#: else is an unverified excuse, and unverified excuses are exactly what this module exists to refuse.
BLOCKER_CODES = (
    "credential_absent", "egress_blocked", "provider_unreachable", "provider_quota_exhausted",
    "host_tool_missing", "runner_timeout", "upstream_service_unavailable",
)

# Providers whose absence genuinely blocks production execution, probed rather than assumed.
PROVIDER_HOSTS: dict[str, str] = {
    "edge_tts": "speech.platform.bing.com",
    "google_youtube": "www.googleapis.com",
    "model_weights": "huggingface.co",
    "nvidia_integrate": "integrate.api.nvidia.com",
    "groq": "api.groq.com",
    "gemini": "generativelanguage.googleapis.com",
    "pixabay_stock": "pixabay.com",
}
CREDENTIAL_ENV = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "GEMINI_API_KEY", "PIXABAY_API_KEY",
                  "GOQ_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS")

# Editing "production code" changes the revision for streak purposes; editing docs or tests does not.
PRODUCTION_PATHS = ("core", "src", "config", "scripts", "run.py", "run_daily.py", "requirements-ci.txt",
                    "requirements.txt", "requirements-dev.txt", "requirements-animation.txt",
                    "requirements-api.txt", ".github/workflows")


def _production_files(base: Path) -> list[str]:
    """Production-surface paths of this revision, from the index rather than the filesystem.

    ``git ls-files`` is what makes the digest a property of a *revision*: walking the working tree instead
    once included ``scripts/ci/media-tools/node_modules/**.json`` -- files an ``npm install`` created locally
    that no runner checkout contains -- so the same commit hashed to different digests on a sandbox and in
    CI. Two cycles that cannot be compared are two cycles that never satisfy the streak rule.
    """
    tracked_suffixes = {".py", ".yml", ".yaml", ".txt", ".json"}
    try:
        listing = subprocess.run(["git", "-C", str(base), "ls-files", "-z", "--", *PRODUCTION_PATHS],
                                 capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        listing = None
    if listing is not None and listing.returncode == 0 and listing.stdout:
        names = sorted(name.decode("utf-8", "replace") for name in listing.stdout.split(b"\x00") if name)
        chosen = [name for name in names
                  if Path(name).suffix in tracked_suffixes and (base / name).is_file()]
        if chosen:
            return chosen
    # No index (an exported tarball, a shallow archive): fall back to the filesystem, but still refuse
    # vendored trees, because their contents are not this repository's production code.
    excluded = {"__pycache__", "node_modules", ".venv", "venv", "dist", "build", ".pytest_cache"}
    found: list[str] = []
    for rel in PRODUCTION_PATHS:
        target = base / rel
        if target.is_dir():
            found.extend(path.relative_to(base).as_posix() for path in target.rglob("*")
                         if path.is_file() and path.suffix in tracked_suffixes
                         and not set(path.relative_to(base).parts) & excluded)
        elif target.is_file():
            found.append(rel)
    return sorted(found)


def production_code_digest(root: Path | None = None) -> dict[str, Any]:
    """A hash over the surface that produces videos, so a doc-only commit cannot mask a real change.

    The rule this serves is the mission's: "If production code changes, restart the consecutive-cycle
    count." Counting on ``git rev-parse HEAD`` would reset the streak for every README typo, which in
    practice means people start comparing cycles that are not comparable; counting on nothing at all means
    a streak can be built across a code change, which is worse.
    """
    base = Path(root) if root else ROOT
    entries = [(rel, hashlib.sha256((base / rel).read_bytes()).hexdigest()) for rel in _production_files(base)]
    digest = hashlib.sha256(repr(sorted(entries)).encode()).hexdigest()
    return {"digest": digest, "files": len(entries),
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def probe_providers(timeout: float = 4.0, hosts: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Measure what this environment can reach. Returns facts, never verdicts.

    TCP-connect only, no credentials and no request payload: the answer we need is whether the route exists,
    and a probe that sends anything would leak configuration into a network log we do not control.
    """
    targets = dict(hosts or PROVIDER_HOSTS)
    results: dict[str, dict[str, Any]] = {}
    for name, host in targets.items():
        state: dict[str, Any] = {"host": host, "reachable": False}
        try:
            with socket.create_connection((host, 443), timeout=timeout):
                state["reachable"] = True
        except OSError as exc:
            state["error"] = type(exc).__name__
        results[name] = state
    credentials = {name: bool(os.environ.get(name)) for name in CREDENTIAL_ENV}
    tools: dict[str, Any] = {}
    for tool in ("ffmpeg", "ffprobe", "python3"):
        path = _which(tool)
        tools[tool] = {"found": bool(path), "path": path}
    return {"providers": results, "credentials": credentials, "tools": tools,
            "reachable_providers": sorted(k for k, v in results.items() if v["reachable"]),
            "blocked_providers": sorted(k for k, v in results.items() if not v["reachable"]),
            "credentials_present": sorted(k for k, v in credentials.items() if v)}


def _which(tool: str) -> str | None:
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(directory) / tool
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


#: Candidate source locations per evidence item, tried in order. These are the paths the three real
#: pipelines write today; a spec that invents tidy filenames nobody produces would report every genuine
#: success as missing evidence, which is its own kind of lie.
EVIDENCE_SOURCES: dict[str, tuple[str, ...]] = {
    # Documentary names are read out of the writers, not guessed: core/documentary_stage_gates.py declares
    # the six-stage artifact contract and core/documentary_release_qa.py emits the re-measuring certificate.
    "input_script": ("evidence/input.json", "reviewed_script.json", "request.json",
                    "shorts_script_draft.json", "reviewed_story.json", "evidence/topic.txt",
                    "script.json"),
    "research_dossier": ("research_dossier.json", "dossier.json", "evidence/dossier.json",
                        "research/dossier.json", "research_verification_report.json",
                        "source_evidence_capture_report.json", "research_source_text_audit.json"),
    "narration": ("narration_scenes.json", "evidence/narration.json", "narration/narration_scenes.json",
                  "shared_review_package/narration_scenes.json", "narration_synthesis_report.json",
                  "documentary_audio_contract.json", "audio_production_report.json"),
    "word_timestamps": ("word_timestamps.json", "shared_review_package/word_timestamps.json",
                       "narration/*.words.json", "evidence/word_timestamps.json", "voice_timings.json"),
    "storyboard": ("storyboard.json", "scene_plan.json", "shared_review_package/storyboard.json",
                  "evidence/storyboard.json", "cinematic_shot_plan.json", "visual_style_bible.json"),
    "visual_asset_manifest": ("visual_asset_manifest.json", "asset_manifest.json", "assets/manifest.json",
                             "shared_review_package/visual_asset_manifest.json",
                             "visual_coverage_report.json"),
    # Capability gap kept visible: the documentary engine describes motion inside cinematic_shot_plan.json
    # and emits no separate animation manifest, so this item stays optional and the readiness report lists
    # it as a remaining risk instead of asserting parity that the code does not have.
    "animation_manifest": ("animation_manifest.json", "shared_review_package/animation_manifest.json"),
    # scene_timing.json is what core/pipeline.py writes for every Short (line ~1404) and what
    # scripts/ci/persist_build_evidence.py treats as production evidence; production_manifest.json carries
    # per-scene start/duration for the news engine. An earlier alias list named scenes_timed.json, which
    # only src/scene_repair.py writes, so a clean Shorts run reported a missing timeline that had existed
    # all along -- a harness bug that would have been mistaken for a production gap.
    "timeline": ("timeline.json", "scene_timing.json", "edit_decision_list.json", "edl.json",
                "shared_review_package/timeline.json", "edit_plan.json", "scenes_timed.json",
                "segment_renders.json", "production_manifest.json", "documentary_finishing_report.json"),
    # Only re-measuring verifiers qualify. documentary_release_qa.py re-probes the exact Stage 5 MP4
    # (sha256, size binding, black/silence detection); quality_report.json and visual_review_report.json are
    # the generator's self-assessment and are excluded, because accepting them would let a producer grade
    # its own homework.
    "independent_qa_report": ("qa_independent/report.json", "release_gate.json",
                             "shared_review_package/final_video_qa.json", "final_video_qa.json",
                             "documentary_release_qa.json"),
    # recovery_report.json is only written when a repair actually ran, so the per-subsystem repair records the
    # engine always leaves behind count too. A case with none of these has no repair history and must show up
    # as a gap rather than as a silently satisfied item.
    # repair/repair_report.json is the pipeline's own repair record (allowlisted by
    # scripts/ci/persist_build_evidence.py); recovery_report.json is written only when a repair pass runs.
    "repair_history": ("recovery_report.json", "repair/recovery_report.json", "repair/repair_report.json",
                      "shared_review_package/recovery_report.json", "picture_repair_report.json",
                      "script_repairs.json", "narration_repairs.json", "asset_replacements.json",
                      "manifest_rebind.json", "stage_checkpoint.json", "package_audit.json"),
    # evidence/*.log is matched before anything else because the harness's own verify/independent-QA
    # captures live there: those files are written by the acceptance steps themselves, so an engine cannot
    # satisfy the checklist by shipping a file it merely named run.log.
    # reproducibility_manifest.json (core/production_package.py) records the inputs, dependency and engine
    # selection that produced the artifact -- that is the configuration half of the evidence contract.
    "configuration": ("configuration.json", "reproducibility_manifest.json", "request.json"),
    # Stage gate records, kept as their own optional item rather than folded into independent QA: a stage
    # gate the same pipeline ran is not an independent verdict on the delivered file, and conflating them
    # would let a self-assessment satisfy the independence requirement.
    "production_gates": ("gate.json", "production_scorecard.json", "package_audit.json"),
    "execution_logs": ("evidence/*.log", "evidence/run.log", "run.log", "render.log", "build.log",
                       "run_report.json", "production_events.jsonl"),
}

#: An evidence copy must be bounded: a multi-hour documentary transcript is not evidence, it is an
#: artifact-cap problem, and the head plus tail of a log is what answers "why did it fail".
MAX_EVIDENCE_BYTES = 2 * 1024 * 1024
EVIDENCE_TAIL_BYTES = 512 * 1024
#: Renders above this stay in the pipeline's own video artifact and enter the bundle by hash reference.
MAX_VIDEO_COPY_BYTES = 64 * 1024 * 1024


def probe_media_seconds(path: Path, timeout: float = 30.0) -> dict[str, Any]:
    """Measure the delivered render with ffprobe instead of trusting the pipeline's own claim.

    Returns ``{"seconds": float | None, "error": str | None}``. A missing binary or an unreadable file is
    reported as an error string, never as a duration: a case with no measured runtime cannot be counted as
    a duration-band pass, and inventing one would be exactly the shortcut this harness exists to prevent.
    """
    try:
        from core.ffmpeg_utils import ffprobe_bin
        binary = ffprobe_bin()
    except Exception as exc:  # noqa: BLE001 - configuration problem must surface as an error, not a crash
        return {"seconds": None, "error": f"ffprobe unavailable: {type(exc).__name__}: {exc}"}
    try:
        completed = subprocess.run(
            [binary, "-v", "error", "-show_entries", "format=duration,size",
             "-of", "default=noprint_wrappers=1:nokey=0", str(path)],
            capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"seconds": None, "error": f"ffprobe failed: {type(exc).__name__}: {exc}"}
    if completed.returncode != 0:
        return {"seconds": None, "error": (completed.stderr or "ffprobe exited non-zero").strip()[:200]}
    fields: dict[str, str] = {}
    for line in completed.stdout.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            fields[key.strip()] = value.strip()
    try:
        seconds = float(fields.get("duration", ""))
    except (TypeError, ValueError):
        return {"seconds": None, "error": f"no parsable duration in ffprobe output: {fields!r}"}
    if not 0 < seconds < 24 * 3600:
        return {"seconds": None, "error": f"implausible duration {seconds}"}
    return {"seconds": seconds, "bytes": int(fields.get("size") or 0) or None, "error": None}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_bounded(source: Path, target: Path) -> int:
    """Copy at most ``MAX_EVIDENCE_BYTES`` from ``source`` to ``target``; return the copied length.

    Keeps the head and the tail of an oversized file and marks the omission inside the copy, so the bundle
    can never claim to hold a transcript that was actually dropped.
    """
    size = source.stat().st_size
    if size <= MAX_EVIDENCE_BYTES:
        payload = source.read_bytes()
    else:
        with source.open("rb") as stream:
            head = stream.read(MAX_EVIDENCE_BYTES - EVIDENCE_TAIL_BYTES)
            stream.seek(max(0, size - EVIDENCE_TAIL_BYTES))
            tail = stream.read(EVIDENCE_TAIL_BYTES)
        marker = (f"\n[... {size - len(head) - len(tail):,} bytes omitted by the evidence cap of "
                  f"{MAX_EVIDENCE_BYTES:,} bytes ...]\n").encode("utf-8")
        payload = head + marker + tail
    target.write_bytes(payload)
    return len(payload)



#: Allowed runtime deviation from the requested duration. Matches the band the phase8 verify steps already
#: assert, so the ledger cannot accept a render the job itself would reject (or vice versa).
DURATION_BAND = 0.25

#: Only these environment keys may be recorded as "configuration". CI hands these jobs live provider
#: credentials, so an unfiltered env dump into an evidence artifact would be a secret leak with a
#: retention policy. Everything else is dropped, and the test suite proves it stays dropped.
CONFIG_ENV_ALLOWLIST = ("TTS_ENGINE", "TTS_REQUIRE_ENGINE", "TTS_VOICE", "PHASE8_CASE", "PHASE8_CYCLE",
                       "PHASE8_TARGET", "STUDIO_MODE", "DOCUMENTARY_CATEGORY", "CHANNEL_PROFILE",
                       "SCENE_REPAIR_ATTEMPTS", "RENDER_CAPACITY_PROFILE", "PYTHONUNBUFFERED",
                       "GITHUB_RUN_ID", "GITHUB_JOB", "RUNNER_OS")
SECRET_LOOKALIKES = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|OAUTH|ACCESS)$", re.I)


#: How many files a recursive evidence lookup may inspect before giving up on a pattern.
_RECURSIVE_SCAN_LIMIT = 20_000

#: Directories inside a build tree that are never evidence and are too large to walk.
_SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "cache", ".cache", "ms-playwright"}


def _find_first(root: Path, patterns: tuple[str, ...]) -> Path | None:
    """Resolve a pattern under ``root``: exact match first, then a bounded recursive search.

    A pattern without a separator (``production_manifest.json``) also has to be found when the engine wrote
    it one directory down -- which is how the Shorts and News pipelines lay out a job. Shallowest wins, then
    newest, so the choice is deterministic and cannot drift between runs; the scan stops after
    ``_RECURSIVE_SCAN_LIMIT`` files so a pathological build directory slows nothing.
    """
    for pattern in patterns:
        matches = sorted(path for path in root.glob(pattern) if path.is_file())
        if matches:
            return matches[0]
        if "/" in pattern or "*" in pattern:
            continue  # an explicit path or glob is already positional; guessing elsewhere would be wrong
        candidates: list[tuple[int, float, Path]] = []
        scanned = 0
        for path in root.rglob(pattern):
            if scanned > _RECURSIVE_SCAN_LIMIT:
                break
            scanned += 1
            if not path.is_file() or any(part in _SKIP_DIRS for part in path.parts):
                continue
            candidates.append((len(path.relative_to(root).parts), path.stat().st_mtime, path))
        if candidates:
            candidates.sort(key=lambda item: (item[0], -item[1]))
            return candidates[0][2]
    return None


def collect_case_evidence(case: str, bundle_dir: Path, build_dirs: Sequence[Path] | None = None,
                          *, video: Path | None = None, measured_seconds: float | None = None,
                          verdict: str = PASSED, detail: str = "", git_sha: str = "") -> dict[str, Any]:
    """Assemble the mandatory evidence bundle for one acceptance case from what the pipeline produced.

    The bundle is deliberately a copy: an evidence index that points at a working directory which the next
    build will overwrite is not evidence. Each artefact is hashed when it is recorded, so a later edit to
    the source tree cannot quietly change what a past verdict appears to have proven.
    """
    if case not in ALL_CASES:
        raise ValueError(f"unknown acceptance case {case!r}")
    definition = ALL_CASES[case]
    bundle = Path(bundle_dir)
    (bundle / "evidence").mkdir(parents=True, exist_ok=True)
    sources = [Path(d) for d in (build_dirs or []) if Path(d).is_dir()] + [bundle]
    copied: dict[str, str] = {}
    for key, patterns in EVIDENCE_SOURCES.items():
        for source_dir in sources:
            found = _find_first(source_dir, patterns)
            if found is None:
                continue
            suffix = found.suffix or ".bin"
            target = bundle / "evidence" / f"{key}{suffix}"
            if not target.is_file():
                _copy_bounded(found, target)
            copied[key] = found.relative_to(source_dir).as_posix() if found.is_relative_to(source_dir) \
                          else found.name
            break

    if video is None:
        # The raw news timeline can exceed the subtitled mix in bytes.
        # Bind evidence to the packaged delivery, never to an intermediate.
        deliveries = {}
        for source_dir in sources:
            for manifest in source_dir.rglob("production_manifest.json"):
                if manifest.parent.name != "shared_review_package":
                    continue
                record = json.loads(manifest.read_text(encoding="utf-8")).get("video") or {}
                if not record.get("file") or not record.get("sha256"):
                    continue
                path = (manifest.parent / record["file"]).resolve()
                if (not path.is_relative_to(manifest.parent.resolve()) or not path.is_file()
                        or path.suffix.lower() != ".mp4" or _sha256_file(path) != record["sha256"]):
                    raise ValueError("Delivered video differs from its review manifest")
                deliveries[record["sha256"]] = path
        if len(deliveries) > 1:
            raise ValueError("Multiple different review deliveries for one case")
        if deliveries:
            video = next(iter(deliveries.values()))
        elif case.startswith("NW-"):
            # Failed news renders can have a review copy without a package.
            video = next((p for folder in sources for p in folder.rglob("review_short.mp4")
                          if p.is_file() and p.stat().st_size), None)
        else:
            candidates = [found for source_dir in sources for found in source_dir.rglob("*.mp4")
                          if found.is_file() and found.stat().st_size > 0]
            video = max(candidates, key=lambda path: path.stat().st_size) if candidates else None
    video_by_reference = False
    if measured_seconds is None and video is not None and Path(video).is_file():
        # Nobody supplied a measurement: derive it from the delivered render. A documentary case has no
        # result.json the way Shorts/News do, and a verdict without a measured runtime cannot be checked
        # against the duration band, so the render itself becomes the instrument.
        probe = probe_media_seconds(Path(video))
        if probe.get("seconds"):
            measured_seconds = round(float(probe["seconds"]), 2)
        (bundle / "evidence" / "media_probe.json").write_text(
            json.dumps({"source": str(video), **probe}, indent=2) + "\n", encoding="utf-8")
    if video is not None and Path(video).is_file():
        source = Path(video)
        if source.stat().st_size <= MAX_VIDEO_COPY_BYTES:
            target = bundle / source.name
            if not target.is_file():
                target.write_bytes(source.read_bytes())
            copied["rendered_video"] = source.name
        else:
            # A 30-minute render can exceed the artifact budget, and duplicating it inside the evidence
            # bundle would either blow the upload or force a silent drop. Instead the bundle stores a
            # streaming SHA-256 of the exact file plus its size and the artifact that carries it, so the
            # verdict stays bound to one specific MP4 that a reviewer can fetch and compare the hash of.
            target = bundle / "evidence" / "rendered_video_reference.json"
            if not target.is_file():
                target.write_text(json.dumps({
                    "path": str(source), "bytes": source.stat().st_size, "sha256": _sha256_file(source),
                    "retained_in": "the pipeline's own video artifact for this run",
                    "note": "render too large to copy into the bundle; bound by hash",
                }, indent=2) + "\n", encoding="utf-8")
            copied["rendered_video"] = "evidence/rendered_video_reference.json"
            video_by_reference = True

    if not git_sha:
        # Every subprocess call in this repository carries a time limit (tests/test_runtime_limits.py): a
        # hung git must not stall the acceptance step that a whole CI job depends on.
        try:
            git = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True,
                                 text=True, timeout=20, check=False)
            git_sha = git.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            git_sha = ""
    sha = git_sha or "unknown"
    digest = production_code_digest()
    (bundle / "evidence" / "commit.json").write_text(json.dumps(
        {"sha": sha, "branch": os.environ.get("GITHUB_REF_NAME", ""), "production_code_digest": digest,
         "collected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=2) + "\n",
        encoding="utf-8")
    configuration = {name: os.environ[name] for name in CONFIG_ENV_ALLOWLIST if name in os.environ}
    leaked = [name for name in configuration if SECRET_LOOKALIKES.search(name)]
    if leaked:
        raise ValueError(f"configuration allowlist must never capture {leaked}")
    (bundle / "evidence" / "configuration.json").write_text(json.dumps(
        {"environment": configuration, "case": definition}, indent=2) + "\n", encoding="utf-8")
    usage: dict[str, Any] = {"cpus": os.cpu_count(), "hostname": socket.gethostname()}
    try:
        usage["memory_total_bytes"] = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        usage["memory_total_bytes"] = None
    try:
        usage["disk_free_bytes"] = shutil.disk_usage(str(ROOT)).free
    except OSError:
        usage["disk_free_bytes"] = None
    (bundle / "evidence" / "resources.json").write_text(json.dumps(usage, indent=2) + "\n", encoding="utf-8")
    (bundle / "evidence" / "verdict.json").write_text(json.dumps(
        {"case": case, "verdict": verdict, "measured_seconds": measured_seconds,
         "target_seconds": definition["target_seconds"], "detail": detail[:500]}, indent=2) + "\n",
        encoding="utf-8")
    return {"case": case, "bundle": str(bundle), "copied": copied, "video_by_reference": video_by_reference,
            # Returned so a duration derived from the render reaches the ledger row; without this the probe
            # lands in the bundle but the row still reads measured=None.
            "measured_seconds": measured_seconds, "verification": verify_evidence(bundle)}


def verify_evidence(case_dir: Path) -> dict[str, Any]:
    """Hash the mandatory artefacts. Absent or empty required evidence turns a pass into pending.

    Every item is resolved against its candidate patterns in order, so the canonical bundle name wins and
    a raw pipeline directory can still be graded directly. A required artefact that exists but holds zero
    bytes counts as missing and is reported separately in ``empty_required``.
    """
    found: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    optional_missing: list[str] = []
    empty: list[str] = []
    for key, patterns, required in EVIDENCE_ITEMS:
        matches: list[Path] = []
        for pattern in patterns:
            matches = sorted(case_dir.glob(pattern)) if case_dir.is_dir() else []
            if matches:
                break
        if not matches:
            (missing if required else optional_missing).append(key)
            continue
        target = matches[0]
        size = target.stat().st_size
        if size == 0 and required:
            # An empty file with the right name is not evidence. Treating it as such would let a run
            # satisfy the checklist by touching files, which is the shortcut this function exists to block.
            empty.append(key)
            missing.append(key)
            continue
        found[key] = {"path": target.relative_to(case_dir).as_posix(), "bytes": size,
                      "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
    return {"evidence": found, "missing_required": missing, "missing_optional": optional_missing,
            "empty_required": empty, "complete": not missing}


# --- ledger --------------------------------------------------------------------------------------

def record_case(ledger_path: Path | None, *, case: str, cycle: int, verdict: str,
                commit_sha: str, detail: str = "", blocker_code: str = "", blocker_evidence: str = "",
                case_dir: Path | None = None, measured_seconds: float | None = None,
                score: float | None = None, digest: dict[str, Any] | None = None,
                now: str | None = None) -> dict[str, Any]:
    """Append one verdict. Guard rails here are the point, not incidental.

    ``BLOCKED`` without a known code and the probe output that justifies it is refused, as is a verdict for
    an unknown case id, so a typo cannot quietly add a row that no matrix definition supports.
    """
    if case not in ALL_CASES:
        raise ValueError(f"unknown acceptance case {case!r}; the matrix is the only source of ids")
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}")
    if verdict == BLOCKED:
        if blocker_code not in BLOCKER_CODES:
            raise ValueError(f"BLOCKED requires one of {', '.join(BLOCKER_CODES)}")
        if not blocker_evidence.strip():
            raise ValueError("BLOCKED requires the measured evidence that justifies it (preflight output, "
                             "provider error, tool probe); an unverified excuse is not a blocker")
    if verdict == PASSED and case_dir is not None:
        evidence = verify_evidence(Path(case_dir))
        if not evidence["complete"]:
            verdict = PENDING
            detail = (f"downgraded from PASSED: required evidence missing "
                      f"({', '.join(evidence['missing_required'])})")
    if verdict == PASSED:
        # Duration is part of "professional output", and a green job proves nothing about it. A documentary
        # case that rendered 12 seconds for a 10-minute target must not enter the ledger as a pass: without
        # this gate, make_longform.yml -- which has no inline duration assertion the way the phase8 jobs do
        # -- would accept any non-empty MP4 the engine happened to produce.
        target = ALL_CASES[case]["target_seconds"]
        if measured_seconds is None:
            if ALL_CASES[case]["kind"] == "deterministic":
                verdict = PENDING
                detail = (detail + "; " if detail else "") + \
                    "downgraded from PASSED: no measured runtime for the delivered render"
        elif target and not (1 - DURATION_BAND) * target <= float(measured_seconds) <= (1 + DURATION_BAND) * target:
            verdict = FAILED
            low, high = (1 - DURATION_BAND) * target, (1 + DURATION_BAND) * target
            detail = (detail + "; " if detail else "") + (
                f"delivered {float(measured_seconds):.1f}s against a {target:.0f}s target "
                f"(band {low:.0f}-{high:.0f}s)")
    row = {"schema_version": SCHEMA_VERSION, "case": case, "cycle": int(cycle), "verdict": verdict,
           "commit_sha": commit_sha, "detail": detail[:400], "measured_seconds": measured_seconds,
           "target_seconds": ALL_CASES[case]["target_seconds"],
           "score": score, "blocker_code": blocker_code, "blocker_evidence": blocker_evidence[:400],
           "case_dir": str(case_dir) if case_dir else None, "pipeline": ALL_CASES[case]["pipeline"],
           "kind": ALL_CASES[case]["kind"], "recorded_at": now or time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                                time.gmtime())}
    row.update(digest or production_code_digest())
    if ledger_path is not None:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def load_ledger(ledger_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not ledger_path.is_file():
        return rows
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("case") in ALL_CASES:
            rows.append(data)
    return rows


def derive_cycles(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Group ledger rows into cycles and work out how many consecutive ones were fully green.

    A cycle is qualified when every deterministic case in it is PASSED *and* every row shares one
    production-code digest with the previously qualified cycle. Two failure modes are reported separately
    because they need opposite responses: a case that failed is a software defect, while a cycle recorded
    under a different digest is simply not comparable and restarts the count.
    """
    deterministic = [row for row in rows if row.get("kind", "deterministic") == "deterministic"]
    by_cycle: dict[int, list[dict[str, Any]]] = {}
    for row in deterministic:
        by_cycle.setdefault(int(row.get("cycle") or 0), []).append(row)
    cycles: list[dict[str, Any]] = []
    for cycle in sorted(by_cycle):
        cycle_rows = sorted(by_cycle[cycle], key=lambda r: str(r.get("case")))
        latest: dict[str, dict[str, Any]] = {}
        for row in cycle_rows:
            latest[str(row.get("case"))] = row      # last write wins: a re-run supersedes its attempt
        rows_out = list(latest.values())
        digests = sorted({str(row.get("digest") or "") for row in rows_out})
        passed = [row for row in rows_out if row.get("verdict") == PASSED]
        blocked = [row for row in rows_out if row.get("verdict") == BLOCKED]
        failed = [row for row in rows_out if row.get("verdict") not in {PASSED, BLOCKED}]
        cycles.append({
            "cycle": cycle, "cases_recorded": len(rows_out), "cases_required": len(MATRIX_24),
            "passed": len(passed), "blocked": [str(row["case"]) for row in blocked],
            "not_green": sorted(str(row["case"]) for row in failed),
            "digests": digests, "qualified": len(passed) == len(MATRIX_24) and len(digests) == 1,
            "commit_shas": sorted({str(row.get("commit_sha") or "") for row in rows_out}),
        })
    streak = 0
    previous_digest: str | None = None
    break_reason = ""
    for entry in cycles:
        if not entry["qualified"]:
            if not break_reason:
                break_reason = (f"cycle {entry['cycle']}: {len(entry['not_green'])} case(s) not green, "
                                f"{len(entry['blocked'])} blocked" if entry["not_green"] or entry["blocked"]
                                else f"cycle {entry['cycle']}: mixed production digests")
            if entry["not_green"] or entry["blocked"]:
                streak, previous_digest = 0, None
            continue
        digest = entry["digests"][0]
        if previous_digest is not None and digest != previous_digest:
            streak = 1
            break_reason = break_reason or (f"cycle {entry['cycle']}: production code changed "
                                           f"({previous_digest[:12]} -> {digest[:12]}), streak restarted")
        else:
            streak += 1
        previous_digest = digest
    return {"cycles": cycles, "consecutive_qualified_cycles": streak, "target_cycles": 3,
            "first_unqualified_reason": break_reason}


def evaluate(ledger_path: Path | None = None, *, rows: list[dict[str, Any]] | None = None,
             preflight: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Full readiness verdict: matrix coverage, live cases, cycles, evidence, and what blocks certification."""
    ledger_rows = rows if rows is not None else (load_ledger(Path(ledger_path)) if ledger_path else [])
    cycle_report = derive_cycles(ledger_rows)
    latest: dict[str, dict[str, Any]] = {}
    for row in sorted(ledger_rows, key=lambda r: (int(r.get("cycle") or 0), str(r.get("recorded_at") or ""))):
        latest[str(row["case"])] = row

    per_case: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for case_id_, definition in ALL_CASES.items():
        row = latest.get(case_id_)
        verdict = str(row["verdict"]) if row else NOT_RUN
        entry = {"id": case_id_, "pipeline": definition["pipeline"], "kind": definition["kind"],
                 "language": definition["language"], "target_seconds": definition["target_seconds"],
                 "verdict": verdict, "cycle": int(row["cycle"]) if row else None,
                 "detail": (row or {}).get("detail", ""), "blocker_code": (row or {}).get("blocker_code", ""),
                 "commit_sha": (row or {}).get("commit_sha"), "digest": (row or {}).get("digest"),
                 "evidence": None}
        if row and row.get("case_dir"):
            entry["evidence"] = verify_evidence(Path(str(row["case_dir"])))
            if verdict == PASSED and not entry["evidence"]["complete"]:
                entry["verdict"] = PENDING
                entry["detail"] = (f"downgraded: required evidence missing "
                                   f"({', '.join(entry['evidence']['missing_required'])})")
        if entry["verdict"] == BLOCKED:
            blocked.append({"id": case_id_, "blocker_code": entry["blocker_code"],
                            "evidence": (row or {}).get("blocker_evidence", "")})
        per_case.append(entry)

    counts = {verdict: sum(1 for e in per_case if e["verdict"] == verdict) for verdict in VERDICTS}
    deterministic_green = sum(1 for e in per_case
                              if e["kind"] == "deterministic" and e["verdict"] == PASSED)
    live_green = sum(1 for e in per_case if e["kind"] == "live" and e["verdict"] == PASSED)
    per_pipeline = {pipeline: {
        "cases": sum(1 for e in per_case if e["pipeline"] == pipeline),
        "passed": sum(1 for e in per_case if e["pipeline"] == pipeline and e["verdict"] == PASSED),
        "blocked": sum(1 for e in per_case if e["pipeline"] == pipeline and e["verdict"] == BLOCKED),
    } for pipeline in PIPELINES}

    blockers: list[str] = []
    if cycle_report["consecutive_qualified_cycles"] < 3:
        blockers.append(f"only {cycle_report['consecutive_qualified_cycles']}/3 consecutive qualified "
                        f"cycles on an unchanged production revision "
                        f"({cycle_report['first_unqualified_reason'] or 'no cycles recorded'})")
    if deterministic_green < len(MATRIX_24):
        blockers.append(f"{deterministic_green}/{len(MATRIX_24)} deterministic cases currently PASSED")
    if live_green < len(LIVE_9):
        blockers.append(f"{live_green}/{len(LIVE_9)} live end-to-end cases currently PASSED")
    for pipeline, info in per_pipeline.items():
        if info["passed"] == 0:
            blockers.append(f"pipeline {pipeline} has no passing case at all")
    evidence_missing = [e["id"] for e in per_case
                        if e["verdict"] == PASSED and e["evidence"] and not e["evidence"]["complete"]]
    if evidence_missing:
        blockers.append(f"evidence incomplete for {', '.join(evidence_missing[:6])}")

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "target_score": TARGET_SCORE,
        "matrix": {"deterministic": len(MATRIX_24), "live": len(LIVE_9),
                   "executions_required": len(MATRIX_24) * 3 + len(LIVE_9)},
        "counts": counts,
        "per_pipeline": per_pipeline,
        "cycles": cycle_report,
        "cases": per_case,
        "blocked_cases": blocked,
        "preflight": dict(preflight or {}),
        "blockers": blockers,
        "certified_ready": not blockers,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# Production acceptance report", ""]
    lines.append(f"- **Certified ready:** `{report['certified_ready']}`")
    lines.append(f"- **Deterministic cases:** {report['matrix']['deterministic']} per cycle x 3 cycles; "
                 f"**live cases:** {report['matrix']['live']}; "
                 f"**required successful executions:** {report['matrix']['executions_required']}")
    counts = report["counts"]
    lines.append(f"- **Latest verdict per case:** PASSED {counts[PASSED]} | FAILED {counts[FAILED]} | "
                 f"BLOCKED {counts[BLOCKED]} | PENDING {counts[PENDING]} | NOT_RUN {counts[NOT_RUN]}")
    cycles = report["cycles"]
    lines.append(f"- **Consecutive qualified cycles:** "
                 f"{cycles['consecutive_qualified_cycles']}/{cycles['target_cycles']}"
                 + (f" ({cycles['first_unqualified_reason']})" if cycles["first_unqualified_reason"] else ""))
    lines += ["", "## Pipelines", "", "| Pipeline | Cases | Passed | Blocked |", "|---|---:|---:|---:|"]
    for pipeline, info in report["per_pipeline"].items():
        lines.append(f"| `{pipeline}` | {info['cases']} | {info['passed']} | {info['blocked']} |")
    if report["blocked_cases"]:
        lines += ["", "## Infrastructure blockers (not counted as passes)", "",
                  "| Case | Blocker | Measured evidence |", "|---|---|---|"]
        for row in report["blocked_cases"]:
            lines.append(f"| `{row['id']}` | `{row['blocker_code']}` | {row['evidence'][:160]} |")
    lines += ["", "## Cases", "", "| Case | Pipeline | Kind | Language | Target | Verdict | Detail |",
              "|---|---|---|---|---:|---|---|"]
    for entry in report["cases"]:
        lines.append(f"| `{entry['id']}` | `{entry['pipeline']}` | {entry['kind']} | {entry['language']} | "
                     f"{entry['target_seconds']:.0f}s | `{entry['verdict']}` | {entry['detail'][:120]} |")
    lines += ["", "## What still blocks certification", ""]
    for blocker in report["blockers"] or ["none"]:
        lines.append(f"- {blocker}")
    return "\n".join(lines) + "\n"


def write_report(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    jpath = out / "production_acceptance_report.json"
    mpath = out / "production_acceptance_report.md"
    jpath.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mpath.write_text(render_markdown(report), encoding="utf-8")
    return jpath, mpath


def record_verdict(ledger: Path, *, case: str, cycle: int, verdict: str, build_dirs: list[Path],
                   bundle: Path, commit_sha: str = "", result_json: Path | None = None,
                   detail: str = "", blocker_code: str = "", blocker_evidence: str = "",
                   annotate: bool = True) -> dict[str, Any]:
    """The single call a CI job makes: assemble evidence, record the verdict, annotate the outcome.

    Deliberately one entry point. Two steps in a workflow can disagree with each other, and an operator
    without log access (this sandbox cannot reach the log host) reads only the annotation, so the
    annotation has to be produced by the same code that wrote the ledger row.
    """
    measured: Any = None
    if result_json is not None and Path(result_json).is_file():
        payload = _load_json(Path(result_json)) or {}
        measured = payload.get("measured_seconds")
        detail = detail or str(payload.get("detail") or "")
    summary = collect_case_evidence(case, bundle, build_dirs, measured_seconds=measured,
                                   verdict=verdict, detail=detail, git_sha=commit_sha)
    row = record_case(ledger, case=case, cycle=cycle, verdict=verdict, commit_sha=commit_sha,
                      detail=detail, blocker_code=blocker_code, blocker_evidence=blocker_evidence,
                      case_dir=bundle, measured_seconds=summary.get("measured_seconds", measured))
    if annotate:
        missing = summary["verification"]["missing_required"]
        print(f"::notice::ACCEPTANCE_CASE id={row['case']} cycle={row['cycle']} verdict={row['verdict']} "
              f"sha={str(row['commit_sha'])[:7]} digest={str(row['digest'])[:12]} "
              f"measured={row['measured_seconds']} blocker={row['blocker_code'] or '-'} "
              f"evidence_missing={','.join(missing) or '-'}")
        if missing:
            print(f"::warning::ACCEPTANCE_EVIDENCE case={case} missing={','.join(missing)}")
    return {"ledger_row": row, "evidence": summary}


def selfcheck() -> int:
    """Prove the guard rails refuse the shortcuts, without touching a real ledger."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        ledger = Path(tmp) / LEDGER_NAME
        digest = production_code_digest()
        failures: list[str] = []
        try:
            record_case(ledger, case="NO-SUCH-CASE", cycle=1, verdict=PASSED, commit_sha="x",
                        digest=digest)
            failures.append("an unknown case id was accepted")
        except ValueError:
            pass
        try:
            record_case(ledger, case="SH-30-EN", cycle=1, verdict=BLOCKED, commit_sha="x",
                        blocker_code="because_i_said_so", blocker_evidence="trust me", digest=digest)
            failures.append("an invented blocker code was accepted")
        except ValueError:
            pass
        try:
            record_case(ledger, case="SH-30-EN", cycle=1, verdict=BLOCKED, commit_sha="x",
                        blocker_code="egress_blocked", blocker_evidence="   ", digest=digest)
            failures.append("a blocker with no evidence was accepted")
        except ValueError:
            pass
        record_case(ledger, case="SH-30-EN", cycle=1, verdict=PASSED, commit_sha="a" * 40,
                    digest=digest, case_dir=Path(tmp) / "empty")
        rows = load_ledger(ledger)
        graded = evaluate(rows=rows)
        downgraded = [e for e in graded["cases"] if e["id"] == "SH-30-EN"][0]
        if downgraded["verdict"] != PENDING:
            failures.append(f"a pass with no evidence stayed a pass ({downgraded['verdict']})")
        # a production change must restart the streak rather than silently continue it
        other = dict(digest)
        other["digest"] = hashlib.sha256(b"different code").hexdigest()
        mixed = []
        for cycle, dig in ((1, digest), (2, digest), (3, other)):
            for case in MATRIX_24:
                mixed.append({"case": case["id"], "cycle": cycle, "verdict": PASSED, "kind": "deterministic",
                              "pipeline": case["pipeline"], "digest": dig["digest"], "commit_sha": "x"})
        derived = derive_cycles(mixed)
        if derived["consecutive_qualified_cycles"] != 1:
            failures.append(f"a production change did not restart the streak "
                            f"({derived['consecutive_qualified_cycles']})")
        clean = []
        for cycle in (1, 2, 3):
            for case in MATRIX_24:
                clean.append({"case": case["id"], "cycle": cycle, "verdict": PASSED, "kind": "deterministic",
                              "pipeline": case["pipeline"], "digest": digest["digest"], "commit_sha": "x"})
        if derive_cycles(clean)["consecutive_qualified_cycles"] != 3:
            failures.append("three identical green cycles did not count as 3")
        for problem in failures:
            print(f"SELFCHECK FAILED: {problem}")
        print(f"selfcheck: matrix={len(MATRIX_24)}+{len(LIVE_9)} cases, "
              f"digest files={digest['files']}, verdicts={VERDICTS}")
        return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    """Exposed as a function so the CI wiring can be tested against the real flag set."""
    parser = argparse.ArgumentParser(description="Production acceptance matrix, ledger and readiness rule")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("digest", help="print the production-code digest for this checkout")
    pre = sub.add_parser("preflight", help="measure provider/credential/tool availability")
    pre.add_argument("--json-out", type=Path, default=None)
    rec = sub.add_parser("record", help="append one case verdict to the ledger")
    rec.add_argument("--ledger", type=Path, default=ROOT / "build" / LEDGER_NAME)
    rec.add_argument("--case", required=True)
    rec.add_argument("--cycle", type=int, required=True)
    rec.add_argument("--verdict", required=True, choices=VERDICTS)
    rec.add_argument("--commit-sha", default="")
    rec.add_argument("--detail", default="")
    rec.add_argument("--blocker-code", default="")
    rec.add_argument("--blocker-evidence", default="")
    rec.add_argument("--case-dir", type=Path, default=None)
    rec.add_argument("--measured-seconds", type=float, default=None)
    rec.add_argument("--score", type=float, default=None)
    col = sub.add_parser("collect", help="assemble the mandatory evidence bundle for one case")
    col.add_argument("--case", required=True)
    col.add_argument("--bundle", type=Path, required=True)
    col.add_argument("--build-dir", type=Path, action="append", default=[],
                     help="repeatable: a directory the pipeline wrote into (build/job_*, the case out dir)")
    col.add_argument("--video", type=Path, default=None)
    col.add_argument("--measured-seconds", type=float, default=None)
    col.add_argument("--verdict", default=PASSED, choices=VERDICTS)
    col.add_argument("--detail", default="")
    col.add_argument("--git-sha", default="")
    ver = sub.add_parser("verdict", help="CI entry point: collect evidence, record, and annotate one case")
    ver.add_argument("--ledger", type=Path, default=ROOT / "build" / LEDGER_NAME)
    ver.add_argument("--case", required=True)
    ver.add_argument("--cycle", type=int, required=True)
    ver.add_argument("--verdict", required=True, choices=VERDICTS)
    ver.add_argument("--build-dir", type=Path, action="append", default=[])
    ver.add_argument("--bundle", type=Path, default=None)
    ver.add_argument("--result-json", type=Path, default=None)
    ver.add_argument("--detail", default="")
    ver.add_argument("--blocker-code", default="")
    ver.add_argument("--blocker-evidence", default="")
    ver.add_argument("--commit-sha", default=os.environ.get("GITHUB_SHA", ""))
    ver.add_argument("--no-annotate", action="store_true")
    rep = sub.add_parser("report", help="aggregate the ledger into the readiness report")
    rep.add_argument("--ledger", type=Path, default=ROOT / "build" / LEDGER_NAME)
    rep.add_argument("--preflight", type=Path, default=None)
    rep.add_argument("--output-dir", type=Path, default=ROOT / "build" / "acceptance")
    rep.add_argument("--annotate", action="store_true",
                     help="emit each case verdict as a ::notice:: line, so an operator without log access "
                          "can read the outcome from the checks API")
    sub.add_parser("selfcheck", help="prove the guard rails refuse the shortcuts")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "digest":
        print(json.dumps(production_code_digest(), indent=2))
        return 0
    if args.command == "preflight":
        result = probe_providers()
        text = json.dumps(result, indent=2)
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    if args.command == "verdict":
        bundle = args.bundle or (args.ledger.parent / "evidence" / f"{args.case}-cycle{args.cycle}")
        result = record_verdict(args.ledger, case=args.case, cycle=args.cycle, verdict=args.verdict,
                               build_dirs=args.build_dir, bundle=bundle, commit_sha=args.commit_sha,
                               result_json=args.result_json, detail=args.detail,
                               blocker_code=args.blocker_code, blocker_evidence=args.blocker_evidence,
                               annotate=not args.no_annotate)
        print(json.dumps({"verdict": result["ledger_row"]["verdict"],
                          "missing_required": result["evidence"]["verification"]["missing_required"]},
                         indent=2))
        return 0
    if args.command == "collect":
        summary = collect_case_evidence(args.case, args.bundle, args.build_dir, video=args.video,
                                       measured_seconds=args.measured_seconds, verdict=args.verdict,
                                       detail=args.detail, git_sha=args.git_sha)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        missing = summary["verification"]["missing_required"]
        if missing:
            print(f"::warning::ACCEPTANCE_EVIDENCE case={args.case} missing={','.join(missing)}")
        return 0
    if args.command == "record":
        row = record_case(args.ledger, case=args.case, cycle=args.cycle, verdict=args.verdict,
                          commit_sha=args.commit_sha, detail=args.detail, blocker_code=args.blocker_code,
                          blocker_evidence=args.blocker_evidence, case_dir=args.case_dir,
                          measured_seconds=args.measured_seconds, score=args.score)
        print(json.dumps({k: row[k] for k in ("case", "cycle", "verdict", "digest", "detail")}, indent=2))
        return 0
    if args.command == "report":
        preflight = _load_json(args.preflight) if args.preflight and args.preflight.is_file() else None
        report = evaluate(args.ledger, preflight=preflight)
        jpath, mpath = write_report(report, args.output_dir)
        if args.annotate:
            for entry in report["cases"]:
                print(f"::notice::ACCEPTANCE_CASE id={entry['id']} verdict={entry['verdict']} "
                      f"cycle={entry['cycle']} sha={str(entry['commit_sha'])[:7]} "
                      f"blocker={entry['blocker_code'] or '-'}")
            print(f"::notice::ACCEPTANCE_SUMMARY consecutive_qualified_cycles="
                  f"{report['cycles']['consecutive_qualified_cycles']} passed={report['counts'][PASSED]} "
                  f"blocked={report['counts'][BLOCKED]} certified_ready={report['certified_ready']}")
        print(f"Wrote {jpath} and {mpath} (ready={report['certified_ready']}, "
              f"cycles={report['cycles']['consecutive_qualified_cycles']}/3, "
              f"blocked={report['counts'][BLOCKED]})")
        return 0 if report["certified_ready"] else 1
    return selfcheck()


if __name__ == "__main__":
    raise SystemExit(main())
