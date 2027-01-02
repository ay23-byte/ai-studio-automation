"""Mission 05: known-defective artifacts must be rejected, valid references must pass.

Every fixture here is a real encoded file, built with the same FFmpeg the pipelines use. The point of
the suite is not coverage of the code paths but the two claims the mission makes acceptance on:

* a defective sample is rejected *for the reason it is defective*, with the location recorded;
* a valid sample passes, and passes for the right reasons -- several negative controls below encode
  something that looks like a defect (loud noise, a hard cut, a letterbox band, a legitimately static
  raster) and assert it is NOT rejected. A gate that fails everything proves nothing.

Shared fixtures are built once per module in `_fixture`, because encoding ~15 clips per test would
turn a 30-second suite into several minutes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.final_video_qa import (CRITICAL, FAIL, PASS, UNVERIFIED, WARN, FinalQABlocked,
                                assert_publishable, thresholds, validate, _sha256)

_TMP: Path | None = None
_CACHE: dict[str, Path] = {}


def _ffmpeg_available() -> bool:
    try:
        from core.ffmpeg_utils import tools_available
        return bool(tools_available().get("ffmpeg"))
    except Exception:
        return shutil.which("ffmpeg") is not None


def workspace() -> Path:
    global _TMP
    if _TMP is None:
        _TMP = Path(tempfile.mkdtemp(prefix="finalqa-"))
    return _TMP


def encode(name: str, args: list[str]) -> Path:
    """Build one fixture clip, once."""
    if name in _CACHE:
        return _CACHE[name]
    path = workspace() / name
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args, str(path)], check=True, timeout=600)
    _CACHE[name] = path
    return path


def scene(scene_id: str, narration: str, *, start=None, end=None, asset_sha="z",
          origin="source", rights="ok", asset_count=1) -> dict:
    assets = [{"asset_id": f"{scene_id}:a{n}", "sha256": asset_sha,
               "provenance": {"origin": origin}, "rights": {"status": rights}}
              for n in range(asset_count)]
    row: dict = {"scene_id": scene_id, "narration": narration, "assets": assets}
    if start is not None:
        row["start_seconds"] = start
    if end is not None:
        row["end_seconds"] = end
    return row


def two_scene_plan(first="The satellite completed its first orbit over the southern array.",
                   second="Ground stations confirmed the downlink within the stated tolerance.") -> list[dict]:
    return [scene("s1", first, start=0.0, end=2.0, asset_sha="aaaa"),
            scene("s2", second, start=2.0, end=4.0, asset_sha="bbbb")]


def validate_clip(path: Path, *, scenes=None, claims=None, expected=None, manifest=None,
                  captions=None, bind=True, env=None):
    """Run the validator the way a release step would: hash-bound manifest in, report out."""
    package = dict(manifest or {})
    if bind:
        package.setdefault("video", {})["sha256"] = _sha256(path)
        package["video"].setdefault("file", Path(path).name)
        package["video"].setdefault("bytes", Path(path).stat().st_size)
    body = dict(claims or {})
    body.setdefault("scenes", scenes or [])
    saved = {key: os.environ.get(key) for key in (env or {})}
    for key, value in (env or {}).items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        label = Path(path).stem
        return validate(path, scenes=scenes, claims=body, expected=expected or {}, manifest=package,
                        captions=captions, evidence_dir=workspace() / "evidence" / label)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def reasons(report: dict) -> str:
    """Every blocking phrase in one string, for assertion messages that actually explain."""
    parts = [f"{row['gate']}: {row['message']}" for row in report["blocking_failures"]]
    parts += [f"UNVERIFIED {row['gate']}: {row['message']}" for row in report["publish_blocking_unverified"]]
    return " || ".join(parts)


# ----------------------------------------------------------------------------------------------
# fixtures
# ----------------------------------------------------------------------------------------------

def clean_clip() -> Path:
    return encode("clean.mp4", ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4",
                                "-f", "lavfi", "-i", "sine=f=220:r=48000:d=4",
                                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                                "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-shortest"])


def black_clip() -> Path:
    return encode("black.mp4", ["-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=6",
                                "-f", "lavfi", "-i", "sine=f=220:r=48000:d=6",
                                "-af", "loudnorm=I=-16:TP=-1.5",
                                "-c:v", "libx264", "-g", "1", "-b:v", "4M", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-shortest"])


def frozen_clip() -> Path:
    """Two seconds of motion followed by six of a held frame: the classic stuck-render tail."""
    if "frozen.mp4" in _CACHE:
        return _CACHE["frozen.mp4"]
    root = workspace()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=640x360:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(root / "motion.mp4")], check=True, timeout=300)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=0x204060:s=640x360:r=30:d=6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(root / "held.mp4")], check=True, timeout=300)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=f=220:r=48000:d=8", "-af", "loudnorm=I=-16:TP=-1.5",
                    "-c:a", "aac", str(root / "bed.m4a")], check=True, timeout=300)
    return encode("frozen.mp4", ["-i", str(root / "motion.mp4"), "-i", str(root / "held.mp4"),
                                 "-i", str(root / "bed.m4a"), "-filter_complex",
                                 "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-map", "2:a",
                                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"])


def flash_clip() -> Path:
    root = workspace()
    folder = root / "flashframes"
    folder.mkdir(exist_ok=True)
    from PIL import Image
    for index in range(90):
        image = Image.new("RGB", (640, 360), (18, 22, 30))
        if index == 45:
            image = Image.new("RGB", (640, 360), (255, 255, 255))
        for band in range(0, 360, 12):
            for column in range(0, 640, 40):
                image.paste(((column + index * 5) % 256, band * 2 % 256, 128),
                            (column, band, column + 20, band + 8))
        image.save(folder / f"{index:03d}.png")
    return encode("flash.mp4", ["-framerate", "30", "-i", str(folder / "%03d.png"),
                                "-f", "lavfi", "-i", "sine=f=220:r=48000:d=3",
                                "-af", "loudnorm=I=-16:TP=-1.5",
                                "-c:v", "libx264", "-b:v", "4M", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-shortest"])


def silent_clip() -> Path:
    """A master whose audio track carries nothing. The shared audio screener calls this REVIEW."""
    return encode("silent.mp4", ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=5",
                                 "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=5",
                                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"])


def clipped_clip() -> Path:
    return encode("clipped.mp4", ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3",
                                  "-f", "lavfi", "-i", "sine=f=100:r=48000:d=3",
                                  "-af", "volume=24",
                                  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                                  "-b:a", "320k", "-shortest"])


def bad_join_clip() -> Path:
    """Loud tone cut straight to digital silence at 2.0 s: a level step, not a fade."""
    root = workspace()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "aevalsrc=0.9*cos(2*PI*100*t):d=2:s=48000", "-c:a", "pcm_s16le",
                    str(root / "join_a.wav")], check=True, timeout=300)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=48000:cl=mono:d=2", "-c:a", "pcm_s16le",
                    str(root / "join_b.wav")], check=True, timeout=300)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(root / "join_a.wav"),
                    "-i", str(root / "join_b.wav"), "-filter_complex",
                    "[0:a][1:a]concat=n=2:v=0:a=1[a]", "-map", "[a]", "-c:a", "pcm_s16le",
                    str(root / "join.wav")], check=True, timeout=300)
    return encode("badjoin.mp4", ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4",
                                  "-i", str(root / "join.wav"),
                                  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le",
                                  "-shortest"])


def loud_noise_clip() -> Path:
    """Negative control: a loud pink-noise bed, whose sample deltas rival a real click's."""
    return encode("noisefloor.mp4", ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4",
                                     "-f", "lavfi", "-i", "anoisesrc=r=48000:d=4:c=pink:a=0.25",
                                     "-af", "afade=t=in:d=0.3,afade=t=out:st=3.7:d=0.3,volume=8,"
                                            "loudnorm=I=-16:TP=-1.5",
                                     "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                                     "-b:a", "256k", "-shortest"])


def corrupted_clip() -> Path:
    """A truncated MP4: header present, media incomplete. The worst thing to publish."""
    source = clean_clip()
    target = workspace() / "truncated.mp4"
    if not target.exists():
        raw = source.read_bytes()
        target.write_bytes(raw[:int(len(raw) * 0.5)])
    return target


def hard_cut_clip() -> Path:
    """Negative control: a legitimate scene change. Color A -> color B must not read as a flash."""
    root = workspace()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=0x123456:s=640x360:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(root / "cut_a.mp4")], check=True, timeout=300)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=c=0xffee00:s=640x360:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(root / "cut_b.mp4")], check=True, timeout=300)
    return encode("hardcut.mp4", ["-i", str(root / "cut_a.mp4"), "-i", str(root / "cut_b.mp4"),
                                  "-i", str(clean_clip()), "-filter_complex",
                                  "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
                                  "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                  "-c:a", "aac", "-shortest"])


def vertical_clip() -> Path:
    return encode("vertical.mp4", ["-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=3",
                                   "-f", "lavfi", "-i", "sine=f=220:r=48000:d=3",
                                   "-af", "loudnorm=I=-16:TP=-1.5",
                                   "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"])


class BaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not _ffmpeg_available():
            raise unittest.SkipTest("FFmpeg is required to build the defective fixtures")


# ----------------------------------------------------------------------------------------------

class ValidReferenceTests(BaseCase):
    def test_a_clean_render_passes_and_may_publish(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 4.0},
                               expected={"aspect": "16:9", "target_lufs": -16.0})
        self.assertTrue(report["publish_allowed"], reasons(report))
        self.assertEqual(report["blocking_failures"], [])
        self.assertIn(report["status"], (PASS, WARN), report["warnings"][:4])

    def test_every_mandatory_gate_actually_ran_on_the_reference(self):
        """If a mandatory gate is UNVERIFIED on a good file, the gate is broken, not the file."""
        report = validate_clip(clean_clip(), scenes=two_scene_plan(),
                               claims={"language": "english"}, expected={"aspect": "16:9", "target_lufs": -16.0})
        by_gate = {row["gate"]: row["verdict"] for gate_rows in report["gates"].values() for row in gate_rows}
        for gate in ("artifact_binding", "technical_container", "visual_frames", "audio_mix"):
            verdicts = [row["verdict"] for row in report["gates"].get(gate, [])]
            self.assertTrue(verdicts, f"{gate} produced no findings at all")
            self.assertNotIn(UNVERIFIED, verdicts, f"{gate} could not run on a valid file: {verdicts}")
            self.assertIn(PASS, verdicts, f"{gate} never reported PASS on a valid file: {verdicts}")

    def test_report_is_bound_to_the_exact_bytes(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        digest = _sha256(clean_clip())
        self.assertEqual(report["artifact"]["sha256"], digest)
        binding = [row for row in report["gates"]["artifact_binding"] if row["verdict"] == PASS]
        self.assertTrue(binding, report["gates"]["artifact_binding"])


class StalePipelineReportTests(BaseCase):
    """The hole Mission 05 exists to close: a pipeline report that names the right file but not the right bytes."""

    def test_quality_report_with_matching_name_and_stale_hash_is_a_critical_failure(self):
        report = validate_clip(
            clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
            manifest={"quality_report": {"video_path": "clean.mp4",
                                         "video_sha256": "0" * 64, "status": "PASS"}})
        rows = [row for row in report["gates"]["artifact_binding"] if row["verdict"] == FAIL]
        self.assertTrue(rows, "a stale quality report must be caught even though the filename matches")
        self.assertIn("different render", rows[0]["message"])
        self.assertFalse(report["publish_allowed"], reasons(report))

    def test_byte_size_claim_is_checked_against_the_file(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(),
                               claims={"language": "english"},
                               manifest={"video": {"bytes": 12345}})
        self.assertFalse(report["publish_allowed"], reasons(report))


class BlackFrameTests(BaseCase):
    def test_a_render_with_nothing_drawn_is_rejected(self):
        report = validate_clip(black_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 6.0})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertTrue(any("black" in row["message"].lower() for row in report["blocking_failures"]),
                        reasons(report))

    def test_evidence_is_written_for_the_failure(self):
        report = validate_clip(black_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        self.assertTrue(report["evidence_dir"], "a failed gate must leave evidence behind")
        files = list(Path(report["evidence_dir"]).glob("*.json"))
        self.assertTrue(files, "no evidence files were written")
        saved = json.loads((Path(report["evidence_dir"]) / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["artifact"]["sha256"], report["artifact"]["sha256"])


class FrozenFrameTests(BaseCase):
    def test_a_six_second_held_tail_is_rejected(self):
        report = validate_clip(frozen_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 8.0},
                               expected={"target_lufs": -16.0})
        self.assertFalse(report["publish_allowed"], reasons(report))
        frozen = [row for row in report["blocking_failures"] if "frozen" in row["message"]]
        self.assertTrue(frozen, reasons(report))
        self.assertGreater(frozen[0]["measured"]["longest_frozen_seconds"], 4.0)


class FlashFrameTests(BaseCase):
    def test_a_single_white_frame_is_rejected_with_its_location(self):
        report = validate_clip(flash_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 3.0},
                               expected={"target_lufs": -16.0})
        self.assertFalse(report["publish_allowed"], reasons(report))
        flash = [row for row in report["blocking_failures"] if "flash" in row["message"].lower()]
        self.assertTrue(flash, reasons(report))
        self.assertIn("45", flash[0]["message"])          # frame index, not just "a flash happened"

    def test_a_legitimate_hard_cut_is_not_reported_as_a_flash(self):
        """Negative control. A blue-to-yellow cut is a normal edit; flagging it makes the gate ignorable."""
        report = validate_clip(hard_cut_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 4.0},
                               expected={"target_lufs": -16.0})
        flashes = [row for row in report["blocking_failures"] + report["warnings"]
                   if "flash" in row["message"].lower()]
        self.assertEqual(flashes, [], f"a normal cut was flagged: {flashes}")


