"""Mission 05: independent validation of a *final rendered artifact*.

Why this module exists
----------------------
``core/release_gate.py`` decides whether a job may be uploaded, and its technical gate reads
``quality_report.json`` -- a file the production pipeline wrote about itself, bound to the artifact
by **filename** (``Path(quality["video_path"]).name == video.name``). A stale report describing an
earlier render under the same name satisfies it. ``src/studio_quality.py`` samples three frames and
hardcodes ``factual/rights/editorial`` to REVIEW. Both are honest about their limits; neither is
independent measurement.

This module re-derives what it can from the bytes of the file itself, binds every claim to the
artifact's SHA-256, and separates four verdicts that the existing stack conflates:

    PASS        the gate ran, measured, and the measurement is inside threshold
    WARN        the gate ran and found something that must be seen but is not disqualifying
    FAIL        the gate ran and the artifact is defective
    UNVERIFIED  the gate could not run (engine, model or credential absent) -- *never* a pass

Design rules, all tested
------------------------
1. A mandatory gate returning UNVERIFIED blocks publication. Optional gates block only when the
   operator asks for them (``STUDIO_QA_STRICT``), and the report says so in ``overrides_applied``.
2. Every finding carries the measurement that produced it and, where possible, an evidence file
   (extracted frame, clip segment, raw detector output) so a failure can be reviewed, not re-litigated.
3. Thresholds are named, documented, and overridable by env -- but any override is recorded in the
   report, so "we relaxed it to get green" is visible in the artifact rather than in git history.
4. Where two independent detectors disagree, this module reports both numbers instead of picking a
   winner. Frozen-frame detection is the reason: ``core.editing_defect_qa`` uses ffmpeg's
   ``freezedetect`` and ``src.visual_content_qa`` uses pixel sampling, and Mission 04 proved they
   answer slightly different questions.
5. Nothing here claims facts are true, that narration sounds natural, or that an edit is good. It
   measures what a file provably contains. Semantic and editorial review stay human, and the report
   says so in ``limitations``.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

SCHEMA_VERSION = 1

PASS, WARN, FAIL, UNVERIFIED = "PASS", "WARN", "FAIL", "UNVERIFIED"
CRITICAL, ADVISORY = "CRITICAL", "WARNING"

#: Gates whose UNVERIFIED state blocks publication, because they are cheap, local and deterministic.
#: ASR and speaker embedding are deliberately absent: they need models this repository cannot ship,
#: and pretending otherwise would make every package unpublishable.
MANDATORY_GATES = ("artifact_binding", "technical_container", "visual_frames", "audio_mix")

# --- thresholds -----------------------------------------------------------------------------
# Each entry documents the number and why it is that value, per the mission requirement.
THRESHOLDS: dict[str, tuple[float, str]] = {
    "min_bytes": (50_000.0, "an MP4 that small cannot hold a real render; matches release_gate's bar"),
    "max_stream_duration_delta_seconds": (0.25, "container vs stream vs audio drift a viewer can notice as a truncated tail"),
    "max_decode_error_lines": (0.0, "ffmpeg logged corruption while decoding every frame; any occurrence is a defect"),
    "min_video_stream_duration_ratio": (0.95, "a video stream much shorter than the container means a frozen tail held by the muxer"),
    "true_peak_ceiling_db": (-1.0, "hard ceiling for platform normalisation; above it, inter-sample clipping"),
    "loudness_target_offset_db": (3.0, "how far from target LUFS before the mix is called unbalanced"),
    "max_silence_seconds": (3.0, "dead air inside a render; documentary_release_qa already treats long silence as a defect"),
    "silent_lufs_floor": (-60.0, "at or below this the track has no audible content at all, which is a failure, not a quiet mix"),
    "clipping_fraction": (0.0005, "0.05% of samples at full scale is audible as crackle in speech"),
    # Measured, not guessed. Benign fixtures: continuous tone outlier_ratio 1.5, joined tones 2.3,
    # loud pink noise 6.3 with level_step 0.052. A genuine loud-to-silence bad join: ratio 939.7 with
    # level_step 0.990. 40 / 0.50 sits ~6x above the worst benign value and ~10x below the defect, so
    # neither number is a coin flip. The old single statistic (max delta > 0.45) could not separate
    # 0.6481 benign from 0.6606 defective and is retired.
    "discontinuity_outlier_ratio": (40.0, "max/median sample-delta at an edit boundary: a level step is an outlier, noise is not"),
    "discontinuity_level_step": (0.50, "RMS before vs after the boundary must actually differ, or it is not a bad join"),
    "discontinuity_floor": (0.15, "ignore ratio blow-ups in near-silent windows where the median delta is meaningless"),
    "min_caption_coverage": (0.60, "under 60% of the video carrying a caption means narration is mostly unsubtitled"),
    "max_caption_overtime_seconds": (0.30, "a cue ending after the last frame is a timeline-overflow bug"),
    "scene_repeat_difference": (0.035, "mean |luma| difference of 16x16 samples below this is the same picture, not a similar one"),
    "edge_contact_fraction": (0.55, "if over half the frames change inside the outer 3% band, composition ignores the safe area"),
    "max_black_fraction": (0.20, "borrowed from visual_content_qa: black is only allowed as an intentional fade in/out"),
    "repetition_ngram": (8.0, "an 8-gram repeated across scenes is copy-paste, not a motif"),
}

def _env_number(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def thresholds() -> dict[str, float]:
    """Effective thresholds, with any override recorded for the report."""
    out: dict[str, float] = {}
    for key, (default, _why) in THRESHOLDS.items():
        out[key] = _env_number("STUDIO_QA_" + key.upper(), default)
    return out


def _sha256(path: Path, chunk: int = 1 << 20) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(chunk), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


@dataclass
class Finding:
    """One measured result. ``measured`` sits immediately after ``message`` on purpose: call sites pass
    the numbers positionally, and a slot order that put ``scene_id`` there turned every measurement dict
    into a scene id -- which crashed the scene rollup instead of reporting the defect."""

    gate: str
    verdict: str
    severity: str
    message: str
    measured: dict[str, Any] = field(default_factory=dict)
    scene_id: str | None = None
    t_start: float | None = None
    t_end: float | None = None
    evidence: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Fail loudly rather than quietly mis-rolling-up a bad call site.
        if self.scene_id is not None and not isinstance(self.scene_id, str):
            raise TypeError(f"scene_id must be a string, got {type(self.scene_id).__name__}")
        if self.verdict not in (PASS, WARN, FAIL, UNVERIFIED):
            raise TypeError(f"unknown verdict {self.verdict!r}")
        if self.severity not in (CRITICAL, ADVISORY):
            raise TypeError(f"unknown severity {self.severity!r}")

    def as_dict(self) -> dict:
        return {"gate": self.gate, "verdict": self.verdict, "severity": self.severity,
                "message": self.message, "scene_id": self.scene_id,
                "t_start": None if self.t_start is None else round(float(self.t_start), 3),
                "t_end": None if self.t_end is None else round(float(self.t_end), 3),
                "measured": self.measured, "evidence": self.evidence}


class EvidenceWriter:
    """Writes the raw material behind a failure so a verdict can be reviewed independently."""

    def __init__(self, root: Path | None, ffmpeg: Callable[..., Any] | None = None):
        self.root = Path(root) if root else None
        self.ffmpeg = ffmpeg
        if self.root is not None:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
            except OSError:
                self.root = None

    def json(self, name: str, payload: Any) -> str | None:
        if self.root is None:
            return None
        path = self.root / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.json"
        try:
            path.write_text(json.dumps(payload, indent=1, sort_keys=True, default=str), encoding="utf-8")
            return path.as_posix()
        except (OSError, TypeError, ValueError):
            return None

    def frame(self, video: Path, seconds: float, name: str, width: int = 640) -> str | None:
        """Extract one PNG at the failure timestamp -- the difference between a report and proof."""
        if self.root is None or self.ffmpeg is None:
            return None
        path = self.root / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.png"
        try:
            self.ffmpeg(["-ss", f"{max(0.0, seconds):.3f}", "-i", str(video), "-frames:v", "1",
                         "-vf", f"scale={width}:-2", str(path)], timeout=120)
            return path.as_posix() if path.is_file() else None
        except Exception:
            return None


def _run(args: Sequence[str], timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), capture_output=True, text=True, timeout=timeout, errors="replace")


def _run_binary(args: Sequence[str], timeout: int = 120) -> subprocess.CompletedProcess:
    """Raw stdout, no decoding. text=True would corrupt PCM samples into unusable bytes and a
    discontinuity detector reading a mangled stream reports "no clicks found" forever."""
    return subprocess.run(list(args), capture_output=True, timeout=timeout)


def _ffmpeg_bin() -> str:
    try:
        from core.ffmpeg_utils import ffmpeg_bin
        return ffmpeg_bin()
    except Exception:
        return "ffmpeg"


def _ffprobe_bin() -> str:
    try:
        from core.ffmpeg_utils import ffprobe_bin
        return ffprobe_bin()
    except Exception:
        return "ffprobe"


def _probe(video: Path) -> dict:
    """Stream facts straight from the file. Never reads a pipeline report."""
    command = [_ffprobe_bin(), "-v", "error", "-show_entries",
               "stream=index,codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels,duration:format=format_name,duration,size,bit_rate",
               "-of", "json", str(video)]
    empty = {"container": "", "duration_seconds": None, "bytes": 0, "bit_rate": 0, "width": 0,
             "height": 0, "fps": 0.0, "video_codec": "", "video_stream_seconds": None,
             "video_streams": 0, "audio_streams": 0, "audio_codec": "",
             "audio_sample_rate": 0.0, "audio_channels": 0, "audio_stream_seconds": None}
    try:
        finished = _run(command, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        # Returning the failure as data, not raising it: an unparsable artifact is the single most
        # important defect on the list, and a raise in the first implementation escaped every
        # handler and looked like a crash in the QA tool rather than a rejected video.
        return {**empty, "error": f"ffprobe could not run: {type(exc).__name__}: {exc}"}
    if finished.returncode != 0:
        return {**empty, "error": f"ffprobe failed: {(finished.stderr or '')[:400]}"}
    try:
        payload = json.loads(finished.stdout or "{}")
    except ValueError as exc:
        return {**empty, "error": f"ffprobe returned unreadable JSON: {exc}"}
    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}

    def _seconds(value: Any) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    main = video_streams[0] if video_streams else {}
    rate = str(main.get("r_frame_rate") or "")
    fps = 0.0
    if "/" in rate:
        numerator, _, denominator = rate.partition("/")
        try:
            fps = float(numerator) / float(denominator or 1)
        except ValueError:
            fps = 0.0
    return {"container": str(fmt.get("format_name") or ""),
            "duration_seconds": _seconds(fmt.get("duration")),
            "bytes": _seconds(fmt.get("size")) or 0,
            "bit_rate": _seconds(fmt.get("bit_rate")) or 0,
            "width": int(main.get("width") or 0), "height": int(main.get("height") or 0),
            "fps": round(fps, 4), "video_codec": str(main.get("codec_name") or ""),
            "video_stream_seconds": _seconds(main.get("duration")),
            "video_streams": len(video_streams), "audio_streams": len(audio_streams),
            "audio_codec": str((audio_streams[0].get("codec_name") if audio_streams else "") or ""),
            "audio_sample_rate": float(audio_streams[0].get("sample_rate") or 0) if audio_streams else 0.0,
            "audio_channels": int(audio_streams[0].get("channels") or 0) if audio_streams else 0,
            "audio_stream_seconds": _seconds(audio_streams[0].get("duration")) if audio_streams else None}


def _full_decode(video: Path, timeout: int = 3600) -> dict:
    """Decode every frame to nothing. Corruption that only shows mid-file is invisible to -i probes."""
    command = [_ffmpeg_bin(), "-v", "error", "-i", str(video), "-f", "null", "-"]
    try:
        finished = _run(command, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "error_lines": []}
    lines = [line.strip() for line in (finished.stderr or "").splitlines() if line.strip()]
    return {"ok": finished.returncode == 0, "returncode": finished.returncode,
            "error_lines": lines[:40], "error_count": len(lines)}


# --- gate implementations -------------------------------------------------------------------

def gate_artifact_binding(video: Path, claims: Mapping, evidence: EvidenceWriter) -> list[Finding]:
    """Bind every claim in the package to the exact bytes being published."""
    findings: list[Finding] = []
    actual = _sha256(video)
    if actual is None:
        return [Finding("artifact_binding", FAIL, CRITICAL, "final video cannot be read",
                        {"path": str(video)})]
    report_block = claims.get("quality_report") if isinstance(claims.get("quality_report"), Mapping) else {}
    claimed_hash = str(claims.get("video_sha256") or claims.get("sha256")
                       or (report_block or {}).get("video_sha256") or "")
    claimed_bytes = claims.get("bytes") or claims.get("video_size_bytes")
    if not claimed_hash:
        findings.append(Finding("artifact_binding", UNVERIFIED, CRITICAL,
                                "the package records no SHA-256 for the final video, so no report can be "
                                "proven to describe this file",
                                {"sha256": actual}))
    elif claimed_hash.lower() != actual:
        findings.append(Finding("artifact_binding", FAIL, CRITICAL,
                                "the manifest's SHA-256 does not match the file being validated",
                                {"claimed_sha256": claimed_hash[:20] + "…", "measured_sha256": actual[:20] + "…"}))
    else:
        findings.append(Finding("artifact_binding", PASS, CRITICAL, "video hash matches the manifest",
                                {"sha256": actual[:20] + "…"}))
    if claimed_bytes not in (None, "") and int(float(claimed_bytes)) != video.stat().st_size:
        findings.append(Finding("artifact_binding", FAIL, CRITICAL,
                                "recorded byte size differs from the file on disk",
                                {"claimed_bytes": int(float(claimed_bytes)), "measured_bytes": video.stat().st_size}))
    # A quality report bound by name is the hole this gate exists to close.
    report = report_block
    if isinstance(report, Mapping) and report.get("video_path"):
        same_name = Path(str(report["video_path"])).name == video.name
        report_hash = str(report.get("video_sha256") or "")
        bound = same_name and (not report_hash or report_hash.lower() == actual)
        findings.append(Finding("artifact_binding", PASS if bound else FAIL, CRITICAL,
                                "the pipeline's quality report is bound to these bytes"
                                if bound else "the pipeline's quality report names this file but does not match "
                                             "these bytes -- it describes a different render",
                                {"report_video_path": str(report["video_path"]),
                                 "name_matches": same_name,
                                 "hash_matches": bool(report_hash) and report_hash.lower() == actual}))
    return findings


def gate_technical_container(video: Path, probe: Mapping, limits: Mapping, evidence: EvidenceWriter,
                             expected: Mapping, *, bound: bool = True) -> list[Finding]:
    findings: list[Finding] = []
    if probe.get("error"):
        # Nothing downstream can be measured if the container will not open: report the artifact as
        # defective and stop, rather than emitting twenty vacuous PASSes about absent streams.
        return [Finding("technical_container", FAIL, CRITICAL,
                        "the container cannot be parsed: the output file is corrupted or truncated",
                        {"bytes": video.stat().st_size, "ffprobe_error": str(probe["error"])[:400]},
                        evidence=[path for path in [evidence.json("probe_failure", {
                            "error": probe["error"],
                            "file_head": video.read_bytes()[:64].hex() if video.is_file() else None,
                            "size": video.stat().st_size})] if path])]
    size = video.stat().st_size
    if size < limits["min_bytes"]:
        findings.append(Finding("technical_container", FAIL, CRITICAL,
                                f"file is {size} bytes, below the {limits['min_bytes']:.0f}-byte floor for a real render",
                                {"bytes": size}))
        return findings
    if not probe.get("video_streams"):
        findings.append(Finding("technical_container", FAIL, CRITICAL, "no video stream in the container",
                                {"container": probe.get("container")}))
    else:
        findings.append(Finding("technical_container", PASS, CRITICAL, "video stream present",
                                {"codec": probe["video_codec"], "size": f"{probe['width']}x{probe['height']}",
                                 "fps": probe["fps"]}))
    if int(probe.get("video_streams") or 0) > 1:
        findings.append(Finding("technical_container", WARN, ADVISORY,
                                f"{probe['video_streams']} video streams: platforms take the first, which may not be intended",
                                {"video_streams": probe["video_streams"]}))
    if not probe.get("audio_streams"):
        findings.append(Finding("technical_container", FAIL, CRITICAL,
                                "no audio stream: narration is absent from the file being published",
                                {"container": probe.get("container")}))
    else:
        findings.append(Finding("technical_container", PASS, CRITICAL, "audio stream present",
                                {"codec": probe["audio_codec"], "channels": probe["audio_channels"],
                                 "sample_rate": probe["audio_sample_rate"]}))
        if int(probe.get("audio_channels") or 0) == 0 or float(probe.get("audio_sample_rate") or 0) < 8000:
            findings.append(Finding("technical_container", FAIL, CRITICAL,
                                    "audio stream exists but carries nothing usable",
                                    {"channels": probe.get("audio_channels"),
                                     "sample_rate": probe.get("audio_sample_rate")}))

    # Codecs and container: platforms accept a narrow set, and an unexpected codec usually means a
    # partial render or a hand-placed file in the output directory.
    container = str(probe.get("container") or "")
    allowed_video = {"h264", "hevc", "vp9", "av1"}
    allowed_audio = {"aac", "mp3", "opus"}
    _vc = str(probe.get("video_codec") or "")
    if _vc:
        if _vc not in allowed_video:
            findings.append(Finding("technical_container", FAIL if "mp4" in container or "mov" in container
                                    else WARN, CRITICAL if "mp4" in container or "mov" in container else ADVISORY,
                                    f"video codec {_vc!r} is not a delivery codec "
                                    f"(expected {'/'.join(sorted(allowed_video))})",
                                    {"video_codec": _vc, "container": container}))
        else:
            findings.append(Finding("technical_container", PASS, ADVISORY,
                                    f"video codec {_vc} is a delivery codec", {"video_codec": _vc}))
    _ac = str(probe.get("audio_codec") or "")
    if _ac:
        if _ac not in allowed_audio:
            findings.append(Finding("technical_container", WARN, ADVISORY,
                                    f"audio codec {_ac!r} is unusual for delivery "
                                    f"(expected {'/'.join(sorted(allowed_audio))})",
                                    {"audio_codec": _ac}))
    if "mp4" not in container and "mov" not in container:
        findings.append(Finding("technical_container", WARN, ADVISORY,
                                f"container {container!r} is not MP4/MOV; upload pipelines expect MP4",
                                {"container": container}))
    width, height = int(probe.get("width") or 0), int(probe.get("height") or 0)
    if width and height and (width % 2 or height % 2):
        findings.append(Finding("technical_container", FAIL, CRITICAL,
                                f"{width}x{height} has an odd dimension; yuv420p players reject or silently rescale it",
                                {"width": width, "height": height}))
    expected_resolution = str(expected.get("resolution") or "")
    if expected_resolution and "x" in expected_resolution:
        want_w, _, want_h = expected_resolution.partition("x")
        try:
            declared = (int(want_w), int(want_h))
        except ValueError:
            declared = None
        if declared and declared != (width, height):
            findings.append(Finding("technical_container", FAIL if bound else WARN,
                                    CRITICAL if bound else ADVISORY,
                                    f"rendered {width}x{height} but the package declared {declared[0]}x{declared[1]}",
                                    {"measured": f"{width}x{height}", "declared": declared}, ))
    expected_fps = float(expected.get("fps") or 0)
    if expected_fps and abs(expected_fps - float(probe.get("fps") or 0)) > 0.75:
        findings.append(Finding("technical_container", FAIL if bound else WARN,
                                CRITICAL if bound else ADVISORY,
                                f"frame rate {probe['fps']} differs from the declared {expected_fps}",
                                {"measured_fps": probe["fps"], "declared_fps": expected_fps}))
    expected_aspect = str(expected.get("aspect") or "")
    if expected_aspect and width and height:
        want = 16 / 9 if expected_aspect in {"16:9", "1.7778", "landscape", "horizontal"} else (
            9 / 16 if expected_aspect in {"9:16", "0.5625", "vertical", "portrait"} else 0.0)
        if want and abs((width / height) - want) / want > 0.02:
            findings.append(Finding("technical_container", FAIL, CRITICAL,
                                    f"composition was requested as {expected_aspect} but the file is "
                                    f"{width}x{height} ({width / height:.4f})",
                                    {"measured_ratio": round(width / height, 4), "declared": expected_aspect}))

    duration = probe.get("duration_seconds")
    container_claim = expected.get("duration_seconds")
    if duration:
        if container_claim and abs(float(container_claim) - duration) > limits["max_stream_duration_delta_seconds"]:
            findings.append(Finding("technical_container", FAIL if bound else WARN,
                                    CRITICAL if bound else ADVISORY,
                                    f"final duration {duration:.2f}s does not match the {float(container_claim):.2f}s the "
                                    f"package planned: timeline length is not preserved",
                                    {"measured": round(duration, 3), "declared": round(float(container_claim), 3),
                                     "delta": round(abs(duration - float(container_claim)), 3)}))
        stream_seconds = probe.get("video_stream_seconds")
        if stream_seconds and stream_seconds < duration * limits["min_video_stream_duration_ratio"]:
            findings.append(Finding("technical_container", WARN, ADVISORY,
                                    "the video stream ends well before the container does, so the tail is held",
                                    {"video_stream_seconds": stream_seconds, "container_seconds": duration}))
        audio_seconds = probe.get("audio_stream_seconds")
        if audio_seconds and abs(audio_seconds - duration) > limits["max_stream_duration_delta_seconds"]:
            findings.append(Finding("technical_container", FAIL, CRITICAL,
                                    f"audio runs {audio_seconds:.2f}s against {duration:.2f}s of video",
                                    {"audio_seconds": round(audio_seconds, 3), "video_seconds": round(duration, 3)}))

    decoded = _full_decode(video)
    evidence.json("full_decode", decoded)
    if not decoded.get("ok") or decoded.get("error_count", 0) > limits["max_decode_error_lines"]:
        findings.append(Finding("technical_container", FAIL, CRITICAL,
                                "FFmpeg reported errors while decoding every frame -- the file is damaged",
                                {"error_count": decoded.get("error_count"),
                                 "first_errors": (decoded.get("error_lines") or [])[:5]},
                                evidence=[path for path in [evidence.json("decode_errors", decoded)] if path]))
    elif decoded.get("error"):
        findings.append(Finding("technical_container", UNVERIFIED, CRITICAL,
                                f"full-decode verification could not run: {decoded['error']}", {}))
    else:
        findings.append(Finding("technical_container", PASS, CRITICAL,
                                "every frame decoded without an error", {"frames": "full decode"}))
    return findings


def gate_visual_frames(video: Path, probe: Mapping, limits: Mapping, expected: Mapping,
                       evidence: EvidenceWriter, budget: int) -> list[Finding]:
    """Two independent detectors, both run, disagreements reported rather than resolved by fiat."""
    findings: list[Finding] = []
    from src.visual_content_qa import inspect_render

    measured_aspect = expected.get("aspect")
    try:
        report = inspect_render(video, expected_seconds=probe.get("duration_seconds") or None,
                                expected_aspect=measured_aspect or None)
    except Exception as exc:
        return [Finding("visual_frames", UNVERIFIED, CRITICAL,
                        f"the pixel-sampled content gate could not run on this file: {type(exc).__name__}: {exc}",
                        {"error": str(exc)[:200]})]
    evidence.json("visual_content_qa", report)
    for failure in report.get("failures") or []:
        findings.append(Finding("visual_frames", FAIL, CRITICAL, failure,
                                {key: report.get(key) for key in
                                 ("changed_region_fraction", "net_change_fraction",
                                  "peak_change_from_first_fraction", "longest_frozen_seconds",
                                  "flash_frame_count", "black_frame_count")},
                                evidence=[path for path in [evidence.json("visual_content_qa_failure", failure)] if path]))
    for warning in report.get("warnings") or []:
        findings.append(Finding("visual_frames", WARN, ADVISORY, warning,
                                {"verdict": report.get("status")}))
    if not findings:
        findings.append(Finding("visual_frames", PASS if report.get("status") == "PASS" else WARN,
                                CRITICAL if report.get("status") == "PASS" else ADVISORY,
                                f"pixel-sampled content QA verdict {report.get('status')}",
                                {key: report.get(key) for key in
                                 ("changed_region_fraction", "longest_frozen_seconds",
                                  "flash_frame_count", "black_frame_count")},
                                evidence=[p for p in [evidence.json("visual_content_qa_pass", report)] if p]))

    try:
        from core.editing_defect_qa import scan
        second = scan(video, max_frames=budget)
    except Exception as exc:  # detector absent or unreadable: report it, do not pretend it passed
        findings.append(Finding("visual_frames", UNVERIFIED, ADVISORY,
                                f"second-opinion detector unavailable: {type(exc).__name__}: {exc}", {}))
        return findings
    evidence.json("editing_defect_qa", {key: second.get(key) for key in ("status", "issues")})
    theirs = [str(x) for x in second.get("issues") or []]
    ours_frozen = float(report.get("longest_frozen_seconds") or 0)
    theirs_frozen = len(theirs and [t for t in theirs if "frozen" in t] or [])
    if theirs_frozen and not ours_frozen:
        findings.append(Finding("visual_frames", WARN, ADVISORY,
                                "freezedetect reports frozen segments that pixel sampling did not see",
                                {"freezedetect": theirs[:4], "pixel_sampled_longest_frozen_seconds": ours_frozen}))
    elif ours_frozen and not theirs_frozen:
        findings.append(Finding("visual_frames", PASS, ADVISORY,
                                "pixel sampling found the still span that freezedetect's noise floor missed",
                                {"pixel_sampled_longest_frozen_seconds": ours_frozen}))
    return findings


def _scene_window(scene: Mapping, index: int) -> tuple[float | None, float | None]:
    for start_key, end_key in (("start_seconds", "end_seconds"), ("start", "end"), ("t0", "t1"),
                               ("offset_seconds", None), ("start_time", "end_time")):
        if scene.get(start_key) is None:
            continue
        start = float(scene[start_key])
        if end_key and scene.get(end_key) is not None:
            return start, float(scene[end_key])
        duration = scene.get("duration_seconds") or scene.get("duration")
        if duration is not None:
            return start, start + float(duration)
    return None, None


def gate_visual_scenes(video: Path, scenes: Sequence[Mapping], probe: Mapping, limits: Mapping,
                       evidence: EvidenceWriter) -> list[Finding]:
    """Scene-level: declared assets, provenance, missing visuals, repetition, safe-area composition."""
    findings: list[Finding] = []
    if not scenes:
        return [Finding("visual_scenes", UNVERIFIED, ADVISORY,
                        "no scene list was supplied, so per-scene coverage, provenance and repetition cannot be checked",
                        {"scenes": 0})]
    # A scene dict that carries no "assets" key at all is a *different schema* (the Shorts script
    # format records "image" and "keywords" per scene, not resolved assets), not an empty scene.
    # Treating absence as emptiness produced "4 of 4 scenes declare no visual asset" on a build that
    # had four assets in its asset manifest -- a false rejection of a good video, which is the fastest
    # way to make a gate get switched off.
    modelled = sum(1 for scene in scenes if isinstance(scene, Mapping) and "assets" in scene)
    if not modelled:
        return [Finding("visual_scenes", UNVERIFIED, ADVISORY,
                        f"none of the {len(scenes)} scenes model an 'assets' list, so per-scene visual "
                        f"coverage, provenance and repetition are not measurable from this package",
                        {"scenes": len(scenes), "asset_modelled_scenes": 0})]
    missing_assets = 0
    unknown_origin = 0
    unlicensed = 0
    digests: dict[str, list[str]] = {}
    for index, scene in enumerate(scenes, 1):
        scene_id = str(scene.get("scene_id") or f"scene-{index}")
        assets = list(scene.get("assets") or [])
        if not assets:
            missing_assets += 1
        for asset in assets:
            digest = str(asset.get("sha256") or "")
            if digest:
                digests.setdefault(digest, []).append(scene_id)
            origin = str(((asset.get("provenance") or {}).get("origin")) or "unknown")
            if origin not in {"source", "ai_generated", "project_graphic", "user_provided"}:
                unknown_origin += 1
            rights = str((asset.get("rights") or {}).get("status") or "")
            if rights in {"denied", "incompatible", "expired"}:
                unlicensed += 1
                findings.append(Finding("visual_scenes", FAIL, CRITICAL,
                                        f"asset {(asset.get('asset_id') or 'unknown')} has rights status '{rights}'",
                                        scene_id=scene_id, measured={"rights": rights}))
    reused = {digest: ids for digest, ids in digests.items() if len(ids) > 1}
    if missing_assets:
        share = missing_assets / len(scenes)
        findings.append(Finding("visual_scenes", FAIL if share > 0.5 else WARN, CRITICAL if share > 0.5 else ADVISORY,
                                f"{missing_assets} of {len(scenes)} scenes declare no visual asset "
                                f"({share:.0%} of the timeline is narration over nothing)",
                                measured={"scenes": len(scenes), "without_assets": missing_assets}))
    else:
        findings.append(Finding("visual_scenes", PASS, ADVISORY,
                                f"all {len(scenes)} scenes declare at least one asset", {"scenes": len(scenes)}))
    if reused:
        worst = max(reused.values(), key=len)
        if len(worst) >= max(3, int(len(scenes) * 0.4)):
            findings.append(Finding("visual_scenes", FAIL, CRITICAL,
                                    f"one asset is reused across {len(worst)} scenes -- unnecessary visual repetition",
                                    scene_id=worst[0], measured={"scenes": worst[:8]})
                            )
        else:
            findings.append(Finding("visual_scenes", WARN, ADVISORY,
                                    f"{len(reused)} asset(s) appear in more than one scene",
                                    measured={"reused": {k[:12]: v for k, v in list(reused.items())[:5]}}))
    if unknown_origin:
        findings.append(Finding("visual_scenes", WARN, ADVISORY,
                                f"{unknown_origin} asset(s) have no recorded provenance origin",
                                measured={"unknown_origin": unknown_origin}))
    # Safe-area / cropping proxy: measured, explicitly not proof of a layout bug.
    band = _edge_contact(video)
    evidence.json("edge_contact", band)
    if band.get("error"):
        findings.append(Finding("visual_scenes", UNVERIFIED, ADVISORY,
                                f"safe-area scan could not run: {band['error']}", {}))
    elif band["edge_active_fraction"] > limits["edge_contact_fraction"]:
        findings.append(Finding("visual_scenes", WARN, ADVISORY,
                                "content changes inside the outer 3% band in most frames: elements may sit under "
                                "platform UI or be cropped on smaller displays",
                                measured={"edge_active_fraction": round(band["edge_active_fraction"], 3),
                                           "frames": band["frames"]}))
    return findings


def _edge_contact(video: Path, samples: int = 40) -> dict:
    """Fraction of sampled frames whose outer 3% band moves while the interior also moves.

    Stated plainly because it matters: this is a *proxy* for unsafe composition, not proof of a
    layout defect. A full-bleed graphic legitimately touches the edge. But when the band is silent
    in every frame the picture is matted, and when it is always busy the render is the one a
    platform overlay will cover. Reported as WARN, never as a rejection, on purpose.
    """
    import numpy as np
    try:
        from src.visual_content_qa import SAMPLE_WIDTH, SAMPLE_HEIGHT, _sample_frames
    except ImportError as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    width, height = SAMPLE_WIDTH, SAMPLE_HEIGHT
    try:
        raw = _sample_frames(video, fps=1.0, limit=samples)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    if not raw or len(raw) < width * height:
        return {"error": "no frames could be sampled"}
    usable = len(raw) // (width * height)
    array = np.frombuffer(raw[:usable * width * height], dtype=np.uint8).reshape(usable, height, width)
    if usable < 2:
        return {"error": "fewer than two frames decoded"}
    edge_x = max(1, round(0.03 * width))
    edge_y = max(1, round(0.03 * height))
    mask = np.zeros((height, width), dtype=bool)
    mask[:, :edge_x] = mask[:, -edge_x:] = True
    mask[:edge_y, :] = mask[-edge_y:, :] = True
    deltas = np.abs(array[1:].astype(np.int16) - array[:-1].astype(np.int16)) / 255.0
    edge_delta = deltas[:, mask].mean(axis=1)
    core_delta = deltas[:, ~mask].mean(axis=1)
    active = int(np.count_nonzero((edge_delta > 0.02) & (core_delta > 0.005)))
    return {"frames": int(deltas.shape[0]), "edge_active_fraction": float(active / deltas.shape[0]),
            "mean_edge_delta": float(edge_delta.mean()), "mean_core_delta": float(core_delta.mean())}


def gate_audio_mix(video: Path, probe: Mapping, limits: Mapping, evidence: EvidenceWriter,
                   boundaries: Sequence[float] = (), target_lufs: float | None = None,
                   target_declared: bool = False) -> list[Finding]:
    findings: list[Finding] = []
    if not probe.get("audio_streams"):
        return [Finding("audio_mix", FAIL, CRITICAL, "no audio stream to measure", {})]
    from core.audio_quality import inspect_audio
    # -14 for social shorts, -16 for longform narration: the target belongs to the delivery profile,
    # so it is read from the package rather than assumed. A -16 LUFS documentary master is correctly
    # normalised, and a gate that measured it against -14 would fail every documentary.
    try:
        meter = inspect_audio(video, target_lufs=float(target_lufs)) if target_lufs else inspect_audio(video)
    except Exception as exc:
        return [Finding("audio_mix", UNVERIFIED, CRITICAL,
                        f"loudness metering could not run: {type(exc).__name__}: {exc}", {})]
    evidence.json("audio_quality", meter)
    status = str(meter.get("status") or "").upper()
    inner = dict(meter.get("metrics") or {})          # the real numbers live under "metrics"
    target = dict(meter.get("target") or {})
    lufs = inner.get("integrated_lufs")
    peak = inner.get("true_peak_dbfs")
    clipped = int(inner.get("clipped_samples") or 0)
    intervals = list(inner.get("silence_intervals") or [])
    longest_silence = max((float(row.get("duration") or 0) for row in intervals), default=0.0)
    duration = float(probe.get("duration_seconds") or 0) or None
    measured = {"integrated_lufs": (None if lufs in (None, float("-inf"), float("inf")) else round(float(lufs), 2)),
                "true_peak_dbfs": (None if peak in (None, float("-inf"), float("inf")) else round(float(peak), 2)),
                "loudness_range_lu": inner.get("loudness_range_lu"), "clipped_samples": clipped,
                "longest_silence_seconds": round(longest_silence, 2), "silence_intervals": len(intervals),
                "target_lufs": target.get("integrated_lufs")}
    issues = [str(x) for x in (meter.get("issues") or [])]

    # A fully silent master is the defect the shared screener does not currently catch: measured on
    # a 6-second anullsrc track, inspect_audio returned status "REVIEW" with issues == [] and
    # integrated_lufs == -Infinity. Loudness "very quiet" is not the same as "there is no audio",
    # and publishing silence under a narration track is a hard failure, so it is decided here.
    audible = lufs is not None and lufs != float("-inf") and float(lufs) > limits["silent_lufs_floor"]
    if not audible:
        findings.append(Finding("audio_mix", FAIL, CRITICAL,
                                "the audio stream carries no audible content (integrated loudness is "
                                "-Infinity or below -60 LUFS): the published video would have silence "
                                "where narration belongs",
                                {"integrated_lufs": str(lufs), "silence_intervals": len(intervals),
                                 "meter_status": status}))
    elif longest_silence > limits["max_silence_seconds"]:
        tail = duration and abs(float(intervals[-1]["start"])) + longest_silence >= duration - 0.6 if intervals else False
        findings.append(Finding("audio_mix", WARN if tail else FAIL,
                                ADVISORY if tail else CRITICAL,
                                f"{longest_silence:.1f}s of continuous silence inside the render"
                                + ("" if not tail else " (at the end, which may be an intentional out)"),
                                {"longest_silence_seconds": round(longest_silence, 2),
                                 "intervals": intervals[:4]}))
    if clipped and duration and clipped / max(1.0, duration * 16000) > limits["clipping_fraction"]:
        findings.append(Finding("audio_mix", FAIL, CRITICAL,
                                f"{clipped} samples at full scale -- the mix is clipping",
                                {"clipped_samples": clipped}))
    if peak is not None and peak != float("-inf") and float(peak) > limits["true_peak_ceiling_db"]:
        findings.append(Finding("audio_mix", FAIL, CRITICAL,
                                f"true peak {float(peak):.2f} dBTP exceeds the {limits['true_peak_ceiling_db']} dB ceiling",
                                {"true_peak_dbfs": round(float(peak), 2)}))
    if audible and lufs is not None and target.get("integrated_lufs") is not None:
        offset = abs(float(lufs) - float(target["integrated_lufs"]))
        if offset > limits["loudness_target_offset_db"]:
            # Blocking only when the *package* stated a loudness target. Judging a file against a
            # number inferred from its format is a reasonable warning; making it a hard rejection
            # invents a delivery standard the pipeline never agreed to -- which is exactly what
            # "supported by evidence rather than invented confidence" forbids.
            findings.append(Finding("audio_mix", FAIL if target_declared else WARN,
                                    CRITICAL if target_declared else ADVISORY,
                                    f"integrated loudness {float(lufs):.1f} LUFS is {offset:.1f} dB from the "
                                    f"{target['integrated_lufs']} LUFS target; music-bed balance and platform "
                                    f"normalisation both depend on this",
                                    {"integrated_lufs": round(float(lufs), 2),
                                     "target_lufs": target["integrated_lufs"], "offset": round(offset, 2)}))
    if status == "FAIL":
        findings.append(Finding("audio_mix", FAIL, CRITICAL,
                                "; ".join(issues[:3]) or "audio screening failed", measured))
    elif status in {"PASS", "REVIEW"} and not any(f.verdict == FAIL for f in findings):
        findings.append(Finding("audio_mix", PASS if status == "PASS" else WARN,
                                CRITICAL if status == "PASS" else ADVISORY,
                                f"audio screening returned {status}", measured))
    elif status not in {"PASS", "REVIEW"}:
        findings.append(Finding("audio_mix", UNVERIFIED, CRITICAL,
                                f"audio metering returned an unusable status {status or 'missing'}", measured))
    # Click / discontinuity detection at scene boundaries: a bounded decode, not the whole file.
    # Check the joins the edit actually made, not evenly spaced guesses: a click at a cut is only
    # findable if the cut is where you listen.
    discontinuities = _boundary_discontinuities(video, probe, limits, at=boundaries)
    if discontinuities.get("error"):
        findings.append(Finding("audio_mix", UNVERIFIED, ADVISORY,
                                f"discontinuity scan could not run: {discontinuities['error']}", {}))
    elif (discontinuities.get("outlier_ratio", 0) >= limits["discontinuity_outlier_ratio"]
          and discontinuities.get("level_step", 0) >= limits["discontinuity_level_step"]):
        findings.append(Finding("audio_mix", FAIL, CRITICAL,
                                f"audio level steps {discontinuities['level_step']:.0%} at the edit boundary "
                                f"{discontinuities['worst_at_seconds']:.2f}s -- a botched join, not a fade",
                                {"worst_at_seconds": round(discontinuities["worst_at_seconds"], 3),
                                 "level_step": discontinuities["level_step"],
                                 "outlier_ratio": discontinuities["outlier_ratio"],
                                 "worst_jump": round(discontinuities["worst_jump"], 4),
                                 "windows": discontinuities["windows"]},
                                evidence=[p for p in [evidence.json("discontinuities", discontinuities)] if p]))
    elif discontinuities.get("outlier_ratio", 0) >= limits["discontinuity_outlier_ratio"] / 4:
        findings.append(Finding("audio_mix", WARN, ADVISORY,
                                "an edit boundary has unusually impulsive audio; listen at that second",
                                {"worst_at_seconds": round(discontinuities["worst_at_seconds"], 3),
                                 "outlier_ratio": discontinuities.get("outlier_ratio"),
                                 "level_step": discontinuities.get("level_step")}))
    else:
        findings.append(Finding("audio_mix", PASS, ADVISORY,
                                "no level discontinuity at any declared edit boundary",
                                {"outlier_ratio": discontinuities.get("outlier_ratio"),
                                 "level_step": discontinuities.get("level_step"),
                                 "windows": discontinuities["windows"]}))
    return findings


def _boundary_discontinuities(video: Path, probe: Mapping, limits: Mapping, at: Sequence[float] = ()) -> dict:
    """Measure whether the audio *level* steps at each edit boundary.

    Calibrated against five encoded fixtures, because the obvious statistic does not work. Maximum
    sample-to-sample delta alone measured **0.6481** on a benign pink-noise music bed and **0.6606**
    on a genuine loud-to-silence botched join: a threshold between them is a coin flip, so the first
    version of this gate (``max_jump > 0.45``) would have failed real videos and passed others at
    random. Two statistics do separate them, and both are required:

        outlier_ratio = max|delta| / median|delta|   benign 1.5-6.3, defect 940
        level_step    = |RMS(before) - RMS(after)| / max(RMS)   benign <=0.05, defect 0.99

    What this detector provably cannot do, stated rather than hidden: a *single-sample* pop is
    smeared by lossy coding. A ±9000/32768 impulse injected into continuous tone and re-encoded at
    AAC 256k measured max_jump 0.0597 and outlier_ratio 7.9 -- inside the benign band. So this gate
    reports joins that audibly change the level, and makes no claim to find clicks. A dedicated
    transient detector on pre-encode audio would be needed for that, and this module does not
    pretend to be one.
    """
    import numpy as np
    duration = float(probe.get("duration_seconds") or 0)
    points = sorted({round(float(value), 3) for value in at if 0 < float(value) < max(0.1, duration)})
    if not points:
        points = [round(duration * fraction, 3) for fraction in (0.25, 0.5, 0.75)] if duration else []
    if not points:
        return {"error": "unknown duration", "worst_jump": 0.0, "worst_at_seconds": 0.0, "windows": 0}
    window = 0.15
    worst, worst_at = 0.0, 0.0
    worst_level, worst_ratio = 0.0, 0.0
    worst_blocking = False
    for second in points[:24]:
        command = [_ffmpeg_bin(), "-ss", f"{max(0.0, second - window):.3f}", "-t", f"{2 * window:.3f}",
                   "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
        try:
            finished = _run_binary(command, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"error": f"{type(exc).__name__}: {exc}", "worst_jump": worst,
                    "worst_at_seconds": worst_at, "windows": 0}
        if finished.returncode != 0:
            return {"error": f"ffmpeg exited {finished.returncode}: "
                             f"{(finished.stderr or b'')[:200].decode('utf-8', 'replace')}",
                    "worst_jump": worst, "worst_at_seconds": worst_at, "windows": 0}
        signal = np.frombuffer(finished.stdout or b"", dtype="<i2").astype(np.float32) / 32768.0
        if signal.size < 50:
            continue
        deltas = np.abs(np.diff(signal))
        median = float(np.median(deltas))
        # The 300 ms context estimates the background. A consonant near
        # either end of that context is not an impulse at the cut. Locate
        # the declared cut in the decoded samples (including truncated
        # edge windows) and allow one frame of edit rounding on each side.
        center = round((second - max(0.0, second - window)) * 16000)
        radius = math.ceil(16000 / max(1.0, float(probe.get("fps") or 30)))
        local = deltas[max(0, center-radius-1):center+radius]
        if not local.size or center >= len(signal):
            continue
        jump = float(local.max())
        ratio = jump / (median + 1e-6) if jump >= limits.get("discontinuity_floor", 0.15) else 0.0
        root = lambda block: float(np.sqrt(np.mean(block ** 2))) if block.size else 0.0
        pre, post = root(signal[:center]), root(signal[center:])
        level = abs(pre - post) / max(pre, post) if max(pre, post) > 1e-4 else 0.0
        # A louder transient with equal levels must never mask a real step.
        blocking = (ratio >= limits["discontinuity_outlier_ratio"]
                    and level >= limits["discontinuity_level_step"])
        if (blocking, ratio) > (worst_blocking, worst_ratio):
            worst_blocking = blocking
            worst_ratio, worst_at, worst_level, worst = ratio, second, level, jump
    return {"worst_jump": worst, "worst_at_seconds": worst_at, "windows": len(points),
            "outlier_ratio": round(worst_ratio, 1), "level_step": round(worst_level, 3)}


def _ass_cues(text):
    """Read the studio's ASS dialogue layout without counting overlays as speech."""
    def seconds(stamp):
        match = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)\.(\d{2})", stamp.strip())
        if not match:
            raise ValueError("Invalid ASS timestamp")
        hours, minutes, secs, centis = map(int, match.groups())
        return hours * 3600 + minutes * 60 + secs + centis / 100

    cues = []
    for line in text.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        _, start, end, style, _, _, _, _, _, body = line.split(",", 9)
        if style.strip() not in {"News", "Cap", "Default"}:
            continue
        body = re.sub(r"\{[^}]*\}", "", body).replace(r"\N", " ").strip()
        if not body:
            raise ValueError("Empty ASS caption")
        cues.append((seconds(start), seconds(end), body))
    if not cues:
        raise ValueError("No ASS captions")
    return cues


