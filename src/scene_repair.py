"""Mission 06: classify a defect, repair the scene that caused it, revalidate, and stop honestly.

Where this sits
---------------
Mission 05 (``src/final_video_qa.py``) measures a finished artifact and refuses to publish it when a
critical finding remains. This module consumes those findings and *does something about them* -- and
its whole design follows from one constraint the existing code already encodes:

* ``core/recovery.py`` resumes a **job** from its stage checkpoint, bounded by
  ``BUILD_RECOVERY_ATTEMPTS``. It never looks at a scene.
* ``core/editor_longform.py`` caches every rendered segment under a hash-verified sidecar
  (``lseg{i}.key``, ``schema`` 2, ``segment_sha256``) and reuses it when the caller supplies a
  persistent ``work_dir`` -- so re-rendering one scene is already possible, and cheap.

The missing piece was the thing between them: a defect taxonomy tied to measured QA output, a mapping
from class to a specific repair action, dependency-aware invalidation so a narration fix doesn't leave
stale captions standing, and a hard stop when a repair does not change anything.

Three rules that are not negotiable here
----------------------------------------
1. **Never substitute a lower-quality output to get a green status.** A resource-aware reschedule may
   reduce parallelism, presets and scan budgets; it may not reduce delivery resolution or aspect unless
   the delivery profile explicitly allows scaling (``render_capacity`` already gates that behind
   ``STUDIO_ALLOW_QUALITY_SCALING``, and this module never sets it).
2. **Never publish with an unresolved critical defect**, including "could not verify" -- the revalidation
   verdict comes from re-running the independent QA, not from trusting the repair.
3. **Never loop.** A repair is identified by the tuple (defect class, scene, strategy, sha256 of the
   artifact it edited). If a repair runs and the artifact is byte-identical, or the same defect reappears
   on the same artifact hash, that defect is declared permanent and the loop is closed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

SCHEMA_VERSION = 1

APPLIED, NOOP, UNAVAILABLE, REFUSED, FAILED = "applied", "no-op", "unavailable", "refused", "failed"
# REPLAYED: the loop guard refusing to run an identical repair a second time. It is deliberately a
# distinct status from FAILED — "we could not fix it" and "we already tried this exact fix" are
# different answers, and only the second one should stop the whole pipeline from trying again.
REPLAYED = "replayed"

#: The production stages, in dependency order. Invalidation walks this forward.
STAGES: tuple[str, ...] = ("research", "script", "narration", "visuals", "animation",
                           "assembly", "captions", "mix", "technical", "publish")

DEPENDS_ON: dict[str, tuple[str, ...]] = {
    "script": ("research",),
    "narration": ("script",),
    "visuals": ("script",),
    "animation": ("script", "visuals"),
    "captions": ("script", "narration"),
    "assembly": ("visuals", "animation", "captions", "narration"),
    "mix": ("narration", "assembly"),
    "technical": ("assembly", "mix"),
    "publish": ("technical",),
}


def downstream(stages: Iterable[str] = ()) -> set[str]:
    """Every stage that must be considered dirty when the given stages change (transitive)."""
    dirty: set[str] = set()
    frontier = [stage for stage in (stages or ()) if stage in STAGES]
    while frontier:
        stage = frontier.pop()
        for candidate in STAGES:
            if stage in DEPENDS_ON.get(candidate, ()) and candidate not in dirty:
                dirty.add(candidate)
                frontier.append(candidate)
    return dirty


# --- the taxonomy ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DefectClass:
    class_id: str
    family: str
    stage: str                      # the stage that produced it
    recoverable: bool               # False => permanent, must be reported, never retried blindly
    strategy: str                   # registry key in STRATEGIES
    root_cause: str                 # mechanism, not restatement of the symptom
    note: str = ""


DEFECT_CLASSES: dict[str, DefectClass] = {row.class_id: row for row in (
    DefectClass("research_failure", "research", "research", True, "provider_fallback",
                "a source/provider call failed, so the claim ledger is incomplete rather than wrong"),
    DefectClass("unsupported_claim", "editorial", "research", True, "repair_claims",
                "a claim cites a source id that is not in the package, or carries no quote to check"),
    DefectClass("script_defect", "editorial", "script", True, "rewrite_script_segment",
                "the narration text for this scene is repeated, unfinished, or not in the declared language"),
    DefectClass("narration_defect", "audio", "narration", True, "regenerate_narration_phrase",
                "the spoken words do not match the script for this scene (missing or duplicated phrase)"),
    DefectClass("pronunciation_error", "audio", "narration", True, "regenerate_narration_phrase",
                "the synthesiser mis-rendered a token; a different engine or lexicon entry is the fix",
                note="pronunciation quality needs a listening check; automated lexical score is a proxy"),
    DefectClass("speaker_inconsistency", "audio", "narration", True, "regenerate_narration_phrase",
                "voice identity drifted between phrases, usually because the engine or reference changed mid-run",
                note="embedding similarity is not identity proof; a human still owns the final call"),
    DefectClass("audio_mastering", "audio", "mix", True, "renorm_mix",
                "the mix is outside its loudness/peak envelope, or the track carries no audible content"),
    DefectClass("missing_visual_asset", "visual", "visuals", True, "replace_visual_asset",
                "the scene declares no asset, or the referenced file is absent from the package"),
    DefectClass("animation_failure", "visual", "animation", True, "regenerate_animation",
                "the animation renderer produced no clip, or produced one the content gate rejected"),
    DefectClass("rendering_failure", "technical", "assembly", True, "rerender_scenes",
                "FFmpeg failed or produced a damaged/partial file for one or more segments"),
    DefectClass("sync_defect", "timing", "assembly", True, "repair_scene_timing",
                "scene boundaries drifted from the narration timing, so picture and speech disagree"),
    DefectClass("subtitle_error", "timing", "captions", True, "repair_subtitle_timing",
                "caption cues overrun the final frame, overlap, or cover too little of the speech"),
    DefectClass("transition_failure", "edit", "assembly", True, "repair_scene_timing",
                "a cut lands mid-word or an xfade consumed timeline that should have been preserved"),
    DefectClass("resource_exhaustion", "platform", "assembly", True, "reschedule_resource",
                "the host ran out of memory or disk during render; the work is correct, the machine was not",
                note="rescheduling changes throughput settings only, never delivery geometry"),
    DefectClass("provider_unavailable", "platform", "research", True, "provider_fallback",
                "an external provider was unreachable, rate-limited or unauthenticated"),
    DefectClass("verification_gap", "unknown", "technical", False, "",
                "a mandatory QA gate could not run against these bytes, so the artifact is uncertified "
                "rather than found-free",
                note="not a render defect: make the measurement possible (bind the manifest hash, restore "
                     "the media toolchain) and re-run. Reporting an unmeasured artifact as repaired is "
                     "the one outcome this engine must never produce"),
    DefectClass("binding_mismatch", "unknown", "technical", False, "",
                "the package paperwork contradicts the artifact: production_manifest.json records a "
                "SHA-256, byte count, or report binding that does not describe these bytes",
                note="deliberately non-recoverable. This engine re-binds the manifest only when the pass "
                     "itself replaced the artifact and the recorded hash described the pre-repair bytes; "
                     "rewriting bookkeeping to match an artifact of unknown provenance would certify an "
                     "unverifiable file. A human decides which of the two is wrong"),
    DefectClass("unclassified_critical", "unknown", "technical", False, "",
                "an independent-QA critical finding matched no known defect family, so no automated "
                "repair exists for it and a human must read the evidence",
                note="deliberately non-recoverable: guessing a repair for an unclassified defect is how "
                     "a pipeline learns to hide findings"),
    DefectClass("tool_unavailable", "platform", "assembly", False, "",
                "a required binary (ffmpeg, ffprobe, manim) is absent from this host, so re-running the "
                "same command reproduces the same failure",
                note="install the tool or move the job to a runner that has it; retrying is not recovery"),
    DefectClass("publishing_failure", "release", "publish", False, "retry_publish",
                "the release step was blocked by policy (gate, credentials, duplicate) rather than by the artifact",
                note="not auto-recoverable: a release block is an answer, not a transient failure"),
)}

#: Findings whose message text names the defect directly. Deterministic and ordered: first match wins.
MATCHERS: tuple[tuple[str, str, str], ...] = (
    # (defect_class, gate, regex over the finding message)
    ("audio_mastering", "audio_mix", r"no audible content|true peak|clipping|loudness .* is .* from|silence"),
    ("rendering_failure", "audio_mix", r"no audio stream"),
    ("sync_defect", "audio_mix", r"botched join|impulsive"),
    ("subtitle_error", "captions", r"past the last frame|ends before it starts|cover only|overlapping"),
    ("rendering_failure", "technical_container", r"container cannot be parsed|corrupted|damaged|odd dimension"),
    ("rendering_failure", "technical_container", r"no audio stream|not a delivery codec"),
    ("sync_defect", "technical_container", r"timeline length is not preserved|runs .* against .* of video"),
    ("missing_visual_asset", "visual_scenes", r"declare no visual asset|without_assets"),
    ("script_defect", "visual_scenes", r"visual repetition"),
    ("missing_visual_asset", "visual_scenes", r"rights status"),
    ("animation_failure", "visual_frames", r"nothing was drawn|static: only|submitted as motion graphics"),
    ("animation_failure", "visual_frames", r"flash frame|frozen span"),
    ("script_defect", "script_quality", r"Devanagari|Latin script|mid-sentence|no narration"),
    ("narration_defect", "script_quality", r"repeated .*-gram"),
    ("narration_defect", "narration_lexical", r"lexical|mismatch|ASR"),
    ("unsupported_claim", "editorial_claims", r"cites no source|no supporting quote|spot-check"),
    ("provider_unavailable", "editorial_claims", r"source .* unreachable|fetch failed"),
    ("publishing_failure", "publishing_compliance", r"synthetic|credential|licence|license"),
    # The binding gate distinguishes two things the engine must not conflate: an artifact it cannot
    # open (a render problem, re-renderable) and an artifact the paperwork describes wrongly (a
    # bookkeeping conflict, which no automated repair may silently "fix").
    ("rendering_failure", "artifact_binding", r"final video cannot be read"),
    ("binding_mismatch", "artifact_binding",
     r"SHA-256 does not match|byte size differs|does not match these bytes|describes a different render"),
)

#: Build/CLI error text, for the failure path where no artifact exists to measure.
ERROR_MATCHERS: tuple[tuple[str, str], ...] = (
    # Order matters: the first match wins, so narrow high-confidence signatures come before loose ones.
    # ``tool_unavailable`` precedes ``rendering_failure`` because "ffmpeg is missing" and "ffmpeg produced
    # a bad file" need opposite answers -- one is permanent, the other re-renders. The \b guards are not
    # decoration: without them "ass" matched "asset" and "AssertionError", turning unrelated failures into
    # subtitle bugs and sending the engine off to repair the wrong stage.
    ("tool_unavailable", r"FFmpegUnavailable|(?:ffmpeg|ffprobe|manim|blender)(?: is )?(?:not found"
                       r"| is not installed| unavailable)|command not found"
                       r"|No such file or directory: '[^']*(?:ffmpeg|ffprobe|manim)'"),
    ("audio_mastering", r"loudness|LUFS|dBTP|true peak|clipping|no audible content"
                     r"|audio (?:is )?(?:silent|too quiet|off target)"),
    ("publishing_failure", r"ReleaseBlocked|DuplicateUpload|ChannelMismatch|PublicPublishNotAuthorized"
                        r"|upload blocked|human review"),
    ("provider_unavailable", r"ConnectionError|Timeout|429|rate.?limit|unauthor|401|403|credentials"
                          r"|VoiceProviderUnavailable|edge-tts|chatterbox|provider|quota"),
    ("resource_exhaustion", r"MemoryError|Killed|No space left|cannot allocate|OSError 28|Disk quota"
                         r"|out of memory|watchdog|timeout expired"),
    ("pronunciation_error", r"pronounc|phoneme|homophone"),
    ("speaker_inconsistency", r"speaker|voice identity|timbre|voice drift|different voice"),
    ("missing_visual_asset", r"no asset file|missing asset|no visual asset|declare no visual"
                          r"|asset (?:is )?absent|no candidate asset"),
    ("animation_failure", r"manim|blender|Remotion|render_animation|animation"),
    ("rendering_failure", r"FFmpegError|FFmpegTimeout|moov atom|Invalid data|Segmentation fault"
                       r"|(?:ffmpeg|encode|render)(?:ing)? (?:error|fail)|failed to render"
                       r"|truncated|corrupt|no audio stream"),
    ("transition_failure", r"transition|xfade|fade|cut lands|mid-word"),
    ("sync_defect", r"desync|out of sync|drift|lip.?sync"),
    ("subtitle_error", r"\bsrt\b|\bass\b|subtitle|caption"),
    ("script_defect", r"script|narration text|repeated sentence|unfinished sentence|language mismatch"),
    ("unsupported_claim", r"unsupported claim|cites (?:no|unknown)|no supporting (?:source|quote)"
                       r"|unverified claim|claim ledger"),
    ("research_failure", r"NoPublishableStory|research|verification|source tier|no story"),
)


@dataclass
class Defect:
    class_id: str
    gate: str
    message: str
    scene_id: str | None = None
    t_start: float | None = None
    evidence: list[str] = field(default_factory=list)
    measured: dict[str, Any] = field(default_factory=dict)
    attempts: int = 0
    status: str = "open"                 # open | repaired | permanent | deferred | skipped
    gates_seen: list = field(default_factory=list)
    detail: str = ""

    @property
    def spec(self) -> DefectClass:
        return DEFECT_CLASSES[self.class_id]

    def as_dict(self) -> dict:
        return {"class": self.class_id, "family": self.spec.family, "stage": self.spec.stage,
                "gate": self.gate, "message": self.message[:300], "scene_id": self.scene_id,
                "t_start": self.t_start, "root_cause": self.spec.root_cause,
                "recoverable": self.spec.recoverable, "strategy": self.spec.strategy,
                "gates": list(dict.fromkeys([self.gate] + list(self.gates_seen))),
                "attempts": self.attempts, "status": self.status, "detail": self.detail[:400],
                "evidence": self.evidence[:6], "measured": self.measured}


def classify(qa_report: Mapping | None = None, build_error: str | None = None) -> list[Defect]:
    """Turn measured findings (and/or a build error string) into classified defects."""
    found: list[Defect] = []
    # "No critical defect found" and "no critical defect could be looked for" are different claims.
    # final_video_qa separates them deliberately: blocking_failures are measured, while
    # publish_blocking_unverified lists mandatory gates that could not run, and its own verdict is
    # publish_allowed = not (blocking or hard_unverified). Reading only the first list let an unbound
    # manifest or an absent toolchain return a CLEAN recovery report for an artifact the QA layer
    # explicitly refuses to certify -- the diagram's "unresolved critical defects block publishing"
    # is worthless if the unmeasured path bypasses it.
    for row in (qa_report or {}).get("publish_blocking_unverified") or []:
        gate = str(row.get("gate") or "unknown")
        found.append(Defect(class_id="verification_gap", gate=gate,
                            message=str(row.get("message") or f"mandatory gate {gate} did not run"),
                            scene_id=row.get("scene_id"), t_start=row.get("t_start"),
                            evidence=list(row.get("evidence") or []),
                            measured=dict(row.get("measured") or {}),
                            status="permanent",
                            detail=f"independent QA could not evaluate the mandatory gate '{gate}', so "
                                   f"nothing about this artifact has been certified"))

    for row in (qa_report or {}).get("blocking_failures") or []:
        message = str(row.get("message") or "")
        gate = str(row.get("gate") or "")
        gates_seen = [gate]
        for class_id, matcher_gate, pattern in MATCHERS:
            gates_seen = [gate]
            if gate == matcher_gate and re.search(pattern, message, re.IGNORECASE):
                found.append(Defect(class_id=class_id, gate=gate, message=message,
                                    scene_id=row.get("scene_id"), t_start=row.get("t_start"),
                                    evidence=list(row.get("evidence") or []),
                                    measured=dict(row.get("measured") or {})))
                break
        else:
            # Second chance: the *text* of the finding may still name a family even when the gate did
            # not. A finding we can name is a finding we can repair.
            named = next((class_id for class_id, pattern in ERROR_MATCHERS
                          if re.search(pattern, message, re.I)), None)
            if named:
                found.append(Defect(class_id=named, gate=gate, message=message,
                                    scene_id=row.get("scene_id"), t_start=row.get("t_start"),
                                    evidence=list(row.get("evidence") or []),
                                    measured=dict(row.get("measured") or {}),
                                    detail=f"classified from finding text (gate {gate})"))
                continue
            # Anything still unmatched must stay visible: a permanent blocker with no strategy, rather
            # than a defect that silently disappears from the repair list.
            found.append(Defect(class_id="unclassified_critical", gate=gate, message=message,
                                scene_id=row.get("scene_id"), t_start=row.get("t_start"),
                                evidence=list(row.get("evidence") or []),
                                measured=dict(row.get("measured") or {}),
                                status="permanent",
                                detail=f"critical finding from {gate} matched no defect family; treated as "
                                       f"a permanent blocker rather than guessed at"))
    if build_error:
        text = str(build_error)
        for class_id, pattern in ERROR_MATCHERS:
            if re.search(pattern, text, re.IGNORECASE):
                found.append(Defect(class_id=class_id, gate="build", message=text[:300],
                                    measured={"error": text[:400]}))
                break
        else:
            found.append(Defect(class_id="unclassified_critical", gate="build", message=text[:300],
                                status="permanent", measured={"error": text[:400]},
                                detail="build error text matched no known defect family; an unrecognised "
                                       "failure is not evidence of the failure we do know how to repair"))
    # Collapse by (class, scene) rather than (class, scene, gate): "no audio stream" is reported by
    # both technical_container and audio_mix, and running two repairs for one root cause wastes an
    # attempt and doubles the report. Every gate that saw it is kept, so the evidence trail is intact.
    unique: dict[tuple, Defect] = {}
    for defect in found:
        key = (defect.class_id, defect.scene_id)
        kept = unique.get(key)
        if kept is None:
            unique[key] = defect
            kept = defect
        else:
            if defect.gate not in kept.gates_seen:
                kept.gates_seen.append(defect.gate)
            if defect.evidence:
                kept.evidence = list(dict.fromkeys(kept.evidence + defect.evidence))
    return sorted(unique.values(), key=lambda d: (not d.spec.recoverable, d.spec.stage not in STAGES, STAGES.index(d.spec.stage) if d.spec.stage in STAGES else 99))



# --- repair context and outcomes -------------------------------------------------------------


@dataclass
class RepairContext:
    """Everything a strategy may touch. Deliberately narrow: a strategy cannot invent new inputs."""

    package_dir: Path
    video: Path | None = None
    manifest: dict = field(default_factory=dict)
    scenes: list = field(default_factory=list)
    build_dir: Path | None = None
    providers: dict = field(default_factory=dict)        # injected callables (see STRATEGIES)
    plan: dict = field(default_factory=dict)             # render_capacity plan
    notes: list = field(default_factory=list)
    changed: set = field(default_factory=set)            # paths written, for the report
    replaced: list = field(default_factory=list)         # artifacts that now differ from what shipped
    dry_run: bool = False

    def install(self, produced: str | Path, *, purpose: str, target: str | Path | None = None) -> tuple[bool, str]:
        """Put a repaired artifact where the pipeline will actually use it.

        A repair that only writes a sidecar is not a repair: the file that gets published has to change.
        The superseded bytes are kept under ``repair/backup/`` and hashed into the report, so the swap is
        reversible and auditable. A caller-supplied ``install_artifact`` provider overrides this (used by
        pipelines that assemble from an intermediates directory).
        """
        source = Path(produced)
        if target is not None:
            target = Path(target)
        else:
            # An intermediate (a standalone mix) is replaced in place and the pipeline re-muxes it. Only a
            # repaired *container* may take the video path — moving a WAV there would destroy the deliverable.
            target = Path(self.video) if (source.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}
                                          and self.video is not None) else source
        provider = (self.providers or {}).get("install_artifact")
        if callable(provider):
            try:
                ok = provider(produced=str(source), target=str(target), purpose=purpose)
            except Exception as exc:
                return False, f"install_artifact provider raised {type(exc).__name__}: {exc}"
            if ok:
                self.replaced.append({"from": source.name, "to": target.name, "purpose": purpose})
            return bool(ok), f"installed by provider -> {target.name}"
        if not source.is_file() or source.stat().st_size == 0:
            return False, "repaired artifact missing or empty"
        if target == source:
            self.replaced.append({"from": source.name, "to": source.name, "purpose": purpose})
            return True, "repaired artifact written in place"
        backup = Path(self.package_dir) / "repair" / "backup"
        backup.mkdir(parents=True, exist_ok=True)
        kept = backup / f"{target.name}.pre-repair"
        if target.is_file() and not kept.is_file():
            shutil.copy2(target, kept)
        shutil.move(str(source), str(target))
        self.changed.add(str(target))
        self.replaced.append({"from": source.name, "to": target.name, "purpose": purpose,
                              "backup": kept.name if kept.is_file() else None,
                              "sha256": _sha(target)})
        return True, f"replaced {target.name} (previous bytes kept as {kept.name if kept.is_file() else 'nothing'})"

    def artifact(self, name: str) -> Path | None:
        for root in (self.build_dir, self.package_dir, (self.video.parent if self.video else None)):
            if root is None:
                continue
            candidate = Path(root) / name
            if candidate.exists():
                return candidate
        return None


@dataclass
class RepairOutcome:
    status: str
    detail: str = ""
    changed: tuple[str, ...] = ()
    invalidated: tuple[str, ...] = ()
    permanent: bool = False
    requires: str = ""
    transient: bool = False     # a retry is meaningful even though the artifact has not changed

    @property
    def applied(self) -> bool:
        return self.status == APPLIED


REPORT_NAME = "recovery_report.json"


def _json_read(path: Path, default: Any = None) -> Any:
    """Read a JSON artifact, tolerating absence and corruption.

    Corruption deliberately yields the default: a half-written recovery report must not crash the next
    pass, but it must also not be read as evidence that repairs already happened.
    """
    try:
        if not path.is_file():
            return default
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, sort_keys=True, default=str), encoding="utf-8")


def _sha(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _ffmpeg() -> str:
    try:
        from core.ffmpeg_utils import ffmpeg_bin
        return ffmpeg_bin()
    except Exception:
        return "ffmpeg"


# --- strategies -------------------------------------------------------------------------------

def strategy_renorm_mix(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Re-normalise the assembled mix to its declared target. Real FFmpeg, geometry untouched."""
    target = float((ctx.plan or {}).get("target_lufs") or defect.measured.get("target_lufs") or -14.0)
    ceiling = -1.0
    # The finding describes the delivered container, not an intermediate voice
    # stem. Prefer the actual delivery; otherwise a successful WAV repair never
    # reaches the MP4 (and cannot fix music/SFX clipping in its final mix).
    audio = (ctx.video if ctx.video is not None and Path(ctx.video).is_file()
             else ctx.artifact("narration_mix.wav") or ctx.artifact("voice_mix.wav"))
    if audio is None or not Path(audio).is_file():
        return RepairOutcome(UNAVAILABLE, "no mix artifact and no video to derive audio from", requires="a narration mix or video file")
    repair_dir = Path(ctx.package_dir) / "repair"
    repair_dir.mkdir(parents=True, exist_ok=True)
    into_container = Path(str(audio)) == Path(str(ctx.video or ""))
    out = repair_dir / ((ctx.video.name if into_container else Path(str(audio)).name))
    if ctx.dry_run:
        where = "into the container" if into_container else Path(str(audio)).name
        return RepairOutcome(APPLIED, f"dry run: would loudnorm {where} to {target} LUFS", requires="dry-run")
    command = [_ffmpeg(), "-y", "-loglevel", "error", "-i", str(audio)]
    if into_container:
        # Copy the video stream byte-for-byte: a mastering repair must never alter delivered geometry,
        # so this is the one place the container is rewritten and the picture is explicitly untouched.
        command += ["-c:v", "copy"]
    else:
        command += ["-vn"]
    # Leave encoding headroom: AAC can overshoot the PCM true peak. The
    # independent final-artifact verifier still enforces the original ceiling.
    processing_ceiling = ceiling - 1.0 if into_container else ceiling
    command += ["-af", f"loudnorm=I={target}:TP={processing_ceiling}:LRA=11"]
    if into_container:
        command += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    command.append(str(out))
    try:
        finished = subprocess.run(command, capture_output=True, text=True, timeout=1800, errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return RepairOutcome(FAILED, f"ffmpeg could not run: {type(exc).__name__}: {exc}", transient=True)
    if finished.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        return RepairOutcome(FAILED, f"loudnorm failed: {(finished.stderr or '')[:240]}", transient=True)
    ok, reason = ctx.install(out, purpose="audio_mix", target=Path(audio))
    if not ok:
        return RepairOutcome(FAILED, f"re-normalised mix built but could not be installed: {reason}")
    ctx.changed.add(str(out))
    return RepairOutcome(APPLIED, f"re-normalised audio to {target} LUFS / {ceiling} dBTP ceiling; {reason}",
                         changed=(str(out),), invalidated=("mix", "technical"))


def strategy_repair_subtitle_timing(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Clamp and re-space caption cues against the *measured* duration."""
    source = ctx.artifact("subs.srt") or ctx.artifact("captions.srt") or (
        Path(str((ctx.manifest.get("captions") or {}).get("file"))) if (ctx.manifest.get("captions") or {}).get("file") else None)
    if source is None or not Path(source).is_file():
        return RepairOutcome(UNAVAILABLE, "no caption file in the package", requires="an SRT file")
    try:
        from src.production_v2.subtitles import parse_srt
        cues = parse_srt(Path(source).read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return RepairOutcome(FAILED, f"captions unparseable: {type(exc).__name__}")
    duration = float((ctx.plan or {}).get("video_seconds") or ctx.manifest.get("video", {}).get("duration_seconds") or 0)
    if not duration:
        return RepairOutcome(UNAVAILABLE, "video duration unknown, so cues cannot be clamped", requires="measured duration")
    repaired: list[tuple[float, float, str]] = []
    previous_end = 0.0
    for start, end, text in cues:
        start = max(0.0, min(float(start), duration - 0.05))
        end = max(start + 0.05, min(float(end), duration))
        if end <= previous_end:
            start, end = min(duration - 0.05, previous_end + 0.05), min(duration, previous_end + 0.30)
        if end <= start:
            continue
        repaired.append((start, end, str(text)))
        previous_end = end
    if len(repaired) != len(cues) or any(a != b for a, b in zip(repaired, cues)):
        if ctx.dry_run:
            return RepairOutcome(APPLIED, f"dry run: would rewrite {len(repaired)} cues within {duration:.2f}s",
                                 requires="dry-run")
        staged = Path(ctx.package_dir) / "repair" / Path(source).name
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_text(_render_srt(repaired), encoding="utf-8")
        # Install over the package's own caption file: a clamped copy nobody reads is not a repair.
        ok, reason = ctx.install(staged, purpose="captions", target=Path(source))
        if not ok:
            return RepairOutcome(FAILED, f"repaired captions built but could not be installed: {reason}")
        ctx.changed.add(str(staged))
        return RepairOutcome(APPLIED, f"clamped {len(repaired)} caption cues to the measured {duration:.2f}s timeline; {reason}",
                             changed=(str(staged),), invalidated=("captions", "technical"))
    return RepairOutcome(NOOP, "caption cues already inside the timeline")


def _render_srt(cues: Sequence[tuple[float, float, str]]) -> str:
    def stamp(value: float) -> str:
        milliseconds = int(round(value * 1000))
        hours, remainder = divmod(milliseconds, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        seconds, millis = divmod(remainder, 1000)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"

    return "\n\n".join(f"{index}\n{stamp(start)} --> {stamp(end)}\n{text.strip()}"
                       for index, (start, end, text) in enumerate(cues, 1)) + "\n"


def strategy_repair_scene_timing(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Re-derive scene boundaries from measured durations, then invalidate what depends on them."""
    scenes = list(ctx.scenes or ctx.manifest.get("scenes") or [])
    duration = float((ctx.plan or {}).get("video_seconds") or ctx.manifest.get("video", {}).get("duration_seconds") or 0)
    if not scenes or not duration:
        return RepairOutcome(UNAVAILABLE, "no scene list or no measured duration", requires="scenes + duration")
    weights = []
    for scene in scenes:
        text = str(scene.get("narration") or scene.get("say") or "")
        weights.append(max(1, len(text.split())))
    total_words = sum(weights) or 1
    cursor, planned = 0.0, []
    for scene, weight in zip(scenes, weights):
        share = duration * weight / total_words
        planned.append({**{k: v for k, v in scene.items() if k != "assets"},
                        "scene_id": str(scene.get("scene_id") or f"scene-{len(planned) + 1}"),
                        "start_seconds": round(cursor, 3), "end_seconds": round(cursor + share, 3),
                        "assets": scene.get("assets") or []})
        cursor += share
    drift = abs(cursor - duration)
    if drift > 0.25:
        return RepairOutcome(FAILED, f"re-planned boundaries sum to {cursor:.2f}s against {duration:.2f}s")
    if ctx.dry_run:
        return RepairOutcome(APPLIED, f"dry run: would re-space {len(planned)} scene boundaries", requires="dry-run")
    out = Path(ctx.package_dir) / "repair" / "scenes_timed.json"
    _write_json(out, {"schema_version": SCHEMA_VERSION, "duration_seconds": round(duration, 3),
                      "scenes": planned})
    ctx.manifest["scenes"] = planned
    ctx.changed.add(str(out))
    return RepairOutcome(APPLIED, f"re-derived {len(planned)} scene boundaries to preserve the {duration:.2f}s timeline",
                         changed=(str(out),), invalidated=("assembly", "captions", "mix", "technical"))


def strategy_replace_visual_asset(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Swap in a licensed candidate for the defective scene and invalidate only that segment."""
    candidates = list((ctx.providers or {}).get("asset_candidates") or [])
    if not candidates:
        return RepairOutcome(UNAVAILABLE, "no candidate assets were offered by the asset provider",
                             requires="an authorised asset provider returning licensed candidates")
    scene_id = defect.scene_id or (ctx.scenes[0].get("scene_id") if ctx.scenes else "scene-1")
    index = _scene_index(ctx.scenes, scene_id)
    if index is None:
        return RepairOutcome(FAILED, f"scene '{scene_id}' is not in the plan")
    candidate = candidates[index % len(candidates)]
    source = Path(str(candidate.get("path") if isinstance(candidate, Mapping) else candidate))
    if not source.is_file():
        return RepairOutcome(FAILED, f"candidate asset does not exist: {source}")
    provenance = (candidate.get("provenance") or {}) if isinstance(candidate, Mapping) else {}
    rights = (candidate.get("rights") or {}) if isinstance(candidate, Mapping) else {}
    if str(rights.get("status") or "").lower() in {"denied", "incompatible", "expired"}:
        return RepairOutcome(REFUSED, f"candidate refused by licence policy: {rights.get('status')}",
                             permanent=True)
    if not provenance.get("origin"):
        return RepairOutcome(REFUSED, "candidate has no recorded provenance origin; refusing to substitute "
                                     "an unattributable visual just to clear a gate", permanent=False)
    if ctx.dry_run:
        return RepairOutcome(APPLIED, f"dry run: would replace asset for {scene_id} with {source.name}",
                             requires="dry-run")
    staged = Path(ctx.package_dir) / "repair" / "assets" / f"{scene_id}_{source.name}"
    staged.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, staged)
    record = {"asset_id": f"{scene_id}:repaired", "path": staged.as_posix(), "sha256": _sha(staged),
              "provenance": dict(provenance), "rights": dict(rights) or {"status": "unreviewed"},
              "replaced_for": defect.message[:160]}
    scenes = list(ctx.scenes)
    scenes[index] = {**scenes[index], "assets": [record]}
    ctx.scenes[:] = scenes
    ctx.manifest.setdefault("scenes", [])
    if ctx.manifest["scenes"]:
        ctx.manifest["scenes"][index] = scenes[index]
    out = Path(ctx.package_dir) / "repair" / "asset_replacements.json"
    existing = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else []
    existing.append({"scene_id": scene_id, **record})
    _write_json(out, existing)
    ctx.changed.add(str(staged))
    ctx.changed.add(str(out))
    return RepairOutcome(APPLIED, f"replaced the visual for {scene_id} with {source.name} "
                         f"(provenance {provenance.get('origin')})", changed=(str(staged), str(out)),
                         invalidated=("visuals", "assembly", "technical"))


def _scene_index(scenes: Sequence[Mapping], scene_id: str) -> int | None:
    for position, scene in enumerate(scenes):
        if str(scene.get("scene_id") or f"scene-{position + 1}") == str(scene_id):
            return position
    return None


def strategy_rerender_scenes(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Re-render ONLY the affected segments, reusing the pipeline's hash-verified cache.

    This is what "without unnecessary full-video regeneration" means in practice:
    ``core.editor_longform._cached_seg`` returns an existing ``lseg{i}.mp4`` when its sidecar key still
    matches, so deleting the defective segment's sidecar forces one re-encode and leaves every other
    segment's bytes untouched. The test asserts the untouched ones by SHA-256.
    """
    build_dir = Path(ctx.build_dir or ctx.package_dir)
    scenes = list(ctx.scenes or [])
    index = _scene_index(scenes, defect.scene_id or "")
    affected = [index] if index is not None else [position for position in range(len(scenes) or 1)]
    invalidated_files: list[str] = []
    for position in affected:
        segment = build_dir / f"lseg{position}.mp4"
        key = build_dir / f"lseg{position}.key"
        legacy = build_dir / f"seg{position}.mp4"
        for candidate in (segment, legacy):
            if candidate.is_file():
                invalidated_files.append(candidate.name)
        if key.is_file():
            if ctx.dry_run:
                continue
            key.unlink()
    if ctx.dry_run:
        return RepairOutcome(APPLIED, f"dry run: would invalidate segments {invalidated_files or affected}",
                             requires="dry-run")
    render = (ctx.providers or {}).get("render_segment")
    if not callable(render):
        # The cache is invalidated, so the *next* pipeline run rebuilds only the defective segment. That
        # is already progress; what it is not is a completed repair, so this defers instead of claiming.
        return RepairOutcome(UNAVAILABLE,
                             (f"invalidated {len(invalidated_files)} segment cache entries but no renderer "
                              f"was injected to rebuild them" if invalidated_files else
                              "this build directory holds no segment cache and no renderer was injected, "
                              "so there is nothing here to rebuild"),
                             requires="a render_segment callable (the pipeline's own segment renderer)")
    rebuilt: list[str] = []
    for position in affected:
        scene = scenes[position] if position < len(scenes) else {}
        try:
            produced = render(position=position, scene=scene, build_dir=build_dir, plan=ctx.plan)
        except Exception as exc:
            return RepairOutcome(FAILED, f"segment {position} re-render raised {type(exc).__name__}: {exc}",
                                 permanent=False)
        if not produced or not Path(str(produced)).is_file():
            return RepairOutcome(FAILED, f"segment {position} re-render produced no file")
        rebuilt.append(str(produced))
    ctx.changed.update(rebuilt)
    receipt = Path(ctx.package_dir) / "repair" / "segment_renders.json"
    _write_json(receipt, [{"scene_index": position, "path": path, "sha256": _sha(Path(path)),
                           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                          for position, path in zip(affected, rebuilt)])
    ctx.changed.add(str(receipt))
    return RepairOutcome(APPLIED, f"re-rendered {len(rebuilt)} of {len(scenes) or 1} segment(s) via the "
                         f"pipeline's own renderer (invalidated: {invalidated_files or 'no prior segments'}; "
                         f"hash-matched siblings were reused, not re-encoded)",
                         changed=tuple(rebuilt + [str(receipt)]), invalidated=("assembly", "technical",
                                                                              "captions", "mix"))


def strategy_regenerate_narration_phrase(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Regenerate the narration WAV for one scene and invalidate everything downstream of speech."""
    synthesize = (ctx.providers or {}).get("synthesize")
    if not callable(synthesize):
        return RepairOutcome(UNAVAILABLE, "no narration provider is available in this environment, so the "
                                         "phrase cannot be regenerated here",
                             requires="an authorised TTS provider (edge-tts / chatterbox / qwen)")
    scene_id = defect.scene_id or (str(scenes[0].get("scene_id")) if (scenes := list(ctx.scenes)) else "scene-1")
    index = _scene_index(ctx.scenes, scene_id)
    text = ""
    if index is not None:
        text = str(ctx.scenes[index].get("narration") or ctx.scenes[index].get("say") or "")
    if not text.strip():
        return RepairOutcome(REFUSED, f"refusing to synthesise an empty phrase for {scene_id}", permanent=True)
    if ctx.dry_run:
        return RepairOutcome(APPLIED, f"dry run: would re-synthesise {scene_id} ({len(text.split())} words)",
                             requires="dry-run")
    out = Path(ctx.package_dir) / "repair" / "narration" / f"{scene_id}.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        produced = synthesize(text=text, out=out, scene_id=scene_id,
                              voice=(ctx.plan or {}).get("voice"), language=(ctx.plan or {}).get("language"))
    except Exception as exc:
        return RepairOutcome(FAILED, f"synthesis raised {type(exc).__name__}: {exc}")
    path = Path(str(produced or out))
    if not path.is_file() or path.stat().st_size == 0:
        return RepairOutcome(FAILED, "synthesis produced no audio")
    ctx.changed.add(str(path))
    _write_json(Path(ctx.package_dir) / "repair" / "narration_repairs.json",
                [{"scene_id": scene_id, "path": path.as_posix(), "sha256": _sha(path), "words": len(text.split())}])
    return RepairOutcome(APPLIED, f"regenerated narration for {scene_id} ({len(text.split())} words)",
                         changed=(str(path),), invalidated=("narration", "captions", "assembly", "mix", "technical"))


def strategy_rewrite_script_segment(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    rewrite = (ctx.providers or {}).get("rewrite")
    if not callable(rewrite):
        return RepairOutcome(UNAVAILABLE, "no text model available to rewrite the segment",
                             requires="an authorised text provider")
    scene_id = defect.scene_id or "scene-1"
    index = _scene_index(ctx.scenes, scene_id)
    current = str(ctx.scenes[index].get("narration") or "") if index is not None else ""
    if ctx.dry_run:
        return RepairOutcome(APPLIED, f"dry run: would rewrite the narration of {scene_id}", requires="dry-run")
    try:
        replacement = str(rewrite(text=current, problem=defect.message, scene_id=scene_id) or "").strip()
    except Exception as exc:
        return RepairOutcome(FAILED, f"rewrite provider raised {type(exc).__name__}: {exc}")
    if not replacement:
        return RepairOutcome(FAILED, "rewrite provider returned nothing")
    if index is None:
        return RepairOutcome(FAILED, f"scene '{scene_id}' not found in the plan")
    scenes = list(ctx.scenes)
    scenes[index] = {**scenes[index], "narration": replacement}
    ctx.scenes[:] = scenes
    if ctx.manifest.get("scenes"):
        ctx.manifest["scenes"][index] = scenes[index]
    out = Path(ctx.package_dir) / "repair" / "script_repairs.json"
    _write_json(out, [{"scene_id": scene_id, "before": current[:400], "after": replacement[:400]}])
    ctx.changed.add(str(out))
    return RepairOutcome(APPLIED, f"rewrote the narration of {scene_id}", changed=(str(out),),
                         invalidated=("script", "narration", "visuals", "animation", "captions",
                                       "assembly", "mix", "technical"))


def strategy_repair_claims(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    ask = (ctx.providers or {}).get("claim_source")
    if not callable(ask):
        return RepairOutcome(UNAVAILABLE, "no research provider available to supply a supporting source",
                             requires="an authorised research/text provider")
    script = dict(ctx.manifest.get("script") or {"scenes": ctx.scenes})
    report = {"claims": (ctx.manifest.get("research") or {}).get("claims") or [],
              "sources": (ctx.manifest.get("research") or {}).get("sources") or [],
              "rejected": [defect.measured.get("claim") or defect.message]}
    if ctx.dry_run:
        return RepairOutcome(APPLIED, "dry run: would request one bounded claim-repair pass", requires="dry-run")
    try:
        from core.claim_repair import repair as claim_repair
        repaired = claim_repair(script, report, ask)
    except Exception as exc:
        return RepairOutcome(FAILED, f"claim repair raised {type(exc).__name__}: {exc}")
    out = Path(ctx.package_dir) / "repair" / "claims.json"
    _write_json(out, repaired)
    ctx.changed.add(str(out))
    if (ctx.manifest.get("research") is None) and isinstance(repaired, Mapping) and repaired.get("research"):
        ctx.manifest["research"] = repaired["research"]
    return RepairOutcome(APPLIED, "ran one bounded claim-repair pass against the research provider",
                         changed=(str(out),), invalidated=("research", "script", "narration", "captions",
                                                           "assembly", "technical"))


def strategy_regenerate_animation(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    rerender = (ctx.providers or {}).get("render_animation")
    if not callable(rerender):
        return RepairOutcome(UNAVAILABLE, "the animation renderer is not installed in this environment "
                                         "(Manim/Blender are CI-only engines), so the animation cannot be "
                                         "rebuilt here", requires="manim or blender on the render host")
    if ctx.dry_run:
        return RepairOutcome(APPLIED, "dry run: would re-render the failed animation", requires="dry-run")
    scene_id = defect.scene_id or "scene-1"
    try:
        produced = rerender(scene_id=scene_id, defect=defect.as_dict(), package_dir=ctx.package_dir, plan=ctx.plan)
    except Exception as exc:
        return RepairOutcome(FAILED, f"animation re-render raised {type(exc).__name__}: {exc}")
    if not produced or not Path(str(produced)).is_file():
        return RepairOutcome(FAILED, "animation re-render produced no file")
    ctx.changed.add(str(produced))
    return RepairOutcome(APPLIED, f"re-rendered the animation for {scene_id}", changed=(str(produced),),
                         invalidated=("animation", "assembly", "technical"))


def strategy_provider_fallback(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Move to the next authorised provider. Compatibility is decided by execution, not by config."""
    chain = list((ctx.providers or {}).get("provider_chain") or [])
    if not chain:
        return RepairOutcome(UNAVAILABLE, "no authorised provider chain was supplied", requires="providers['provider_chain']")
    attempts: list[dict] = []
    for entry in chain:
        name = str(entry.get("name") if isinstance(entry, Mapping) else entry)
        call = entry.get("call") if isinstance(entry, Mapping) else None
        if not callable(call):
            attempts.append({"provider": name, "result": "not callable"})
            continue
        if ctx.dry_run:
            return RepairOutcome(APPLIED, f"dry run: would try provider '{name}'", requires="dry-run")
        try:
            result = call(defect=defect, context=ctx)
        except Exception as exc:
            attempts.append({"provider": name, "result": f"{type(exc).__name__}: {exc}"})
            continue
        if result:
            out = Path(ctx.package_dir) / "repair" / "provider_fallback.json"
            _write_json(out, {"tried": attempts + [{"provider": name, "result": "ok"}], "selected": name})
            ctx.changed.add(str(out))
            return RepairOutcome(APPLIED, f"fell back to provider '{name}' after {len(attempts)} failure(s)",
                                 changed=(str(out),), invalidated=(defect.spec.stage, *sorted(downstream({defect.spec.stage}))))
        attempts.append({"provider": name, "result": "returned nothing"})
    return RepairOutcome(FAILED, "every authorised provider in the chain failed: "
                         + "; ".join(f"{row['provider']}={row['result'][:60]}" for row in attempts[-3:]),
                         permanent=True)


def strategy_reschedule_resource(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Resource-aware scheduling: fewer workers, cheaper preset, smaller scan budget.

    Explicitly NOT a quality reduction: geometry, aspect and delivery resolution stay exactly as the
    profile declared. ``render_capacity`` gates any scale change behind STUDIO_ALLOW_QUALITY_SCALING and
    this module never sets that variable -- lowering quality to make a build succeed is the substitution
    the mission forbids.
    """
    if (ctx.plan or {}).get("scaling_allowed") is False:
        # The caller's plan forbids scaling for this build. Consulting only the environment variable
        # would let a repair quietly downgrade a run nobody authorised -- exactly the substitution the
        # mission rules out, so the refusal is permanent and reported.
        return RepairOutcome(REFUSED, "the build plan forbids quality scaling; rescheduling here would "
                                      "substitute a lower-quality deliverable", permanent=True)
    try:
        from src.render_capacity import quality_plan
        plan = quality_plan()
    except Exception as exc:
        return RepairOutcome(UNAVAILABLE, f"capacity planner could not run: {type(exc).__name__}", requires="render_capacity")
    workers = max(1, int(plan.get("parallel_workers") or 1))
    if ctx.dry_run:
        return RepairOutcome(APPLIED, f"dry run: would reschedule at tier '{plan['tier']}' with {workers} worker(s)",
                             requires="dry-run")
    out = Path(ctx.package_dir) / "repair" / "reschedule.json"
    _write_json(out, {"tier": plan["tier"], "parallel_workers": workers,
                      "x264_preset": plan["x264_preset"], "qa_scan_frames": plan["qa_scan_frames"],
                      "render_scale": plan["render_scale"], "quality_scaling_allowed": plan["quality_scaling_allowed"],
                      "geometry_preserved": True, "reason": defect.message[:200]})
    ctx.changed.add(str(out))
    ctx.plan = {**ctx.plan, "parallel_workers": workers, "x264_preset": plan["x264_preset"], "tier": plan["tier"]}
    return RepairOutcome(APPLIED, f"rescheduled for tier '{plan['tier']}': {workers} worker(s), preset "
                         f"'{plan['x264_preset']}'; delivery geometry unchanged",
                         changed=(str(out),), invalidated=(defect.spec.stage, *sorted(downstream({defect.spec.stage}))))


def strategy_retry_publish(defect: Defect, ctx: RepairContext) -> RepairOutcome:
    """Publishing is retried only when the block was transport-shaped, never when policy said no."""
    text = (defect.message or "").lower()
    if "duplicate" in text or "already linked" in text:
        return RepairOutcome(REFUSED, "a duplicate-publish block is an answer, not a transient failure",
                             permanent=True)
    if "release" in text or "not authorized" in text or "credential" in text:
        return RepairOutcome(REFUSED, "the release gate blocked this on policy/compliance grounds; retrying "
                             "without human input would defeat the gate", permanent=True)
    return RepairOutcome(UNAVAILABLE, "no publish provider was supplied", requires="providers['publish']")


STRATEGIES: dict[str, Callable[[Defect, RepairContext], RepairOutcome]] = {
    "renorm_mix": strategy_renorm_mix,
    "repair_subtitle_timing": strategy_repair_subtitle_timing,
    "repair_scene_timing": strategy_repair_scene_timing,
    "replace_visual_asset": strategy_replace_visual_asset,
    "rerender_scenes": strategy_rerender_scenes,
    "regenerate_narration_phrase": strategy_regenerate_narration_phrase,
    "rewrite_script_segment": strategy_rewrite_script_segment,
    "repair_claims": strategy_repair_claims,
    "regenerate_animation": strategy_regenerate_animation,
    "provider_fallback": strategy_provider_fallback,
    "reschedule_resource": strategy_reschedule_resource,
    "retry_publish": strategy_retry_publish,
}


def max_attempts() -> int:
    raw = os.getenv("SCENE_REPAIR_ATTEMPTS", "2")
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        value = 2
    return max(0, min(value, 4))


#: Stages whose invalidation means the *delivered artifact* has to be regenerated. A strategy that only
#: rewrote planning paperwork has not repaired a video: the viewer never sees the fix.
RENDER_BOUND_STAGES = ("assembly", "captions", "mix", "technical")


def rebuild_artifact(ctx: RepairContext, *, reason: str) -> RepairOutcome:
    """Ask the pipeline's own renderer to regenerate the artifact after an invalidating repair.

    ``render_segment`` is injected by ``scripts/build_with_recovery.py`` from the job's checkpoint resume, so
    this rebuilds only what the invalidated cache keys no longer cover — a partial regeneration, which is the
    point of the whole loop. When no renderer is injected the outcome is reported as ``APPLIED`` with an
    explicit non-reconciliation note rather than being silently treated as finished: revalidation then decides
    whether the defect actually cleared, instead of this engine guessing in either direction.
    """
    render = (ctx.providers or {}).get("render_segment")
    if not callable(render):
        return RepairOutcome(APPLIED, f"{reason}; the delivered artifact was not regenerated "
                                     f"(no renderer was injected)")
    if not ctx.video or not Path(ctx.video).is_file():
        return RepairOutcome(APPLIED, f"{reason}; no delivered artifact to regenerate")
    before = _sha(Path(ctx.video))
    try:
        produced = render(position=None, scene=None, build_dir=ctx.build_dir, plan=ctx.plan, reason=reason)
    except Exception as exc:  # noqa: BLE001 - a renderer failure is a repair failure, not a crash
        return RepairOutcome(FAILED, f"artifact rebuild raised {type(exc).__name__}: {str(exc)[:200]}")
    target = Path(str(produced)) if produced else Path(ctx.video)
    if not target.is_file():
        return RepairOutcome(FAILED, "artifact rebuild reported a path that does not exist")
    after = _sha(target)
    if not after:
        return RepairOutcome(FAILED, "artifact rebuild output could not be measured")
    ctx.changed.add(str(target))
    # Recorded as a replaced artifact so rebind_manifest() can update production_manifest.json afterwards:
    # a regenerated MP4 whose manifest still names the old hash would come back from independent QA as a
    # binding mismatch, which is the paperwork problem #597 refuses to let a repair launder.
    ctx.replaced.append(str(target))
    if after == before:
        # Byte-identical output means the renderer ignored the invalidated state; saying so keeps the loop
        # guard honest instead of letting a no-op attempt look like progress.
        return RepairOutcome(NOOP, f"{reason}; rebuild returned byte-identical output "
                                  f"({after[:8]}), so the artifact still carries the defect")
    return RepairOutcome(APPLIED, f"{reason}; artifact regenerated ({before[:8]}->{after[:8]})",
                         changed=(str(target),))


def state_signature(ctx: RepairContext) -> str:
    """The artifact state a repair would read next time: the touched files and their *contents*.

    Comparing path names is not enough. A strategy that rewrites the same file with different bytes has
    made progress; one that rewrites it with identical bytes has not, and running it again is a loop.
    This is also what separates a genuine no-op from a repair whose effect a set-membership check cannot
    see — the failure mode that would let a strategy claim success while the artifact stayed broken.
    """
    entries = []
    for raw in sorted(str(path) for path in ctx.changed):
        path = Path(raw)
        try:
            entries.append((raw, _sha(path) if path.is_file() else "missing"))
        except OSError:
            entries.append((raw, "unreadable"))
    if ctx.video is not None and Path(ctx.video).is_file():
        entries.append(("__artifact__", _sha(Path(ctx.video)) or "unreadable"))
    return hashlib.sha256(repr(entries).encode()).hexdigest()[:32]


def fingerprint(defect: Defect, ctx: RepairContext) -> str:
    """Identity of "the same failure on the same bytes". A repair that does not change this is a loop."""
    primary = ctx.video or ctx.package_dir
    digest = _sha(Path(primary)) if Path(primary).is_file() else str(primary)
    return hashlib.sha256(f"{defect.class_id}|{defect.scene_id}|{defect.spec.strategy}|{digest}".encode()).hexdigest()


# --- idempotency: one repair job per defect, one publish per artifact ---------------------------
#
# Recovery is dangerous in two specific ways: two passes repairing the same defect concurrently (each
# re-encodes, each writes receipts, the second overwrites the first's evidence) and the same artifact
# published twice (two identical videos on the channel). Both are prevented here with a file-backed
# ledger bound to the artifact's SHA-256, so a retry cannot be mistaken for new work.

LEDGER_NAME = "repair/ledger.json"
CLAIM_TTL_SECONDS = 30 * 60


def _ledger_path(root: Path) -> Path:
    return Path(root) / LEDGER_NAME


def _ledger_load(root: Path) -> dict:
    data = _json_read(_ledger_path(root), default={})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("claims", {})
    data.setdefault("published", {})
    return data


def _ledger_save(root: Path, data: dict) -> None:
    _write_json(_ledger_path(root), data)


def claim_repair(package_dir: str | Path, key: str, *, owner: str = "",
                 now: float | None = None) -> tuple[bool, str]:
    """Take (or refuse) the right to run one repair.

    Returns ``(claimed, reason)``. A claim is refused while another live pass holds it, and a completed
    repair is never run again on the same fingerprint — the caller reports it as already handled.
    """
    if not key:
        return False, "refusing to claim a repair with no identity"
    root = Path(package_dir)
    clock = time.time() if now is None else float(now)
    data = _ledger_load(root)
    record = data["claims"].get(key) or {}
    state = str(record.get("state") or "")
    if state == "done":
        return False, f"already repaired at {record.get('at')}: {record.get('detail') or ''}".strip()
    if state == "running":
        age = clock - float(record.get("started") or 0)
        if age < CLAIM_TTL_SECONDS:
            return False, (f"another repair pass holds this claim (owner {record.get('owner') or 'unknown'}, "
                           f"{age:.0f}s old); refusing a duplicate job")
        record = {}   # a stale claim from a dead process must not wedge the pipeline forever
    data["claims"][key] = {"state": "running", "owner": owner or os.environ.get("CI_JOB_NAME", "")
                           or str(os.getpid()), "started": clock, "attempts": int(record.get("attempts") or 0)}
    _ledger_save(root, data)
    return True, "claimed"


def release_repair(package_dir: str | Path, key: str, *, status: str, detail: str = "",
                   now: float | None = None) -> None:
    root = Path(package_dir)
    clock = time.time() if now is None else float(now)
    data = _ledger_load(root)
    record = data["claims"].get(key) or {}
    record.update({"state": "done" if status == "repaired" else "open", "finished": clock,
                   "detail": detail[:300], "status": status,
                   "attempts": int(record.get("attempts") or 0) + 1})
    data["claims"][key] = record
    _ledger_save(root, data)


def assert_publish_once(package_dir: str | Path, video: str | Path, *, record: bool = True) -> tuple[bool, str]:
    """Gate a publish on the artifact's SHA-256, optionally recording it as published.

    ``record=False`` is a pure check. Callers must record *after* the upload succeeds: writing the
    receipt before a publish that then fails would wedge the job, because the retry would be refused
    as a duplicate of a publish that never happened.
    """
    path = Path(video)
    if not path.is_file():
        return False, f"nothing to publish at {path.name}"
    digest = _sha(path)
    if not digest:
        return False, f"could not hash {path.name}"
    root = Path(package_dir)
    data = _ledger_load(root)
    prior = data["published"].get(digest)
    if prior:
        return False, (f"this exact artifact (sha256 {digest[:12]}) was already published at "
                       f"{prior.get('at')}; refusing a duplicate upload")
    if record:
        data["published"][digest] = {"file": path.name, "bytes": path.stat().st_size,
                                    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        _ledger_save(root, data)
    return True, digest


def published_artifacts(package_dir: str | Path) -> dict:
    return dict(_ledger_load(Path(package_dir)).get("published") or {})


def load_history(package_dir: str | Path) -> dict[str, int]:
    """Attempt counts from a previous recovery pass, keyed by fingerprint.

    The loop guard has to survive a process restart, or a CI job that re-runs the same build gets a
    fresh budget every time and can retry the same hopeless repair forever.
    """
    data = _json_read(Path(package_dir) / REPORT_NAME, default={})
    counts: dict[str, int] = {}
    for record in data.get("attempts") or []:
        fp = str(record.get("fingerprint") or "")
        if fp:
            counts[fp] = counts.get(fp, 0) + int(record.get("attempts") or 0)
    return counts


def repair_package(package_dir: str | Path, *, video: str | Path | None = None,
                   qa_report: Mapping | None = None, manifest: Mapping | None = None,
                   scenes: Sequence[Mapping] | None = None, providers: Mapping | None = None,
                   plan: Mapping | None = None, build_error: str | None = None,
                   limit: int | None = None, dry_run: bool = False,
                   revalidate: Callable[[], Mapping] | None = None,
                   notes: Callable[[str], None] | None = None, carry_history: bool = True) -> dict:
    """Run the recovery loop for one artifact and return a structured report.

    ``revalidate`` is how the caller supplies the independent QA (Mission 05). When it is absent this
    function reports ``revalidated: false`` rather than guessing -- a repair that was never measured is
    not a fix, and pretending otherwise is the failure mode this whole mission is aimed at.
    """
    started = time.time()
    root = Path(package_dir)
    note = notes or (lambda message: None)
    ctx = RepairContext(package_dir=root, video=Path(video) if video else None,
                        manifest=dict(manifest or {}), scenes=list(scenes or []),
                        build_dir=root, providers=dict(providers or {}), plan=dict(plan or {}),
                        dry_run=dry_run)
    defects = classify(qa_report, build_error)
    limit = max_attempts() if limit is None else max(0, int(limit))
    seen: dict[str, int] = {}
    actions: list[dict] = []
    attempts_log: list[dict] = []
    deferred = 0
    skipped = 0

    history = load_history(root) if carry_history else {}
    before_hashes = {}
    if ctx.video and Path(ctx.video).is_file():
        before_hashes["video"] = _sha(Path(ctx.video))
    # Captured before anything is written, because it is the only evidence that the manifest's recorded
    # hash described the real artifact. The re-bind below is allowed only when they agree.

    for defect in defects:
        if not defect.spec.recoverable or defect.status == "permanent":
            defect.status = "permanent"
            # Detail carries the *what*; the report's `action`/`next` line carries the note (the *why*),
            # so putting the note here too would print the same sentence twice in the CI annotation.
            defect.detail = defect.detail or f"{defect.class_id} is classified permanent: {defect.spec.root_cause}"
            actions.append({"defect": defect.as_dict(), "outcome": RepairOutcome(REFUSED, defect.detail,
                                                                                  permanent=True).__dict__})
            continue
        if limit <= 0:
            defect.status = "deferred"
            defect.detail = "repair disabled (SCENE_REPAIR_ATTEMPTS=0 or limit=0)"
            deferred += 1
            continue
        key = fingerprint(defect, ctx)
        seen[key] = seen.get(key, 0) + 1
        budget = limit - history.get(key, 0)
        if seen[key] > limit or budget <= 0:
            defect.status = "permanent"
            defect.detail = (f"retry limit reached ({history.get(key, 0)} attempt(s) in earlier passes, "
                             f"{defect.attempts} in this one) on fingerprint {key[:12]}: the same "
                             f"{defect.class_id} persisted on identical bytes, so further repair would loop")
            actions.append({"defect": defect.as_dict(), "outcome": RepairOutcome(REFUSED, defect.detail,
                                                                                  permanent=True).__dict__})
            continue
        claimed, claim_reason = (True, "dry run: no claim written") if dry_run else claim_repair(root, key, owner="scene_repair")
        if not claimed:
            defect.status = "skipped"
            defect.detail = claim_reason
            skipped += 1
            actions.append({"defect": defect.as_dict(), "fingerprint": key,
                            "outcome": RepairOutcome(REPLAYED, claim_reason).__dict__})
            continue
        try:
            strategy = STRATEGIES.get(defect.spec.strategy)
            if not defect.spec.strategy or strategy is None:
                defect.status = "permanent"
                defect.detail = f"no strategy registered for '{defect.spec.strategy}'"
                continue
            # What this defect started with: the per-attempt signature catches a strategy that writes
            # nothing, this baseline is what the report lists as the defect's own footprint.
            baseline = set(ctx.changed)
            states_seen = {state_signature(ctx)}
            attempt = 0
            outcome = RepairOutcome(FAILED, "not attempted")
            while attempt < budget:
                attempt += 1
                defect.attempts = attempt
                state_before = state_signature(ctx)
                replaced_before = len(ctx.replaced)
                outcome = strategy(defect, ctx)
                if outcome.status in {UNAVAILABLE, REFUSED, NOOP} or (outcome.status == FAILED
                                                                      and not outcome.transient):
                    break
                if ctx.dry_run:
                    # Nothing was written, so revalidating would only re-measure the same bytes and
                    # "confirm" the defect is still there. Report the plan, not a false refusal.
                    defect.status = "planned"
                    defect.detail = (f"{defect.class_id} on {defect.scene_id or 'the artifact'}: would run "
                                     f"{defect.spec.strategy}; not executed (--dry-run)")
                    break
                # A repair that invalidated render-bound stages has changed the plan, not the picture.
                # Regenerate through the pipeline's renderer before revalidating, so the delivered MP4 is
                # what independent QA measures (requirement 13: repair changes must reach the artifact).
                # Only when the strategy changed planning state without shipping a replacement itself. A mix
                # or subtitle repair installs its own fixed artifact through ctx.install(); rebuilding after
                # that would discard the repair the loop just made and re-render the whole job for nothing.
                if outcome.status == APPLIED and len(ctx.replaced) == replaced_before \
                        and set(outcome.invalidated or ()) & set(RENDER_BOUND_STAGES):
                    stages = "/".join(sorted(set(outcome.invalidated) & set(RENDER_BOUND_STAGES)))
                    rebuilt = rebuild_artifact(ctx, reason=f"{defect.spec.strategy} invalidated {stages}")
                    if rebuilt.status in {FAILED, NOOP}:
                        outcome = rebuilt
                        break
                    if rebuilt.detail not in outcome.detail:
                        outcome = RepairOutcome(APPLIED, f"{outcome.detail}; {rebuilt.detail}",
                                               changed=tuple(outcome.changed) + tuple(rebuilt.changed),
                                               invalidated=outcome.invalidated)
                    ctx.notes.append(f"rebuild after {defect.spec.strategy}: {rebuilt.detail}")
                state_now = state_signature(ctx)
                if not ctx.dry_run and state_now == state_before:
                    # Strategy claims it applied but the artifact bytes are identical: a no-op dressed
                    # as a fix, and the most convenient way for a pipeline to hide a defect. Path names
                    # alone would be the wrong test — rewriting a file with new bytes is progress.
                    outcome = RepairOutcome(NOOP, f"{defect.spec.strategy} reported '{outcome.status}' "
                                                  f"without changing any artifact bytes")
                    break
                if not revalidate:
                    break
                try:
                    fresh = revalidate() or {}
                except Exception as exc:
                    outcome = RepairOutcome(FAILED, f"revalidation could not run: {type(exc).__name__}: {exc}")
                    break
                still = [row for row in classify(fresh) if row.class_id == defect.class_id
                         and (row.scene_id or None) == (defect.scene_id or None)]
                if not still:
                    outcome = RepairOutcome(outcome.status, outcome.detail + f"; revalidation after attempt {attempt} "
                                            f"no longer reports {defect.class_id}")
                    defect.status = "repaired"
                    break
                outcome = RepairOutcome(outcome.status, outcome.detail + f"; {defect.class_id} still present after "
                                        f"attempt {attempt}: {still[0].message[:120]}")
                # Loop guard inside one pass: if the bytes the next attempt would read are the same bytes
                # the last attempt already failed on, another attempt is a repeat, not a retry.
                state = state_signature(ctx)
                if fingerprint(defect, ctx) == key and state in states_seen and not outcome.transient:
                    # Nothing new was written and the artifact is byte-identical, so the next attempt
                    # would feed on exactly what the last one already consumed. Loop, not retry.
                    outcome = RepairOutcome(REPLAYED, f"no new artifact state after attempt {attempt}; "
                                                      f"refusing to repeat the same repair")
                    defect.status = "permanent"
                    defect.detail = outcome.detail
                    break
                # Record the state this attempt ended in: a next attempt that starts from exactly this
                # state, on the same fingerprint, would be repeating work rather than retrying it.
                states_seen.add(state)
            if defect.status not in {"repaired", "planned"}:
                if outcome.status == UNAVAILABLE:
                    defect.status = "deferred"
                    deferred += 1
                    defect.detail = f"{outcome.detail}" + (f" (needs {outcome.requires})" if outcome.requires else "")
                elif outcome.status in {FAILED, REFUSED} or outcome.permanent:
                    defect.status = "permanent" if outcome.permanent else "open"
                    defect.detail = outcome.detail
                else:
                    defect.status = "open"
                    defect.detail = outcome.detail
            actions.append({"defect": defect.as_dict(), "outcome": outcome.__dict__,
                            "artifacts_changed": sorted(set(ctx.changed) - baseline)})
        finally:
            if not dry_run:
                release_repair(root, key, status=defect.status, detail=defect.detail or "")
            attempts_log.append({"fingerprint": key, "class": defect.class_id,
                                 "scene_id": defect.scene_id, "strategy": defect.spec.strategy,
                                 "attempts": defect.attempts, "status": defect.status})

    # Any critical finding that is not *provably* cleared blocks publishing. That includes "deferred":
    # the engine knew the defect existed and could not act on it, which is a blocker, not a pass. A
    # real production run had a critical visual-repetition finding deferred here and the report still
    # said publishable — which is the exact failure this mission exists to prevent.
    # Keep the package's binding truthful about the bytes that will actually ship.
    rebind = None
    if not dry_run and ctx.replaced:
        try:
            # What the artifact measured *before* this pass touched it — never the hash the manifest
            # claims, which would make the comparison below a tautology.
            rebind = rebind_manifest(ctx, before_sha=before_hashes.get("video"))
        except OSError as exc:
            rebind = {"skipped": f"could not rewrite the package manifest: {type(exc).__name__}"}

    # Final acceptance re-measures the artifact and treats *whatever it finds* as blocking. Without
    # this, the per-defect loop only ever looked for the class it had already seen, so a repair that
    # broke something else — an in-place loudness fix that invalidates the manifest binding, say —
    # was reported as a clean success.
    final_report = None
    if revalidate and not dry_run:
        try:
            final_report = revalidate() or {}
        except Exception as exc:
            final_report = None
            defects.append(Defect(class_id="unclassified_critical", gate="revalidation",
                                  message=f"the final independent re-measurement could not run: "
                                          f"{type(exc).__name__}: {exc}"[:300],
                                  status="permanent",
                                  detail="a repair pass whose verification step crashed has no evidence, "
                                         "so it cannot be published"))
        if final_report is not None:
            for extra in classify(final_report):
                if not any(existing.class_id == extra.class_id
                           and (existing.scene_id or None) == (extra.scene_id or None)
                           for existing in defects):
                    extra.status = "permanent" if not extra.spec.recoverable else "open"
                    extra.detail = ("found by the final independent re-measurement after the repairs; "
                                    "this defect was not present in the report that started this pass")
                    defects.append(extra)
                    actions.append({"defect": extra.as_dict(),
                                    "outcome": RepairOutcome(FAILED, extra.detail).__dict__})

    planned = [defect for defect in defects if defect.status == "planned"]
    unresolved = [defect for defect in defects if defect.status != "repaired"]
    after_hashes = {}
    if ctx.video and Path(ctx.video).is_file():
        after_hashes["video"] = _sha(Path(ctx.video))
    # Certification is judged on the LAST measurement of the bytes that would ship: the post-repair
    # re-measurement when there was one, otherwise the report the caller handed us.
    certification_source = final_report if final_report is not None else (qa_report or {})
    final_blocking_unverified = list(certification_source.get("publish_blocking_unverified") or [])
    if isinstance(rebind, dict) and rebind.get("sha256") and "artifact_binding" in final_blocking_unverified:
        # `artifact_binding` shows up as an unverified gap for a reason this engine itself caused:
        # replacing bytes leaves the manifest's recorded SHA-256 stale. The re-bind above repaired that
        # paperwork, and only that — it is refused outright when the manifest did not describe the
        # pre-repair artifact, so a genuine mismatch can never be laundered into a pass.
        final_blocking_unverified = [row for row in final_blocking_unverified if row != "artifact_binding"]
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "package_dir": root.as_posix(),
        "video": str(ctx.video) if ctx.video else None,
        "limit": limit, "dry_run": dry_run,
        "defects": [defect.as_dict() for defect in defects],
        "actions": actions,
        "attempts": attempts_log,
        "duplicate_jobs_skipped": skipped,
        "repaired": [defect.class_id for defect in defects if defect.status == "repaired"],
        "deferred": [defect.as_dict() for defect in defects if defect.status == "deferred"],
        "permanent": [defect.as_dict() for defect in defects if defect.status == "permanent"],
        "counts": {"classified": len(defects), "repaired": sum(1 for d in defects if d.status == "repaired"),
                   "deferred": sum(1 for d in defects if d.status == "deferred"),
                   "permanent": sum(1 for d in defects if d.status == "permanent"),
                   "skipped": skipped, "planned": len(planned),
                   "attempts": sum(d.attempts for d in defects)},
        "invalidated_stages": sorted({stage for action in actions
                                      for stage in ((action["outcome"] or {}).get("invalidated") or [])}),
        "artifacts_changed": sorted(ctx.changed),
        "artifacts_replaced": list(ctx.replaced),
        "manifest_rebind": rebind,
        "post_repair_findings": [defect.as_dict() for defect in defects
                                 if "final independent re-measurement" in (defect.detail or "")],
        "video_changed_bytes": bool(before_hashes.get("video") and after_hashes.get("video")
                                    and before_hashes["video"] != after_hashes["video"]),
        # One word a CI log can be searched for. "BLOCKED" means a critical defect is still open: the
        # status is derived from the per-defect outcomes, never asserted independently of them.
        "status": ("CLEAN" if not defects else
                   "PLANNED" if planned else
                   "BLOCKED" if unresolved else "REPAIRED"),
        "planned": [defect.as_dict() for defect in planned],
        "revalidated": bool(revalidate),
        # Two separate questions. "repaired" asks whether the defects the engine could see are gone;
        # "qa_certified" asks whether the independent gate actually vouches for these bytes. A pass with
        # certified=False means the measurement is missing or negative, never that it succeeded.
        # Certification requires BOTH halves of the gate's verdict: no measured blocker, and no
        # mandatory gate that failed to run. Either one alone is enough to refuse.
        "qa_certified": (bool(certification_source) and not final_blocking_unverified
                        and not (certification_source or {}).get("blocking_failures")
                        # A pass that is still holding an unresolved or deferred critical finding must not
                        # describe those bytes as certified, even if its last measurement came back empty.
                        # "The gate saw nothing wrong" and "this pass could not show the defect was cleared"
                        # are different statements, and only the conjunction is safe to publish on.
                        and not unresolved),
        # A dry run plans; it repairs nothing, so it can never certify an artifact. Same for a pass that
        # could not revalidate: "we think it is fixed" is not a publish permission.
        # `unresolved` now includes anything the final re-measurement found, so this cannot certify a
        # pass that traded one defect for another.
        "publish_allowed": ((not unresolved) and bool(revalidate) and not dry_run
                            and not final_blocking_unverified),
        # Requirement 12, in order: classification, root cause, affected scene, the repair that was
        # actually attempted, how many times, what revalidation concluded, and what still blocks.
        "remaining_blockers": [{"class": defect.class_id, "stage": defect.spec.stage,
                                "scene_id": defect.scene_id, "t_start": defect.t_start,
                                "gate": defect.gate, "gates": defect.as_dict()["gates"],
                                "root_cause": defect.spec.root_cause, "evidence": defect.evidence,
                                "attempted_repair": defect.spec.strategy or "(none: no automated repair exists)",
                                "attempts": defect.attempts, "status": defect.status,
                                "revalidated": defect.status == "repaired",
                                "revalidation_result": ("cleared" if defect.status == "repaired"
                                                        else "not run" if not revalidate else "still present"),
                                "detail": defect.detail,
                                "action": defect.spec.note or "needs human or provider input"}
                               for defect in unresolved],
        "elapsed_seconds": round(time.time() - started, 2),
        "policy": {"never_substitute_lower_quality": True, "quality_scaling_enabled": bool(ctx.plan.get("scaling_allowed")),
                   "permanent_classes": sorted(k for k, v in DEFECT_CLASSES.items() if not v.recoverable),
                   "unverified_mandatory_gate_blocks_publish": True,
                   "loop_guard": "fingerprint(defect class, scene, strategy, artifact sha256)"},
    }
    try:
        _write_json(root / REPORT_NAME, report)
    except OSError:
        pass
    note(f"classified {len(defects)} defect(s); repaired {report['counts']['repaired']}, "
         f"deferred {deferred}, permanent {report['counts']['permanent']}")
    return report


def rebind_manifest(ctx: RepairContext, *, before_sha: str | None) -> dict | None:
    """Update the package's own binding to the bytes the repair actually produced.

    An artifact repaired in place leaves stale paperwork behind: ``production_manifest.json`` still
    names the SHA-256 of the superseded file, so independent QA correctly reports the binding as
    unverified and a genuinely successful repair could never be certified. Re-binding is bookkeeping,
    not judgement, and it is deliberately narrow:

    * only runs when this pass replaced the artifact;
    * only when there is a measurement of the pre-repair bytes to check against — no evidence, no
      re-bind, because a guard that runs only when it happens to have proof is not a guard;
    * only when the recorded hash matched those pre-repair bytes. Paperwork that lied about the original
      artifact stays broken, because a repair must not launder a mismatch;
    * the previous manifest and both hashes are recorded under ``repair/`` so the change is auditable
      and reversible.
    """
    if not ctx.replaced or not ctx.video or not Path(ctx.video).is_file():
        return None
    if not before_sha:
        # Nothing measured the artifact before this pass wrote to it, so honesty cannot be established.
        return {"skipped": "the pre-repair artifact was never measured; refusing to re-bind on trust"}
    manifest_path = _find_package_file(Path(ctx.package_dir), "production_manifest.json")
    if manifest_path is None:
        return None
    document = _json_read(manifest_path, default=None)
    if not isinstance(document, dict):
        return None
    section = document.get("video") if isinstance(document.get("video"), dict) else {}
    recorded = str(section.get("sha256") or "").lower()
    if not recorded:
        return None
    if recorded != str(before_sha).lower():
        return {"skipped": "the recorded hash did not describe the pre-repair artifact; leaving the "
                           "mismatch visible rather than re-binding over it"}
    after_sha = _sha(Path(ctx.video))
    if not after_sha or after_sha == recorded:
        return None
    backup = Path(ctx.package_dir) / "repair" / "backup" / f"{manifest_path.name}.pre-repair"
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.is_file():
        shutil.copy2(manifest_path, backup)
    document["video"] = {**section, "sha256": after_sha, "file": Path(ctx.video).name,
                         "bytes": Path(ctx.video).stat().st_size}
    _write_json(manifest_path, document)
    ctx.changed.add(str(manifest_path))
    record = {"manifest": manifest_path.name, "previous_sha256": recorded, "sha256": after_sha,
              "bytes": document["video"]["bytes"], "backup": backup.name,
              "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _write_json(Path(ctx.package_dir) / "repair" / "manifest_rebind.json", record)
    return record


# --- checkpoint-based recovery (requirement 7/8) ----------------------------------------------

@dataclass
class Checkpoint:
    """Per-unit progress so an interrupted run resumes from the unit it stopped on."""

    path: Path
    payload: dict

    @classmethod
    def load(cls, path: str | Path, *, label: str) -> "Checkpoint":
        target = Path(path)
        payload = {"label": label, "units": {}, "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if target.is_file():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("label") == label:
                    payload = loaded
            except (OSError, ValueError):
                pass      # a corrupt checkpoint must not resume from unknown state, nor crash the run
        return cls(target, payload)

    def done(self, unit: str) -> bool:
        record = self.payload["units"].get(unit)
        return bool(record and record.get("status") == "done")

    def pending(self, units: Sequence[str]) -> list[str]:
        return [unit for unit in units if not self.done(unit)]

    def mark(self, unit: str, *, status: str, artifact: str | None = None, detail: str = "") -> None:
        entry = {"status": status, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "detail": detail[:300]}
        if artifact:
            entry["sha256"] = _sha(Path(artifact))
            entry["artifact"] = Path(artifact).name
        self.payload["units"][unit] = entry
        self.flush()

    def flush(self) -> None:
        try:
            _write_json(self.path, self.payload)
        except OSError:
            pass

    def summary(self) -> dict:
        units = self.payload["units"]
        return {"total": len(units),
                "done": sum(1 for row in units.values() if row.get("status") == "done"),
                "failed": sum(1 for row in units.values() if row.get("status") == "failed")}


def resume_chapter_render(chapters: Sequence[Mapping], *, render: Callable[[Mapping, Path], Any],
                          cache_dir: str | Path, out_dir: str | Path) -> dict:
    """Render chapters, skipping any already recorded as done with the artifact still present.

    This is the documentary "resumable chapter rendering" path: the checkpoint records the produced
    file's SHA-256, so a chapter whose output was deleted or modified is rendered again, while every
    intact chapter survives an interruption untouched.
    """
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)   # a first run has nothing to resume from yet
    checkpoint = Checkpoint.load(Path(cache_dir) / "chapter_checkpoint.json", label="chapters")
    results: list[dict] = []
    for chapter in chapters:
        unit = str(chapter.get("chapter_id") or chapter.get("id") or f"chapter-{len(results) + 1}")
        target = out_root / f"{unit}.mp4"
        if checkpoint.done(unit) and target.is_file() and target.stat().st_size > 0:
            stored = (checkpoint.payload["units"][unit] or {}).get("sha256")
            if not stored or stored == _sha(target):
                results.append({"chapter_id": unit, "status": "reused", "artifact": target.name})
                continue
            checkpoint.mark(unit, status="stale", detail="recorded artifact hash no longer matches")
        try:
            produced = render(chapter, target)
        except Exception as exc:
            checkpoint.mark(unit, status="failed", detail=f"{type(exc).__name__}: {exc}")
            results.append({"chapter_id": unit, "status": "failed", "detail": f"{type(exc).__name__}: {exc}"})
            continue
        # Renderers return all sorts: a path, a byte count from write_bytes(), or nothing at all.
        # Trust the returned value only when it is a readable path, then fall back to the target we
        # handed the renderer — refusing to mark a chapter done on a value we cannot verify.
        path = Path(str(produced)) if isinstance(produced, (str, Path)) else target
        if not path.is_file() and target.is_file():
            path = target
        if not path.is_file() or path.stat().st_size == 0:
            checkpoint.mark(unit, status="failed", artifact=str(path), detail="renderer produced no readable file")
            results.append({"chapter_id": unit, "status": "failed", "detail": "no output"})
            continue
        checkpoint.mark(unit, status="done", artifact=str(path))
        results.append({"chapter_id": unit, "status": "rendered", "artifact": path.name})
    return {"checkpoint": checkpoint.path.as_posix(), "summary": checkpoint.summary(), "results": results}
# --- build-directory integration (requirement 17: the same engine, all three pipelines) ----------
#
# These helpers exist so the recovery loop is *one* call from a workflow, with the same inputs the
# independent QA already uses. Nothing here invents a delivery target: an undeclared loudness target
# stays advisory, exactly as Mission 05 decided, because a repair driven by an imagined requirement
# would "fix" the artifact into a different product.

PACKAGE_FILES = {
    "production_manifest.json": "manifest",
    "quality_report.json": "quality_report",
    "asset_manifest.json": "asset_manifest",
    "research.json": "research",
    "narration_scenes.json": "narration_scenes",
}


PACKAGE_DIR_NAME = "shared_review_package"


def _package_roots(package_dir: Path) -> list[Path]:
    """A job directory and its review-package subdirectory, wherever they exist.

    The three pipelines are not uniform: the documentary writes ``quality_report.json`` next to the job,
    the news short writes its manifest into the review package. Searching both (job dir first) keeps one
    recovery entry point honest for all three instead of inventing a third layout.
    """
    root = Path(package_dir)
    candidates = [root, root / PACKAGE_DIR_NAME]
    return [path for path in candidates if path.is_dir()] or [root]


def _find_package_file(package_dir: Path, name: str) -> Path | None:
    for base in _package_roots(package_dir):
        candidate = base / name
        if candidate.is_file():
            return candidate
    return None


def _package_json(package_dir: Path, name: str) -> Any:
    found = _find_package_file(Path(package_dir), name)
    return _json_read(found, default=None) if found else None


def load_build_inputs(package_dir: str | Path, video: str | Path | None = None,
                      *, scene_file: str | Path | None = None) -> dict:
    """Collect what the build left behind. Absent files are absent claims, never assumed claims."""
    root = Path(package_dir)
    manifest = _package_json(root, "production_manifest.json") or {}
    quality = _package_json(root, "quality_report.json") or {}
    assets = _package_json(root, "asset_manifest.json") or {}
    research = _package_json(root, "research.json") or {}
    narration = _package_json(root, "narration_scenes.json") or []
    if not isinstance(manifest, dict):
        manifest = {}
    if not isinstance(quality, dict):
        quality = {}
    # Artifact discovery, in order of trust: what the caller pointed at, what the manifest names
    # (resolved against the job dir, the review package and the output dir), then the newest video the
    # job actually contains. The last resort is bounded to this job directory, so a stray render
    # elsewhere on the machine can never be repaired by mistake.
    manifest_probe = _package_json(root, "production_manifest.json") or {}
    manifest_probe = manifest_probe if isinstance(manifest_probe, dict) else {}
    named = str((manifest_probe.get("video") or {}).get("file") or manifest_probe.get("video_path") or "")
    searched = ([Path(video)] if video else []) \
        + [base / named for base in ([root, root / PACKAGE_DIR_NAME, root.parent]
                                     + ([Path(str(video)).parent] if video else [])) if named] \
        + [root / leaf for leaf in ("final_video.mp4", "video.mp4")]
    artifact = next((path for path in searched if path.is_file() and path.stat().st_size > 0), None)
    if artifact is None:
        inside = [path for path in root.rglob("*.mp4")
                  if "qa_independent" not in path.parts and "backup" not in path.parts
                  and path.stat().st_size > 0]
        artifact = max(inside, key=lambda path: path.stat().st_mtime) if inside else None

    scenes: list = []
    for candidate in (scene_file, manifest.get("scene_file"),
                      _find_package_file(root, "narration_scenes.json")):
        if not candidate:
            continue
        payload = _json_read(Path(candidate), default=None)
        if isinstance(payload, Mapping):
            payload = payload.get("scenes") or []
        if isinstance(payload, Sequence) and payload:
            scenes = [dict(row) for row in payload if isinstance(row, Mapping)]
            break
    if not scenes:
        for source in (manifest.get("scenes"), (quality.get("scenes") if isinstance(quality, dict) else None),
                      (research.get("scenes") if isinstance(research, Mapping) else None)):
            if isinstance(source, Sequence) and source:
                scenes = [dict(row) for row in source if isinstance(row, Mapping)]
                break
    if scenes and isinstance(assets, Mapping) and assets.get("assets"):
        by_scene: dict[int, list] = {}
        for record in assets["assets"]:
            if not isinstance(record, Mapping):
                continue
            index = int(record.get("scene") or record.get("scene_index") or 0)
            if index >= 1:
                by_scene.setdefault(index, []).append(dict(record))
        if by_scene:
            scenes = [{**row, "scene_id": str(row.get("scene_id") or f"scene-{position}"),
                       "assets": row.get("assets") or by_scene.get(position, [])}
                      for position, row in enumerate(scenes, 1)]

    video_section = dict(manifest.get("video") or {})
    expected: dict[str, Any] = {}
    for key, sources in (("resolution", (video_section, quality)), ("fps", (video_section, quality)),
                         ("duration_seconds", (video_section, quality)), ("aspect", (video_section, manifest))):
        for source in sources:
            if isinstance(source, Mapping) and source.get(key) not in (None, "", 0):
                expected[key] = source[key]
                break
    # Loudness is blocking only when the *pipeline* declared the target. A repair must not chase a
    # number nobody agreed to; that is how a master gets ruined to satisfy an assumption.
    loudness = None
    declared_target = False
    for source in (manifest.get("delivery"), quality.get("delivery"), quality, manifest):
        if isinstance(source, Mapping) and source.get("target_lufs") is not None:
            loudness = source.get("target_lufs")
            declared_target = True
            break
    if loudness is not None:
        expected["target_lufs"] = loudness
        expected["target_lufs_declared"] = declared_target

    caption_section = manifest.get("captions")
    captions = manifest.get("captions_file")
    if not captions and isinstance(caption_section, Mapping):
        captions = caption_section.get("file")
    claims = {"language": manifest.get("language") or "", "scenes": scenes,
              "research": research or manifest.get("research") or {}, "quality_report": quality,
              "assets": (assets.get("assets") if isinstance(assets, Mapping) else assets) or [],
              "narration_scenes": narration,
              "video_sha256": video_section.get("sha256") or ""}
    return {"package_dir": root, "video": artifact, "manifest": manifest, "quality_report": quality,
            "assets": assets, "research": research, "scenes": scenes, "claims": claims,
            "expected": expected, "captions": captions, "script": manifest.get("script") or {}}


def run_final_qa(inputs: Mapping) -> dict:
    """Independent QA over the loaded build. Tool-absent environments report UNAVAILABLE, not success."""
    video = inputs.get("video")
    if video is None or not Path(video).is_file():
        return {"status": "UNAVAILABLE", "blocking_failures": [],
                "gates": {}, "error": "no renderable artifact found in the build directory"}
    try:
        from src.final_video_qa import validate
    except Exception as exc:  # the QA module itself is optional in a slim runner
        return {"status": "UNAVAILABLE", "blocking_failures": [], "gates": {},
                "error": f"independent QA unavailable: {type(exc).__name__}: {exc}"}
    try:
        return validate(Path(video), manifest=inputs.get("manifest") or {}, captions=inputs.get("captions"),
                        scenes=list(inputs.get("scenes") or []), claims=inputs.get("claims") or {},
                        expected={key: value for key, value in (inputs.get("expected") or {}).items()
                                  if value is not None},
                        evidence_dir=Path(inputs["package_dir"]) / "qa_independent")
    except FileNotFoundError as exc:
        return {"status": "UNAVAILABLE", "blocking_failures": [], "gates": {}, "error": str(exc)}
    except Exception as exc:
        # A QA pass that could not finish is not a QA pass that found nothing. Everything downstream
        # stays unverified -- and therefore unpublished -- instead of going green on a missing check.
        return {"status": "UNAVAILABLE", "blocking_failures": [], "gates": {},
                "error": f"independent QA raised {type(exc).__name__}: {str(exc)[:240]}"}


def recover_build(package_dir: str | Path, *, video: str | Path | None = None,
                  scene_file: str | Path | None = None, providers: Mapping | None = None,
                  plan: Mapping | None = None, limit: int | None = None, dry_run: bool = False,
                  notes: Callable[[str], None] | None = None,
                  build_error: str | None = None) -> dict:
    """The single entry point a pipeline calls: QA the artifact, repair it, re-validate, report.

    Returns the structured recovery report. When the independent QA cannot run at all the report says
    ``revalidated: false`` with ``qa_status: UNAVAILABLE`` and forbids publishing — a build we cannot
    measure is not a build that passed.
    """
    root = Path(package_dir)
    inputs = load_build_inputs(root, video, scene_file=scene_file)
    if build_error and not (inputs.get("video") and Path(inputs["video"]).is_file()):
        report = repair_package(root, video=None, qa_report=None, build_error=build_error,
                                limit=limit, dry_run=dry_run, notes=notes)
        report["qa_status"] = "SKIPPED"
        report["reason"] = "no artifact exists to repair; classified from the build failure alone"
        report["status"] = "BLOCKED" if report["remaining_blockers"] else "CLEAN"
        return report

    first = run_final_qa(inputs)
    if first.get("status") == "UNAVAILABLE":
        note = notes or (lambda message: None)
        note(f"independent QA could not run: {first.get('error')}")
        return {"schema_version": SCHEMA_VERSION, "package_dir": root.as_posix(),
                "video": str(inputs.get("video")) if inputs.get("video") else None,
                "status": "UNAVAILABLE", "qa_status": "UNAVAILABLE", "reason": first.get("error"),
                "defects": [], "actions": [],
                "attempts": [], "counts": {"classified": 0, "repaired": 0, "deferred": 0, "permanent": 0,
                                           "skipped": 0, "attempts": 0},
                "repaired": [], "deferred": [], "permanent": [], "invalidated_stages": [],
                "artifacts_changed": [], "revalidated": False, "publish_allowed": False,
                "video_changed_bytes": False, "limit": max_attempts() if limit is None else limit,
                "remaining_blockers": [{"class": "unclassified_critical", "scene_id": None,
                                        "root_cause": "the independent QA tool could not run",
                                        "attempts": 0, "status": "permanent",
                                        "detail": str(first.get("error"))[:300],
                                        "action": "install ffmpeg / restore the QA module, then re-run"}],
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    def revalidate() -> dict:
        return run_final_qa(load_build_inputs(root, video, scene_file=scene_file))

    merged = dict(first)
    if build_error:
        merged["blocking_failures"] = list(merged.get("blocking_failures") or []) + [
            {"gate": "build", "message": build_error[:300], "severity": "CRITICAL"}]
    report = repair_package(root, video=inputs.get("video"), qa_report=merged,
                            manifest=inputs.get("manifest"), scenes=inputs.get("scenes"),
                            providers=providers, plan=plan or {"target_lufs": (inputs.get("expected") or {}).get("target_lufs"),
                                                               "video_seconds": (inputs.get("expected") or {}).get("duration_seconds"),
                                                               "language": (inputs.get("claims") or {}).get("language")},
                            limit=limit, dry_run=dry_run, revalidate=revalidate, notes=notes)
    report["qa_status"] = first.get("status")
    report["qa_status_after"] = (report.get("revalidation") or {}).get("status")
    return report


# --- stage-level checkpoints (requirement 7/8) ---------------------------------------------------

def invalidated_from(resume_from: str | None, stages: Sequence[tuple]) -> list[str]:
    """Everything that must be redone once production resumes at ``resume_from``.

    Two sources of truth, unioned: the contract's own order (a stage's successors in
    ``core.documentary_stage_gates.STAGES`` cannot be trusted after an earlier stage re-runs) and the
    engine's dependency graph, which knows that re-doing narration invalidates captions and the mix.
    The contract uses different names for some stages, so the order is what makes this work for all
    three pipelines without inventing a mapping nobody maintains.
    """
    if not resume_from:
        return []
    names = [str(name) for name, _ in stages]
    positional = names[names.index(resume_from) + 1:] if resume_from in names else []
    return sorted(set(positional) | set(downstream({resume_from})))


def stage_checkpoint(build_dir: str | Path, *, stages: Sequence[tuple] | None = None,
                     record: bool = True) -> dict:
    """Seal each production stage whose required artifacts exist, hash them, and name the resume point.

    Uses the documentary six-stage contract (``core.documentary_stage_gates.STAGES``) when it can be
    imported, so the checkpoint is the *existing* production contract and not a parallel invention.
    A stage counts as complete only while the recorded SHA-256 still matches the file on disk — a
    partially-written artifact after an interrupted run is treated as unfinished, never as finished.
    """
    root = Path(build_dir)
    if stages is None:
        try:
            from core.documentary_stage_gates import STAGES as stages  # type: ignore
            stages = tuple(stages)
        except Exception:
            stages = ()
    if not stages:
        return {"schema_version": SCHEMA_VERSION, "stages": {}, "resume_from": None,
                "complete": False, "reason": "no stage contract is available"}
    done: dict[str, dict] = {}
    resume_from = None
    for name, required in stages:
        artifacts = {}
        missing = [str(name_file) for name_file in required]
        for name_file in required:
            path = root / str(name_file)
            digest = _sha(path) if path.is_file() else None
            if digest:
                artifacts[str(name_file)] = {"sha256": digest, "bytes": path.stat().st_size}
                missing.remove(str(name_file))
        sealed = bool(artifacts) and not missing
        done[str(name)] = {"complete": sealed, "artifacts": artifacts, "missing": missing}
        if not sealed and resume_from is None:
            resume_from = str(name)
    checkpoint = {"schema_version": SCHEMA_VERSION, "build_dir": root.as_posix(),
                  "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "stages": done, "resume_from": resume_from, "complete": resume_from is None,
                  "invalidated": invalidated_from(resume_from, stages)}
    if record:
        try:
            _write_json(root / "stage_checkpoint.json", checkpoint)
        except OSError:
            pass
    return checkpoint