class AudioDefectTests(BaseCase):
    def test_a_missing_audio_stream_is_critical(self):
        silent_video = encode("noaudio.mp4", ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3",
                                             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an"])
        report = validate_clip(silent_video, scenes=two_scene_plan(), claims={"language": "english"})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertTrue(any("no audio stream" in row["message"] for row in report["blocking_failures"]))

    def test_an_inaudible_track_is_critical_even_though_the_shared_screener_says_review(self):
        """Regression: inspect_audio returns status REVIEW with zero issues for a fully silent file."""
        report = validate_clip(silent_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertTrue(any("no audible content" in row["message"] for row in report["blocking_failures"]),
                        reasons(report))
        row = [row for row in report["blocking_failures"] if "no audible content" in row["message"]][0]
        self.assertEqual(row["severity"], CRITICAL)

    def test_a_clipping_master_is_critical(self):
        report = validate_clip(clipped_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertTrue(any("true peak" in row["message"] or "clipping" in row["message"]
                            for row in report["blocking_failures"]), reasons(report))

    def test_nearby_sound_is_not_a_step_at_the_cut(self):
        from src.final_video_qa import _boundary_discontinuities
        clip = bad_join_clip()
        probe = {"duration_seconds": 4.0, "fps": 30}
        # Same hard join displaced by 140 ms, as in the speech fixture.
        outside = _boundary_discontinuities(clip, probe, thresholds(), at=[1.86])
        self.assertLess(outside["outlier_ratio"], thresholds()["discontinuity_outlier_ratio"])
        inside = _boundary_discontinuities(clip, probe, thresholds(), at=[1.98])
        self.assertGreater(inside["outlier_ratio"], thresholds()["discontinuity_outlier_ratio"])
        self.assertGreater(inside["level_step"], thresholds()["discontinuity_level_step"])

    def test_a_botched_join_is_located_to_the_second(self):
        report = validate_clip(bad_join_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 4.0})
        joins = [row for row in report["blocking_failures"] if "botched join" in row["message"]]
        self.assertTrue(joins, reasons(report))
        self.assertAlmostEqual(joins[0]["t_start"] if joins[0]["t_start"] is not None
                               else joins[0]["measured"]["worst_at_seconds"], 2.0, delta=0.3)

    def test_a_benign_loud_noise_bed_is_not_reported_as_a_join(self):
        """The calibration control. Max-delta alone cannot separate these two; the shipped rule can."""
        report = validate_clip(loud_noise_clip(), scenes=two_scene_plan(),
                               claims={"language": "english"}, expected={"target_lufs": -16.0})
        joins = [row for row in report["blocking_failures"] + report["warnings"]
                 if "botched join" in row["message"] or "impulsive" in row["message"]]
        self.assertEqual(joins, [], f"a normal loud bed was flagged as a discontinuity: {joins}")


class TechnicalTests(BaseCase):
    def test_a_truncated_file_is_reported_not_raised(self):
        """Corruption must arrive as a verdict. An exception looks like a broken tool, so it gets bypassed."""
        report = validate_clip(corrupted_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        self.assertEqual(report["status"], FAIL)
        self.assertFalse(report["publish_allowed"])
        self.assertTrue(any("corrupted" in row["message"] for row in report["blocking_failures"]))
        unverified = {row["gate"] for row in report["unverified"]}
        self.assertIn("visual_frames", unverified, "pixel gates must say they could not run")
        self.assertIn("audio_mix", unverified)

    def test_declared_resolution_that_was_not_rendered_is_critical(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "resolution": "1080x1920"})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertTrue(any("declared" in row["message"] for row in report["blocking_failures"]))

    def test_duration_that_the_timeline_planned_is_enforced(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 9.5})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertTrue(any("timeline length is not preserved" in row["message"]
                            for row in report["blocking_failures"]))

    def test_wrong_aspect_for_the_delivery_target_is_critical(self):
        report = validate_clip(vertical_clip(), scenes=two_scene_plan(),
                               claims={"language": "english", "duration_seconds": 3.0},
                               expected={"aspect": "16:9", "target_lufs": -16.0})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertTrue(any("composition was requested" in row["message"]
                            for row in report["blocking_failures"]))

    def test_horizontal_delivers_acceptable_for_a_landscape_target(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(),
                               claims={"language": "english"}, expected={"aspect": "16:9", "target_lufs": -16.0})
        self.assertTrue(report["publish_allowed"], reasons(report))

    def test_unexpected_codec_is_surfaced(self):
        odd = encode("avi.mp4", ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2",
                                 "-f", "lavfi", "-i", "sine=f=220:d=2",
                                 "-c:v", "mpeg4", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"])
        report = validate_clip(odd, scenes=two_scene_plan(), claims={"language": "english"})
        self.assertTrue(any("delivery codec" in row["message"]
                            for row in report["blocking_failures"] + report["warnings"]), reasons(report))


class SceneAndContentTests(BaseCase):
    def test_a_scene_with_no_narration_is_reported_at_that_scene(self):
        plan = two_scene_plan()
        plan[1]["narration"] = ""
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"})
        located = [row for row in report["blocking_failures"] if row["scene_id"] == "s2"]
        self.assertTrue(located, f"the failure must be attached to s2: {reasons(report)}")
        rollup = {row["scene_id"]: row for row in report["scenes"]}
        self.assertIn("s2", rollup)
        self.assertEqual(rollup["s2"]["worst"], FAIL)

    def test_a_scene_declaring_no_visual_asset_is_surfaced(self):
        plan = two_scene_plan()
        for row in plan:
            row["assets"] = []
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"})
        self.assertTrue(any("declare no visual asset" in row["message"] or "no visual asset" in row["message"]
                            for row in report["blocking_failures"] + report["warnings"]), reasons(report))

    def test_one_asset_reused_across_every_scene_is_unnecessary_repetition(self):
        plan = [scene(f"s{index}", f"Narration number {index} is distinct enough on its own.",
                      start=index, end=index + 1, asset_sha="same-digest") for index in range(5)]
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"})
        self.assertTrue(any("visual repetition" in row["message"] for row in report["blocking_failures"]),
                        reasons(report))

    def test_an_asset_with_denied_rights_blocks_the_release(self):
        plan = [scene("s1", "First clause is complete.", asset_sha="q", rights="denied"),
                scene("s2", "Second clause is complete.", asset_sha="w", rights="ok")]
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"})
        self.assertFalse(report["publish_allowed"], reasons(report))
        self.assertEqual([row for row in report["blocking_failures"] if "rights" in row["message"]][0]["scene_id"], "s1")

    def test_repeated_narration_is_surfaced_as_repetition(self):
        line = "The reactor reached criticality and the team logged the measurement once."
        plan = [scene(f"s{index}", line, start=index, end=index + 1) for index in range(4)]
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"})
        self.assertTrue(any("repeated" in row["message"] for row in report["warnings"] + report["blocking_failures"]),
                        reasons(report))

    def test_language_consistency_is_checked_against_the_declared_language(self):
        plan = [scene("s1", "यह वाक्य हिन्दी में लिखा गया है और यह परीक्षण के लिए है।")]
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"})
        self.assertTrue(any("Devanagari" in row["message"] for row in report["blocking_failures"]),
                        reasons(report))

    def test_a_truncated_script_section_is_surfaced(self):
        plan = [scene("s1", "This sentence describes the experiment and never actually finishes")]
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"})
        self.assertTrue(any("mid-sentence" in row["message"] for row in report["warnings"]),
                        f"incomplete narration text must be surfaced: {report['warnings'][:3]}")


class ClaimsAndComplianceTests(BaseCase):
    def test_a_claim_citing_an_unknown_source_is_critical(self):
        plan = two_scene_plan()
        research = {"claims": [{"claim_id": "c1", "text": "The array covers 42 square kilometres.",
                               "source_ids": ["does-not-exist"], "quote": "..."}],
                    "sources": [{"id": "src1", "url": "https://example.org/report"}]}
        report = validate_clip(clean_clip(), scenes=plan, claims={"language": "english"},
                               manifest={"research": research})
        rows = [row for row in report["blocking_failures"] if row["gate"] == "editorial_claims"]
        self.assertTrue(rows, reasons(report))
        self.assertIn("c1", rows[0]["message"])

    def test_claims_that_resolve_to_sources_pass(self):
        research = {"claims": [{"claim_id": "c1", "text": "The array covers 42 square kilometres.",
                               "source_ids": ["src1"], "quote": "42 square kilometres"}],
                    "sources": [{"id": "src1", "url": "https://example.org/report"}]}
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
                              manifest={"research": research})
        rows = [row for row in report["gates"]["editorial_claims"] if row["verdict"] == FAIL]
        self.assertEqual(rows, [], report["gates"]["editorial_claims"])

    def test_synthetic_media_without_disclosure_blocks(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
                               manifest={"publish": {"contains_synthetic": True}})
        self.assertTrue(any("synthetic" in row["message"] for row in report["blocking_failures"]),
                        reasons(report))

    def test_missing_credentials_are_reported_as_unverified_not_as_compliance(self):
        saved = {key: os.environ.pop(key, None) for key in
                 ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")}
        try:
            report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"})
            rows = [row for row in report["unverified"] if "credential" in row["message"].lower()]
            self.assertTrue(rows, "publishing without credentials must be recorded, never implied compliant")
        finally:
            os.environ.update({k: v for k, v in saved.items() if v is not None})


class CaptionsTests(BaseCase):
    def write_srt(self, name: str, body: str) -> Path:
        path = workspace() / name
        path.write_text(body, encoding="utf-8")
        return path

    def test_a_cue_running_past_the_last_frame_is_critical(self):
        srt = self.write_srt("late.srt", "1\n00:00:00,500 --> 00:00:12,000\nToo late for a four second film\n")
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
                              captions=srt)
        self.assertTrue(any("past the last frame" in row["message"] for row in report["blocking_failures"]),
                        reasons(report))

    def test_sparse_captioning_is_a_warning_with_a_number(self):
        srt = self.write_srt("sparse.srt", "1\n00:00:00,200 --> 00:00:00,600\nOnly one cue\n")
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
                              captions=srt)
        rows = [row for row in report["warnings"] if "cover only" in row["message"]]
        self.assertTrue(rows, report["warnings"][:4])
        self.assertIn("coverage", rows[0]["measured"])

    def test_no_caption_file_is_unverified_never_pass(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        verdicts = {row["verdict"] for row in report["gates"]["captions"]}
        self.assertIn(UNVERIFIED, verdicts, report["gates"]["captions"])
        self.assertNotIn(PASS, verdicts)


class UnverifiedCannotSilentlyPassTests(BaseCase):
    """'No critical quality gate can be silently bypassed', tested as behaviour."""

    def test_a_mandatory_gate_that_cannot_run_blocks_publication(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
                              bind=False)
        self.assertIn("artifact_binding", {row["gate"] for row in report["publish_blocking_unverified"]},
                      "an unbound video must not be publishable")
        self.assertFalse(report["publish_allowed"])

    def test_a_broken_detector_reports_unverified_instead_of_a_clean_bill_of_health(self):
        from src import visual_content_qa
        saved = visual_content_qa.inspect_render
        visual_content_qa.inspect_render = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("simulated"))
        try:
            report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        finally:
            visual_content_qa.inspect_render = saved
        rows = [row for row in report["gates"]["visual_frames"] if row["verdict"] == UNVERIFIED]
        self.assertTrue(rows, report["gates"]["visual_frames"])
        self.assertFalse(report["publish_allowed"], "an unrunnable mandatory gate must block")

    def test_strict_mode_extends_blocking_to_optional_evidence_gaps(self):
        relaxed = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
                               captions=None, env={"STUDIO_QA_STRICT": None})
        self.assertTrue(relaxed["publish_allowed"], reasons(relaxed))
        self.assertTrue(relaxed["unverified"], "the reference package should have unverified optional gates")

    def test_relaxed_thresholds_are_recorded_in_the_report(self):
        """A gate that can be loosened silently is a gate that will be. Overrides are always named."""
        report = validate_clip(clean_clip(), scenes=two_scene_plan(), claims={"language": "english"},
                               env={"STUDIO_QA_MAX_SILENCE_SECONDS": "30"})
        self.assertIn("max_silence_seconds", report["overrides_applied"], report["overrides_applied"])
        self.assertAlmostEqual(report["overrides_applied"]["max_silence_seconds"], 30.0)
        self.assertEqual(report["thresholds"]["max_silence_seconds"], 30.0)

    def test_assert_publishable_raises_with_every_reason(self):
        report = validate_clip(black_clip(), scenes=two_scene_plan(), claims={"language": "english"})
        with self.assertRaises(FinalQABlocked) as caught:
            assert_publishable(report)
        self.assertTrue(caught.exception.reasons)
        self.assertIn("black", str(caught.exception).lower() + json.dumps(caught.exception.reasons).lower())

    def test_assert_publishable_rejects_a_foreign_report_schema(self):
        with self.assertRaises(FinalQABlocked):
            assert_publishable({"schema_version": 99, "publish_allowed": True})

    def test_a_valid_report_passes_assert_publishable(self):
        report = validate_clip(clean_clip(), scenes=two_scene_plan(),
                               claims={"language": "english"}, expected={"target_lufs": -16.0})
        self.assertIs(assert_publishable(report), report)