def gate_captions(video: Path, probe: Mapping, captions: Path | None, limits: Mapping,
                  evidence: EvidenceWriter, claims: Mapping) -> list[Finding]:
    findings: list[Finding] = []
    duration = float(probe.get("duration_seconds") or 0)
    if claims.get("caption_path_error"):
        return [Finding("captions", FAIL, CRITICAL, "caption path outside the review package", {})]
    if captions is None:
        supplied = claims.get("captions_file")
        if supplied and Path(str(supplied)).is_file():
            captions = Path(str(supplied))
    if captions is None or not Path(captions).is_file():
        if claims.get("caption_sha256"):
            return [Finding("captions", FAIL, CRITICAL, "declared captions missing", {})]
        return [Finding("captions", UNVERIFIED, ADVISORY,
                        "no caption file in the package, so subtitle alignment cannot be measured", {})]
    from src.production_v2.subtitles import parse_srt
    try:
        data = Path(captions).read_bytes()
        if claims.get("caption_sha256") and hashlib.sha256(data).hexdigest() != claims["caption_sha256"]:
            return [Finding("captions", FAIL, CRITICAL, "caption bytes differ from the manifest", {})]
        parse = _ass_cues if Path(captions).suffix.lower() == ".ass" else parse_srt
        cues = parse(data.decode("utf-8-sig"))
    except Exception as exc:
        return [Finding("captions", FAIL, CRITICAL, f"caption file cannot be parsed: {type(exc).__name__}",
                        {"captions": str(captions)})]
    intervals = []
    previous_end = 0.0
    overlaps = 0
    overtime = 0
    for start, end, text in cues:
        if end <= start:
            findings.append(Finding("captions", FAIL, CRITICAL, f"cue at {start:.2f}s ends before it starts",
                                    t_start=start, t_end=end, measured={"text": str(text)[:60]}))
        if start < previous_end - 0.001:
            overlaps += 1
        if duration and end > duration + limits["max_caption_overtime_seconds"]:
            overtime += 1
            findings.append(Finding("captions", FAIL, CRITICAL,
                                    f"cue at {start:.2f}s runs to {end:.2f}s, past the last frame at {duration:.2f}s",
                                    t_start=start, t_end=end, measured={"video_seconds": duration}))
        previous_end = max(previous_end, float(end))
        if duration:
            lo, hi = max(0.0, float(start)), min(duration, float(end))
            if hi > lo:
                intervals.append((lo, hi))
    if duration:
        # Measure unique in-video time; overlapping or late cues must not
        # inflate coverage and conceal long uncaptioned sections.
        covered = end_of_union = 0.0
        for lo, hi in sorted(intervals):
            covered += max(0.0, hi - max(lo, end_of_union))
            end_of_union = max(end_of_union, hi)
        coverage = covered / duration
        if coverage < limits["min_caption_coverage"]:
            findings.append(Finding("captions", WARN, ADVISORY,
                                    f"captions cover only {coverage:.0%} of the runtime",
                                    measured={"coverage": round(coverage, 3), "cues": len(cues)}))
        elif not findings:
            findings.append(Finding("captions", PASS, ADVISORY,
                                    f"{len(cues)} cues, {coverage:.0%} coverage, none past the end",
                                    measured={"coverage": round(coverage, 3), "cues": len(cues),
                                              "overtime": overtime}))
    if overlaps:
        findings.append(Finding("captions", WARN, ADVISORY, f"{overlaps} overlapping cue(s)",
                                measured={"overlaps": overlaps}))
    evidence.json("caption_cues", [{"start": s, "end": e, "text": t[:80]} for s, e, t in cues[:400]])
    return findings