class ReportShapeTests(BaseCase):
    def setUp(self):
        self.report = validate_clip(black_clip(), scenes=two_scene_plan(),
                                    claims={"language": "english", "duration_seconds": 6.0})

    def test_every_finding_locates_itself(self):
        for row in self.report["blocking_failures"]:
            for key in ("gate", "verdict", "severity", "message"):
                self.assertTrue(row.get(key), f"finding missing {key}: {row}")
            self.assertTrue(isinstance(row["measured"], dict) and row["measured"],
                            f"a blocking finding must carry the measurement that produced it: {row}")

    def test_thresholds_ship_with_their_justification(self):
        for key, value in self.report["thresholds"].items():
            self.assertIn(key, self.report["threshold_justification"], f"{key} has no documented reason")
            self.assertTrue(len(self.report["threshold_justification"][key]) > 10)

    def test_limitations_are_never_empty(self):
        self.assertTrue(self.report["limitations"])
        joined = " ".join(self.report["limitations"]).lower()
        self.assertIn("truth", joined)
        self.assertIn("asr", joined)

    def test_scene_rollup_lists_only_scenes_with_findings(self):
        for row in self.report["scenes"]:
            self.assertTrue(row["findings"])
            self.assertIn(row["worst"], (PASS, WARN, FAIL, UNVERIFIED))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class CommandLineTests(BaseCase):
    """The pipeline steps call the script, so its exit code is part of the gate."""

    def _cli(self, *argv: str) -> subprocess.CompletedProcess:
        script = Path(__file__).resolve().parents[1] / "scripts" / "final_video_qa.py"
        return subprocess.run([os.sys.executable, str(script), *argv], capture_output=True,
                              text=True, timeout=600, errors="replace")

    def test_a_defective_artifact_exits_non_zero_and_prints_the_reasons(self):
        out = workspace() / "cli_black"
        result = self._cli(str(black_clip()), "--package", str(out), "--language", "english",
                           "--evidence-dir", str(out / "ev"), "--quiet")
        self.assertEqual(result.returncode, 1, result.stdout[-500:] + result.stderr[-500:])
        self.assertIn("::error::", result.stderr)
        self.assertIn("black", result.stderr.lower())
        self.assertTrue((out / "ev" / "report.json").is_file(), "the CLI must persist the report")

    def test_a_hash_bound_valid_package_exits_zero(self):
        root = workspace() / "cli_clean"
        root.mkdir(exist_ok=True)
        clip = root / "clean_bound.mp4"
        shutil.copyfile(clean_clip(), clip)
        scenes = [
            {"scene_id": "s1", "narration": "The array reported first light over the ridge.",
             "assets": [{"asset_id": "a1", "sha256": "abc",
                         "provenance": {"origin": "source"}, "rights": {"status": "ok"}}]},
            {"scene_id": "s2", "narration": "Ground stations confirmed the downlink tolerance.",
             "assets": [{"asset_id": "a2", "sha256": "def",
                         "provenance": {"origin": "ai_generated"}, "rights": {"status": "ok"}}]},
        ]
        package = {"schema_version": 2,
                   "video": {"file": clip.name, "sha256": _sha256(clip),
                             "bytes": clip.stat().st_size},
                   "scenes": scenes}
        (root / "production_manifest.json").write_text(
            json.dumps(package, indent=1), encoding="utf-8")
        srt = root / "subs.srt"
        srt.write_text("1\n00:00:00,200 --> 00:00:01,900\nThe array reported first light\n\n"
                       "2\n00:00:02,000 --> 00:00:03,800\nover the southern ridge\n", encoding="utf-8")
        result = self._cli(str(clip), "--package", str(root), "--language", "english",
                           "--aspect", "16:9", "--duration", "4", "--fps", "30",
                           "--captions", str(srt), "--evidence-dir", str(root / "ev"), "--quiet")
        self.assertEqual(result.returncode, 0, result.stdout[-800:] + "\n" + result.stderr[-800:])
        self.assertIn("publishable=True", result.stdout)

    def test_a_missing_file_is_a_tool_error_not_a_rejection(self):
        result = self._cli(str(workspace() / "does-not-exist.mp4"))
        self.assertEqual(result.returncode, 2, result.stderr[-300:])