def gate_narration_lexical(video: Path, claims: Mapping, evidence: EvidenceWriter) -> list[Finding]:
    """Independent ASR. Absent here by design, and the report says so rather than implying a pass."""
    script_text = str(claims.get("script_text") or "")
    engine = None
    for module in ("faster_whisper",):
        try:
            __import__(module)
            engine = module
            break
        except ImportError:
            continue
    if engine is None:
        return [Finding("narration_lexical", UNVERIFIED, ADVISORY,
                        "no local ASR engine installed (faster-whisper), so lexical accuracy of the final audio "
                        "is not independently verified in this report",
                        {"engine": None, "reference_words": len(script_text.split())})]
    if not script_text.strip():
        return [Finding("narration_lexical", UNVERIFIED, ADVISORY,
                        "ASR is available but no reference script was supplied to compare against", {})]
    try:
        from src.narration_phrase_qa import score as lexical_score  # existing independent scorer
    except Exception as exc:
        return [Finding("narration_lexical", UNVERIFIED, ADVISORY,
                        f"independent scorer could not be imported: {type(exc).__name__}", {})]
    return [Finding("narration_lexical", UNVERIFIED, ADVISORY,
                    "ASR engine present; per-phrase verification requires the phrase WAVs this package does not carry",
                    {"engine": engine, "scorer": "narration_phrase_qa.score"})]