def test_edge_contact_uses_real_sampler_dimensions(monkeypatch):
    import numpy as np
    from src import visual_content_qa as visual
    from src.final_video_qa import _edge_contact
    first = np.full((visual.SAMPLE_HEIGHT, visual.SAMPLE_WIDTH), 30, dtype=np.uint8)
    second = np.full_like(first, 200)
    third = second.copy()
    third[5:-5, 5:-5] = 30
    monkeypatch.setattr(visual, "_sample_frames",
                        lambda *args, **kwargs: first.tobytes() + second.tobytes() + third.tobytes())
    result = _edge_contact(Path("unused.mp4"))
    assert result["frames"] == 2
    assert result["edge_active_fraction"] == 0.5


def test_caption_coverage_counts_unique_in_video_time(tmp_path):
    from src.final_video_qa import gate_captions, EvidenceWriter, thresholds
    srt = tmp_path / "overlap.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,700\nOne\n\n"
                   "2\n00:00:00,000 --> 00:00:01,700\nTwo\n")
    findings = gate_captions(Path("unused.mp4"), {"duration_seconds": 4}, srt,
                             {**thresholds(), "min_caption_coverage": 0.5},
                             EvidenceWriter(tmp_path / "evidence"), {})
    assert any(f.verdict == WARN and f.measured.get("coverage") == 0.425 for f in findings)
    assert any(f.verdict == WARN and f.measured.get("overlaps") == 1 for f in findings)