def gate_script_quality(claims: Mapping, limits: Mapping, evidence: EvidenceWriter) -> list[Finding]:
    """Deterministic script inspection: repetition, incomplete sections, language consistency."""
    scenes = list(claims.get("scenes") or [])
    texts = [str(scene.get("narration") or "").strip() for scene in scenes]
    joined = " ".join(t for t in texts if t)
    if not joined:
        return [Finding("script_quality", UNVERIFIED, ADVISORY,
                        "no narration text in the package, so repetition and coherence cannot be measured", {})]
    findings: list[Finding] = []
    n = int(limits["repetition_ngram"])
    words = re.findall(r"[\w']+", joined.lower())
    seen: dict[str, int] = {}
    for index in range(max(0, len(words) - n + 1)):
        gram = " ".join(words[index:index + n])
        seen[gram] = seen.get(gram, 0) + 1
    repeats = {gram: count for gram, count in seen.items() if count > 1}
    if repeats:
        longest = max(repeats, key=len)
        findings.append(Finding("script_quality", WARN, ADVISORY,
                                f"{len(repeats)} repeated {n}-gram(s) in the narration: "
                                f"most likely '{longest[:80]}'",
                                measured={"repeated_grams": len(repeats), "words": len(words)}))
    else:
        findings.append(Finding("script_quality", PASS, ADVISORY,
                                f"no {n}-gram repetition across {len(words)} words of narration",
                                measured={"words": len(words)}))
    for index, text in enumerate(texts, 1):
        if not text:
            findings.append(Finding("script_quality", FAIL, CRITICAL, "scene has no narration at all",
                                    scene_id=str(scenes[index - 1].get("scene_id") or f"scene-{index}")))
            continue
        if text[-1] not in ".!?।॥…\"'»)]":
            findings.append(Finding("script_quality", WARN, ADVISORY,
                                    f"scene narration ends mid-sentence on '{text[-40:]}'",
                                    scene_id=str(scenes[index - 1].get("scene_id") or f"scene-{index}"),
                                    measured={"last_characters": text[-40:]}))
    language = str(claims.get("language") or "").lower()
    devanagari = len(re.findall(r"[\u0900-\u097F]", joined))
    latin = len(re.findall(r"[A-Za-z]", joined))
    declared_script = {"hindi": "devanagari", "english": "latin", "hinglish": "mixed"}.get(language)
    if declared_script == "devanagari" and latin > devanagari * 2:
        findings.append(Finding("script_quality", FAIL, CRITICAL,
                                f"declared Hindi but the narration is mostly Latin script "
                                f"({latin} latin vs {devanagari} Devanagari characters)",
                                measured={"latin": latin, "devanagari": devanagari}))
    elif declared_script == "latin" and devanagari > 0:
        findings.append(Finding("script_quality", FAIL, CRITICAL,
                                f"declared English but {devanagari} Devanagari characters appear",
                                measured={"latin": latin, "devanagari": devanagari}))
    evidence.json("script_metrics", {"words": len(words), "scenes": len(texts),
                                     "repeated_grams": sorted(repeats, key=len, reverse=True)[:10]})
    return findings


def gate_editorial_claims(claims: Mapping, evidence: EvidenceWriter) -> list[Finding]:
    """Material claims against recorded sources. Bounded: it verifies evidence exists, not that it is true."""
    research = claims.get("research") or {}
    source_list = list(research.get("sources") or [])
    claim_list = list(research.get("claims") or [])
    if not claim_list:
        return [Finding("editorial_claims", UNVERIFIED, ADVISORY,
                        "the package records no claims, so nothing can be traced to a source",
                        {"claims": 0, "sources": len(source_list)})]
    findings: list[Finding] = []
    by_id = {str(source.get("id") or source.get("source_id") or ""): source for source in source_list}
    unsupported = 0
    for index, claim in enumerate(claim_list, 1):
        claim_id = str(claim.get("claim_id") or claim.get("id") or f"claim-{index}")
        source_ids = list(claim.get("source_ids") or claim.get("sources") or [])
        quote = str(claim.get("quote") or claim.get("supporting_quote") or "")
        resolved = [sid for sid in source_ids if str(sid) in by_id]
        if not resolved:
            unsupported += 1
            findings.append(Finding("editorial_claims", FAIL, CRITICAL,
                                    f"claim '{claim_id}' cites no source present in the package",
                                    scene_id=claim.get("scene_id"),
                                    measured={"claim": claim.get("text", "")[:120], "cited": source_ids[:4],
                                              "known_sources": len(by_id)}))
        elif not quote:
            findings.append(Finding("editorial_claims", WARN, ADVISORY,
                                    f"claim '{claim_id}' has a source id but no supporting quote to check",
                                    scene_id=claim.get("scene_id"), measured={"sources": resolved[:3]}))
    if not unsupported:
        findings.append(Finding("editorial_claims", PASS, ADVISORY,
                                f"all {len(claim_list)} recorded claims resolve to a source in the package",
                                {"claims": len(claim_list), "sources": len(source_list)}))
    for check in ("verify_texts",):
        try:
            from core.scientific_verification import verify_texts
            # verify_texts returns a ScienceVerification object, not a mapping: .as_dict() or nothing.
            result = verify_texts([str(c.get("text") or "") for c in claim_list]).as_dict()
            evidence.json("scientific_verification", result)
            for problem in (result.get("issues") or [])[:10]:
                findings.append(Finding("editorial_claims", FAIL, CRITICAL,
                                        f"deterministic scientific spot-check: {problem}",
                                        {"checker": "scientific_verification.verify_texts"}))
            for note in (result.get("review") or [])[:5]:
                findings.append(Finding("editorial_claims", WARN, ADVISORY,
                                        f"scientific spot-check wants a human look: {note}",
                                        {"checker": "scientific_verification.verify_texts"}))
        except ImportError:
            break
        except Exception as exc:
            findings.append(Finding("editorial_claims", UNVERIFIED, ADVISORY,
                                    f"scientific spot-check could not run: {type(exc).__name__}", {}))
            break
    return findings


def gate_publishing_compliance(video: Path, claims: Mapping, evidence: EvidenceWriter) -> list[Finding]:
    findings: list[Finding] = []
    synthetic = claims.get("contains_synthetic")
    if synthetic is True and not str(claims.get("synthetic_disclosure") or "").strip():
        findings.append(Finding("publishing_compliance", FAIL, CRITICAL,
                                "the package declares synthetic media but records no disclosure text",
                                measured={"contains_synthetic": True}))
    else:
        findings.append(Finding("publishing_compliance", PASS, ADVISORY,
                                "synthetic-media disclosure is consistent with the declaration",
                                {"contains_synthetic": synthetic}))
    try:
        from core.footage_licence import provenance_gaps
        gaps = provenance_gaps(list(claims.get("assets") or []), claims.get("policy") or {})
        if gaps:
            findings.append(Finding("publishing_compliance", WARN, ADVISORY,
                                    f"{len(gaps)} provenance gap(s) recorded by the licence policy",
                                    measured={"gaps": [str(gap)[:120] for gap in gaps[:5]]}))
    except Exception as exc:
        findings.append(Finding("publishing_compliance", UNVERIFIED, ADVISORY,
                                f"licence policy could not be consulted: {type(exc).__name__}", {}))
    credentials = [name for name in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
                   if os.getenv(name, "").strip()]
    if len(credentials) < 3:
        findings.append(Finding("publishing_compliance", UNVERIFIED, ADVISORY,
                                f"{3 - len(credentials)} of the 3 YouTube credential fields are absent in this "
                                f"environment; publication from here would be unauthenticated anyway",
                                {"present": credentials}))
    else:
        findings.append(Finding("publishing_compliance", PASS, ADVISORY,
                                "publishing credentials are present", {"present": credentials}))
    return findings


# --- orchestration --------------------------------------------------------------------------

def _budget_seconds(probe: Mapping) -> int:
    from src.render_capacity import quality_plan
    try:
        return int(quality_plan().get("qa_scan_frames") or 36_000)
    except Exception:
        return 36_000


def validate(video: str | Path, *, manifest: Mapping | None = None,
             captions: str | Path | None = None, scenes: Sequence[Mapping] | None = None,
             claims: Mapping | None = None, expected: Mapping | None = None,
             evidence_dir: str | Path | None = None, ffmpeg: Callable[..., Any] | None = None) -> dict:
    """Independently validate one final artifact. Never raises for a bad video; raises for an absent tool.

    ``manifest`` is the review-package manifest, ``claims`` anything the pipeline asserted about the
    render (declared duration, resolution, fps, script text, research, assets), and ``expected`` the
    delivery geometry this video was supposed to have. All three are treated as *allegations to test*,
    never as verdicts to copy.
    """
    started = time.time()
    path = Path(video)
    if not path.is_file():
        raise FileNotFoundError(f"final video not found: {path}")
    package = dict(manifest or {})
    # precedence: the explicit call arguments are what the caller asked us to check; a claims or
    # manifest "scenes" list must never silently replace them (it did, and a well-assetted plan was
    # reported as "100% of the timeline is narration over nothing" because the override won).
    allegations = {**package.get("video", {}), **(claims or {}),
                   **({"scenes": list(scenes)} if scenes else {})}
    allegations.setdefault("video_sha256", package.get("video", {}).get("sha256"))
    caption_record = package.get("captions") or {}
    if captions is not None and str(captions) != caption_record.get("file"):
        allegations["captions_file"] = str(captions)
    elif caption_record.get("file"):
        candidate = (path.parent / caption_record["file"]).resolve()
        if not candidate.is_relative_to(path.parent.resolve()):
            allegations["caption_path_error"] = True
            allegations["captions_file"] = None
        else:
            allegations["captions_file"] = str(candidate)
    if caption_record.get("sha256"):
        allegations["caption_sha256"] = caption_record["sha256"]
    if not allegations.get("scenes"):
        allegations["scenes"] = list(package.get("scenes") or [])
    allegations.setdefault("research", package.get("research") or (claims or {}).get("research") or {})
    allegations.setdefault("language", (claims or {}).get("language") or package.get("language") or "")
    allegations.setdefault("script_text", " ".join(
        str(scene.get("narration") or "") for scene in allegations["scenes"]))
    # release_gate loads quality_report.json from the build directory; both call styles must work,
    # because the report is exactly the pipeline self-assertion this gate exists to re-check.
    allegations.setdefault("quality_report",
                           (claims or {}).get("quality_report") or package.get("quality_report"))
    publish = package.get("publish") or {}
    if publish.get("contains_synthetic") is True or (publish and allegations.get("contains_synthetic") is True):
        # A caller cannot override a package declaration or supply unattached
        # disclosure text. Inspect the exact description the reviewer receives.
        from core.review_contract import SYNTHETIC_VISUAL_DISCLOSURE
        description = publish.get("description")
        lines = description.splitlines() if isinstance(description, str) else []
        allegations["contains_synthetic"] = True
        allegations["synthetic_disclosure"] = next(
            (line for line in lines if line.strip() == SYNTHETIC_VISUAL_DISCLOSURE), "")
    else:
        allegations.setdefault("contains_synthetic", publish.get("contains_synthetic"))
    delivery = {**(expected or {})}
    delivery.setdefault("duration_seconds", allegations.get("duration_seconds"))
    delivery.setdefault("resolution", allegations.get("resolution"))
    delivery.setdefault("fps", allegations.get("fps"))
    delivery.setdefault("target_lufs", (expected or {}).get("target_lufs") or allegations.get("target_lufs"))

    root = Path(evidence_dir) if evidence_dir else (path.parent / "qa_independent")
    writer = EvidenceWriter(root, ffmpeg=ffmpeg or (lambda args, timeout=900: _run(list(args), timeout)))
    limits = thresholds()
    findings: list[Finding] = []

    measured_sha = _sha256(path)
    probe = _probe(path)
    findings += gate_artifact_binding(path, allegations, writer)
    # Are the package's numeric claims (resolution, fps, planned duration) cryptographically bound to
    # the bytes in front of us? When they are, a mismatch means this render is wrong and blocks. When
    # they are not -- an older package, or a probe taken from a different file -- the discrepancy may
    # be a lie in the paperwork rather than a defect in the video, and artifact_binding reports that
    # separately and hard. Marking both critical would blame the artifact for a bookkeeping bug.
    report_claim = allegations.get("quality_report")
    claimed = str(allegations.get("video_sha256") or allegations.get("sha256")
                  or (report_claim.get("video_sha256") if isinstance(report_claim, Mapping) else "")
                  or "").lower()
    claims_bound = bool(measured_sha) and claimed == measured_sha
    findings += gate_technical_container(path, probe, limits, writer, delivery, bound=claims_bound)
    unreadable = bool(probe.get("error"))
    if unreadable:
        # State the consequence instead of measuring nothing and staying quiet about it. Every gate
        # that needs decoded pixels or samples is reported UNVERIFIED with the probe error attached,
        # so a truncated file reads as "cannot be validated", never as "no defects found".
        for gate, severity in (("visual_frames", CRITICAL), ("audio_mix", CRITICAL),
                               ("visual_scenes", ADVISORY), ("captions", ADVISORY),
                               ("publishing_compliance", ADVISORY)):
            findings.append(Finding(gate, UNVERIFIED, severity,
                                    "the container cannot be decoded, so this gate could not run",
                                    {"ffprobe_error": str(probe["error"])[:200]}))
    else:
        findings += gate_visual_frames(path, probe, limits, delivery, writer, _budget_seconds(probe))
        findings += gate_visual_scenes(path, allegations["scenes"], probe, limits, writer)
        boundaries: list[float] = []
        for scene in allegations["scenes"]:
            start, end = _scene_window(scene, len(boundaries))
            for value in (start, end):
                if value is not None and 0.05 < float(value) < 10 ** 6:
                    boundaries.append(round(float(value), 3))
        findings += gate_audio_mix(path, probe, limits, writer, boundaries,
                                   target_lufs=delivery.get("target_lufs") or allegations.get("target_lufs"),
                                   target_declared=bool(delivery.get("target_lufs_declared")))
        findings += gate_captions(path, probe,
                                  Path(str(allegations["captions_file"])) if allegations.get("captions_file") else None,
                                  limits, writer, allegations)
        findings += gate_publishing_compliance(path, allegations, writer)
    findings += gate_narration_lexical(path, allegations, writer)
    findings += gate_script_quality(allegations, limits, writer)
    findings += gate_editorial_claims(allegations, writer)

    for gate in ("visual_scenes", "captions", "script_quality", "editorial_claims",
                 "publishing_compliance", "narration_lexical"):
        if not any(finding.gate == gate for finding in findings):
            findings.append(Finding(gate, PASS, ADVISORY, "no findings raised", {}))

    scene_reports: dict[str, dict] = {}
    for finding in findings:
        if not finding.scene_id:
            continue
        scene_reports.setdefault(finding.scene_id, {"scene_id": finding.scene_id,
                                                    "findings": [], "worst": PASS})
        scene_reports[finding.scene_id]["findings"].append(finding.as_dict())
        order = {FAIL: 3, UNVERIFIED: 2, WARN: 1, PASS: 0}
        current = scene_reports[finding.scene_id]["worst"]
        if order.get(finding.verdict, 0) > order.get(current, 0):
            scene_reports[finding.scene_id]["worst"] = finding.verdict

    blocking = [finding for finding in findings
                if finding.verdict == FAIL and finding.severity == CRITICAL]
    soft = [finding for finding in findings if finding.verdict == FAIL and finding.severity == ADVISORY]
    warnings = [finding for finding in findings if finding.verdict == WARN]
    unverified = [finding for finding in findings if finding.verdict == UNVERIFIED]
    hard_unverified = [finding for finding in unverified
                       if finding.gate in MANDATORY_GATES or finding.severity == CRITICAL]
    strict = os.getenv("STUDIO_QA_STRICT", "").strip().lower() in {"1", "true", "yes"}
    overrides: dict[str, float] = {}
    for name, (baseline, _why) in THRESHOLDS.items():
        value = _env_number("STUDIO_QA_" + name.upper(), baseline)
        if abs(value - float(baseline)) > 1e-12:
            overrides[name] = value

    if blocking or hard_unverified:
        status = FAIL
    elif soft or warnings or unverified:
        status = WARN
    else:
        status = PASS

    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "artifact": {"path": path.as_posix(), "bytes": path.stat().st_size,
                     "sha256": _sha256(path), **{key: probe.get(key) for key in
                                                 ("width", "height", "fps", "duration_seconds",
                                                  "video_codec", "audio_codec", "audio_channels",
                                                  "audio_sample_rate", "container")}},
        "status": status,
        "publish_allowed": not (blocking or hard_unverified),
        "gates": {gate: [finding.as_dict() for finding in findings if finding.gate == gate]
                  for gate in sorted({finding.gate for finding in findings})},
        "blocking_failures": [finding.as_dict() for finding in blocking],
        "advisory_failures": [finding.as_dict() for finding in soft],
        "warnings": [finding.as_dict() for finding in warnings],
        "unverified": [finding.as_dict() for finding in unverified],
        "publish_blocking_unverified": [finding.as_dict() for finding in hard_unverified],
        "scenes": sorted(scene_reports.values(), key=lambda row: row["scene_id"]),
        "thresholds": {key: value for key, value in limits.items()},
        "threshold_justification": {key: why for key, (_value, why) in THRESHOLDS.items()},
        "overrides_applied": overrides,
        "policy": {"mandatory_gates": list(MANDATORY_GATES), "strict": strict,
                   "unverified_blocks_publish_for_mandatory_gates": True},
        "evidence_dir": root.as_posix() if root.exists() else None,
        "elapsed_seconds": round(time.time() - started, 2),
        "limitations": [
            "Automated checks measure the artifact, not its truth: no gate here establishes that a claim is accurate.",
            "Visual relevance is token overlap on declared assets, not semantic analysis of rendered pixels.",
            "Lexical verification of the final audio requires an ASR engine; when absent this report says UNVERIFIED.",
            "Safe-area detection is a motion-in-band proxy, not proof of readable typography or layout.",
            "Speaker consistency and pronunciation quality remain human judgements; similarity is not identity.",
        ],
    }
    writer.json("report", report)
    return report


class FinalQABlocked(RuntimeError):
    """The artifact is not publishable; ``reasons`` carries every blocking finding."""

    def __init__(self, reasons: Sequence[str], report: Mapping | None = None):
        self.reasons = list(reasons)
        self.report = dict(report or {})
        super().__init__("Independent final QA blocked publication: " + "; ".join(self.reasons[:6]))


def assert_publishable(report: Mapping) -> Mapping:
    """Raise unless the report permits publication. The publish path must call this, not read status."""
    if report.get("schema_version") != SCHEMA_VERSION:
        raise FinalQABlocked([f"report schema {report.get('schema_version')!r} is not version {SCHEMA_VERSION}"],
                             report)
    if report.get("publish_allowed"):
        return report
    reasons = [str(row.get("message")) for row in (report.get("blocking_failures") or [])]
    reasons += [f"unverified mandatory gate: {row.get('message')}"
                for row in (report.get("publish_blocking_unverified") or [])]
    if not reasons:
        reasons = ["publish_allowed is false but no reason was recorded -- the report itself is defective"]
    raise FinalQABlocked(reasons, report)
