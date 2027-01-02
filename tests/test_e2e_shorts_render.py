"""End-to-end Shorts build with real FFmpeg and no network.

Narration and image providers are replaced by local generators, so the test
exercises timing alignment, caption burn-in, the explainer-card fallback, the
batched join, technical QA, sidecar/manifest writing, checkpoint resume and the
release gate exactly as a production run does.
"""
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import config, ffmpeg_utils

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

SCRIPT = {
    "title": "How a transformer changes voltage", "hook": "Two coils, one field", "category": "physics",
    "scenes": [
        {"say": "A transformer has two separate coils of copper wire wrapped around one shared iron core.", "caption": "Two coils share one iron core.",
         "label": "Two coils", "image": "copper coils on an iron core", "keywords": ["transformer", "coil"]},
        {"say": "Alternating current in the first coil creates a magnetic field that keeps changing direction every cycle.", "caption": "Changing current makes a changing field.",
         "label": "Magnetic field", "image": "magnetic field lines around a coil", "keywords": ["magnetic field"]},
        {"say": "That changing field induces a voltage in the second coil, set by its number of turns.", "caption": "The field induces voltage in coil two.",
         "label": "Induction", "image": "a glowing second coil", "keywords": ["induction"]},
    ],
}


# Mission 02 items 6/7. Written the way the production writer is prompted to
# write (core/news_shorts_writer.py:295): a genuine blend with at least two
# Devanagari words and two Latin words per scene, not an English sentence with
# one Hindi noun dropped in.
HINGLISH_SCRIPT = {
    "title": "Transformer kaise work karta है", "hook": "दो coils, one field", "category": "physics",
    "scenes": [
        {"say": "एक transformer में two separate coils होती हैं, but they share one iron core.",
         "caption": "दो coils, one shared iron core.", "label": "दो coils",
         "image": "copper coils on an iron core", "keywords": ["transformer", "coil"]},
        {"say": "पहली coil में alternating current बहता है, और इससे magnetic field बदलता रहता है.",
         "caption": "बदलता current, बदलता field.", "label": "Magnetic field",
         "image": "magnetic field lines around a coil", "keywords": ["magnetic field"]},
        {"say": "यही field दूसरी coil में voltage induce करता है, according to its turns.",
         "caption": "field induces voltage in coil two.", "label": "Induction",
         "image": "a glowing second coil", "keywords": ["induction"]},
    ],
}


def _fake_synthesise(text, build_dir, language="english", gender="male"):
    """A 6 s tone stands in for speech; timings split it by sentence."""
    path = Path(build_dir) / "voice.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=220:sample_rate=44100:duration=6", "-af", "volume=0.5,tremolo=f=5:d=0.6",
                    "-ac", "1", str(path)], check=True)
    from core.voice import _file_sha256, _speech_chunks
    sentences = _speech_chunks(text, language=language)
    step = 6.0 / max(len(sentences), 1)
    (Path(build_dir) / "narration_synthesis_report.json").write_text(json.dumps({
        "requested_engine": "tone", "actual_engine": "tone", "voice": "test tone (not speech)",
        "language": language, "audio_sha256": _file_sha256(path),
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "signal_screen": {"version": 1, "phrase_count": len(sentences),
                          "minimum_phrase_non_silent_seconds": round(step * 0.8, 3),
                          "assembled_non_silent_seconds": 5.4},
        "assembled_duration_seconds": 6.0, "human_voice_review": "pending",
    }))
    return path, [(i * step, (i + 1) * step, sentence) for i, sentence in enumerate(sentences)]


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg/FFprobe are required for the render test")
class ShortsEndToEndTests(unittest.TestCase):
    def setUp(self):
        from core import db
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.output, self.build = root / "output", root / "build"
        self.output.mkdir(); self.build.mkdir()
        self.image_calls = []

        def fake_image(prompt, path, category="general", **kwargs):
            """Provider answers for every scene except the second."""
            from PIL import Image, ImageDraw
            self.image_calls.append(Path(path).name)
            if Path(path).name == "img1.jpg":
                return False
            image = Image.new("RGB", (1080, 1920), (20 + 60 * len(self.image_calls), 60, 120))
            draw = ImageDraw.Draw(image)
            for offset in range(0, 1920, 120):
                draw.rectangle([100, offset, 980, offset + 60], fill=(200, 180 - offset // 20, 60))
            image.save(path, quality=90)
            Path(str(path) + ".source.json").write_text(json.dumps(
                {"provider": "test-generator", "ai_generated": True, "licence": "generated"}), encoding="utf-8")
            return True

        patches = [
            patch.object(config, "OUTPUT_DIR", self.output), patch.object(config, "BUILD_DIR", self.build),
            patch.object(config, "STATE_DIR", root / "state"), patch.object(config, "LOG_DIR", root / "logs"),
            patch.object(db, "DB_PATH", root / "studio.sqlite"),
            patch("core.pipeline.synthesise", side_effect=_fake_synthesise),
            patch("core.pipeline.generate_image", side_effect=fake_image),
            patch("core.pipeline.fetch_clip", return_value=False),
            patch("core.pipeline.generate_ai_video", return_value=False),
            patch("core.images.generate_image", return_value=False),   # thumbnail backgrounds stay offline
            patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "", "ALLOW_FALLBACK_VISUAL_UPLOAD": "",
                                    "THUMBNAIL_PROVIDER": "local", "OPENVINO_LTX_MODEL_DIR": ""}),
        ]
        self.mocks = [item.start() for item in patches]
        for item in patches:
            self.addCleanup(item.stop)
        self.addCleanup(self.tmp.cleanup)
        db.init_db()
        self.db = db
        self.synth = self.mocks[5]

    def test_transformer_diagrams_without_providers(self):
        from core import pipeline
        from core.transformer_motion import plan
        self.assertEqual([plan(SCRIPT, sc) for sc in SCRIPT["scenes"]],
                         ["windings", "flux", "induction"])
        self.assertIsNone(plan(SCRIPT, dict(SCRIPT["scenes"][0], visual_type="archival")))
        self.assertIsNone(plan(dict(SCRIPT, category="news"), SCRIPT["scenes"][1]))
        job = self.db.save_video(SCRIPT["title"], "shorts", "english", "physics", SCRIPT)
        with patch("core.pipeline.fetch_clip", side_effect=AssertionError("Unexpected stock search")):
            video = Path(pipeline.build_shorts(SCRIPT, job, language="english"))
        self.assertFalse(self.image_calls)
        folder = self.build / f"job_{job}"
        self.assertEqual(ffmpeg_utils.probe_streams(video)["fps"], 30)
        report = json.loads((folder / "visual_fallback_report.json").read_text())
        self.assertEqual((report["fallback_card_count"], report["visual_count"]), (0, 3))
        assets = json.loads((folder / "asset_manifest.json").read_text())["assets"]
        self.assertEqual(len({a["sha256"] for a in assets}), 3)
        for asset in assets:
            source = json.loads((folder / (asset["file"] + ".source.json")).read_text())
            self.assertEqual(source["graphic_kind"], "diagram")
        from scripts.package_standard_short_review import create_review_package
        package = create_review_package(SCRIPT, folder, video=video, pipeline_job_id=job)
        summary = json.loads((package / "package_summary.json").read_text())
        self.assertNotEqual(summary["qa_statuses"]["assets"], "FAIL", summary)
        self.assertEqual(summary["qa_statuses"]["audio"], "FAIL")  # synthetic test tone

    @patch("core.transformer_motion.plan", return_value=None)
    def test_build_resume_and_release_gate(self, _diagram_unavailable):
        from core import pipeline, release_gate
        job_id = self.db.save_video(SCRIPT["title"], "shorts", "english", "physics", SCRIPT)
        with patch.object(pipeline.cfg, "OUTPUT_DIR", self.output), patch.object(pipeline.cfg, "BUILD_DIR", self.build):
            video = Path(pipeline.build_shorts(SCRIPT, job_id, language="english"))
            self.assertTrue(video.is_file())
            self.assertFalse(list(self.output.glob("*.partial*")), "partial render left beside the deliverable")

            streams = ffmpeg_utils.probe_streams(video)
            self.assertEqual((streams["width"], streams["height"]), (1080, 1920))
            self.assertEqual(streams["video_codec"], "h264")
            self.assertEqual(streams["pix_fmt"], "yuv420p")
            self.assertEqual(streams["audio_codec"], "aac")
            self.assertAlmostEqual(streams["duration_seconds"], 6.0, delta=1.5)
            self.assertEqual(streams["fps"], 30.0)

            def rms(start):
                raw = subprocess.check_output([
                    ffmpeg_utils.ffmpeg_bin(), "-v", "error", "-ss", f"{start:.2f}", "-t", "0.2",
                    "-i", str(video), "-vn", "-ar", "16000", "-ac", "1", "-f", "s16le", "-",
                ], timeout=90)
                samples = [item[0] for item in struct.iter_unpack("<h", raw)]
                self.assertTrue(samples)
                return math.sqrt(sum(sample * sample for sample in samples) / len(samples))

            # The diagnostic tone is not speech. Its equal-phase windows detect
            # whether the final mix was incorrectly faded during the last beat.
            self.assertGreater(rms(5.6), rms(5.0) * 0.80)

            job_dir = self.build / f"job_{job_id}"
            quality = json.loads((job_dir / "quality_report.json").read_text(encoding="utf-8"))
            self.assertIn(quality["status"], {"PASS", "REVIEW"}, quality.get("issues"))
            fallback = json.loads((job_dir / "visual_fallback_report.json").read_text(encoding="utf-8"))
            self.assertEqual((fallback["fallback_card_count"], fallback["visual_count"]), (1, 3))
            self.assertFalse(quality.get("upload_blocked"))
            audio = json.loads((job_dir / "audio_quality_report.json").read_text(encoding="utf-8"))
            self.assertIn(audio["status"], {"PASS", "REVIEW", "FAIL"})
            self.assertEqual(audio.get("human_review_status"), "pending")
            for name in ("captions.en.srt", "captions.en.vtt", "asset_manifest.json", "licenses.csv",
                         "credits.txt", "scene_timing.json", "checkpoint.json", "subs.ass"):
                self.assertTrue((job_dir / name).is_file(), name)
            timing = json.loads((job_dir / "scene_timing.json").read_text(encoding="utf-8"))
            spans = timing if isinstance(timing, list) else timing.get("scenes", [])
            self.assertEqual(len(spans), 3)

            # The exact nested render inputs can be packaged, but a declared
            # test tone must never become releasable narration.
            from scripts.package_standard_short_review import create_review_package
            from tests.review_package_fixture import fake_media
            with fake_media("shortform"):
                package = create_review_package(SCRIPT, job_dir, video=video, pipeline_job_id=job_id)
            packaged = json.loads((package / "production_manifest.json").read_text(encoding="utf-8"))
            summary = json.loads((package / "package_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(len(packaged["scenes"]), 3)
            self.assertEqual(summary["qa_statuses"]["audio"], "FAIL")
            source_manifest = json.loads((job_dir / "asset_manifest.json").read_text(encoding="utf-8"))
            from core.review_contract import sha256_file
            for source, scene in zip(source_manifest["assets"], packaged["scenes"]):
                self.assertEqual(source["sha256"], sha256_file(package / scene["assets"][0]["path"]))

            row = self.db.get_video(job_id)
            self.assertEqual(row["status"], "done")
            # Production builds always run the §23 output-package audit before
            # the release gate (write_package_audit); this fixture mirrors the
            # complete audit so the gate only reports the human review.
            (job_dir / "package_audit.json").write_text(json.dumps({
                "total_items": 15, "present_count": 15, "missing_count": 0,
                "missing": [], "complete": True}), encoding="utf-8")
            # With no decisions the local gate reports human_review; the package
            # itself also fails audio QA because this fixture is not speech.
            gate = release_gate.evaluate(row, job_dir)
            self.assertEqual([item.split(":")[0] for item in gate["blocking"]], ["human_review"], gate["blocking"])
            self.assertEqual({c["status"] for c in gate["checks"] if c["check"] != "human_review"}, {"PASS"})

            # Resume: nothing expensive is repeated and the same file is returned.
            voice_calls, image_calls = self.synth.call_count, len(self.image_calls)
            again = Path(pipeline.build_shorts(SCRIPT, job_id, language="english"))
            self.assertEqual(again, video)
            self.assertEqual(self.synth.call_count, voice_calls)
            retry_calls = self.image_calls[image_calls:]
            self.assertEqual(len(retry_calls), 3)  # initial attempt plus two bounded retries
            self.assertTrue(all(name == "img1.jpg" for name in retry_calls),
                            "resume must retry only the failed scene, never regenerate successful scenes")

    def test_failed_render_is_recorded_and_resumable(self):
        from core import pipeline
        job_id = self.db.save_video("Resume " + SCRIPT["title"], "shorts", "english", "physics", SCRIPT)
        with patch.object(pipeline.cfg, "OUTPUT_DIR", self.output), patch.object(pipeline.cfg, "BUILD_DIR", self.build):
            with patch("core.editor_shorts.render", side_effect=RuntimeError("simulated encoder crash")):
                with self.assertRaises(RuntimeError):
                    pipeline.build_shorts(SCRIPT, job_id, language="english")
            self.assertEqual(self.db.get_video(job_id)["status"], "failed")
            self.assertFalse((self.output / f"shorts_{job_id}.mp4").exists())
            calls = self.synth.call_count
            from core import dedupe, editor_shorts, recovery
            from core.upload_guard import ReviewPackageBusy, review_package_lock
            package = self.build / f"job_{job_id}" / "shared_review_package"
            topics = self.build / "recovery_topics.json"
            topics.write_text(json.dumps([{"title": "Resume " + SCRIPT["title"]}]))
            real_render = editor_shorts.render

            def guarded_render(*args, **kwargs):
                # A genuinely successful render must not re-enter the package lock.
                with self.assertRaises(ReviewPackageBusy), review_package_lock(package):
                    pass
                return real_render(*args, **kwargs)

            with patch.object(editor_shorts, "render", side_effect=guarded_render), \
                    patch("core.topics.TOPICS_PATH", topics):
                video = Path(recovery.resume(self.db.get_video(job_id)))
            self.assertTrue(video.is_file())
            self.assertEqual(self.synth.call_count, calls, "narration was synthesised again on resume")
            self.assertEqual(self.db.get_video(job_id)["status"], "done")
            self.assertEqual(self.db.get_video(job_id)["attempts"], 1)
            self.assertTrue(json.loads(topics.read_text())[0]["done"])
            self.assertTrue(any(entry.get("job_id") == job_id and entry.get("status") == "built"
                                for entry in dedupe.Ledger().entries))
            with review_package_lock(package):  # released after successful finalisation
                pass



    def test_the_shared_stage_contract_is_written_by_a_real_render(self):
        """Mission 02: the production pipeline must actually invoke the shared
        stage engines, not merely have them available.

        This drives the real ``build_shorts`` and asserts the canonical ledger
        and structured event stream are produced by the build itself, with the
        pipeline's historical checkpoint names folded onto canonical ids.
        """
        from core import pipeline
        from src.production_v2.stages import read_ledger, required_stages
        job_id = self.db.save_video("Contract " + SCRIPT["title"], "shorts", "english", "physics", SCRIPT)
        with patch.object(pipeline.cfg, "OUTPUT_DIR", self.output), \
                patch.object(pipeline.cfg, "BUILD_DIR", self.build):
            video = Path(pipeline.build_shorts(SCRIPT, job_id, language="english"))
            self.assertTrue(video.is_file())
        build = self.build / f"job_{job_id}"
        ledger = read_ledger(build)
        self.assertIsNotNone(ledger, "build_shorts did not emit the shared stage contract")
        self.assertEqual(ledger["schema"], "production_stages_v1")
        self.assertEqual(ledger["content_type"], "general_short")
        self.assertEqual(ledger["required_stages"], list(required_stages("general_short")))
        recorded = ledger["stages"]
        # Every stage the pipeline has always checkpointed must now be visible
        # under the canonical id, with its historical spelling retained.
        self.assertIn("narration", recorded)
        self.assertEqual(recorded["narration"]["reported_as"], "voice")
        self.assertIn("export", recorded)
        self.assertIn("qa", recorded)
        self.assertTrue(all(record["status"] == "done" for record in recorded.values()),
                        {name: record["status"] for name, record in recorded.items() if record["status"] != "done"})
        events = build / "production_events.jsonl"
        self.assertTrue(events.is_file(), "no structured event stream was written")
        parsed = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(parsed)
        self.assertTrue(all({"timestamp", "level", "run_id", "event", "fields"} <= set(row) for row in parsed))
        self.assertEqual({row["run_id"] for row in parsed}, {str(job_id)})
        # Fail-closed finalization: this build records the four stages the
        # production builder checkpoints today, so it must NOT be reported as a
        # complete fifteen-stage run. That is the honest state, and it is the
        # reason the recovery wrapper warns rather than blocks today.
        from src.production_v2.stages import StageLedger
        revived = StageLedger.load(build)
        verdict = revived.finalize(overall_status="success")
        self.assertEqual(verdict["final_status"], "failed", verdict["blockers"])
        self.assertTrue(set(verdict["missing_stages"]) - {"repair", "publish"})



    def test_hinglish_renders_as_a_first_class_production_language(self):
        """Mission 02 items 6 and 7: Hinglish must render, not merely parse.

        The provider stubs keep this offline; everything asserted on is what the
        real build produced -- a playable 1080x1920 deliverable, burned-in
        captions that still carry the Devanagari half of the script beside the
        Latin half instead of silently transliterating to English, and the same
        shared stage contract the English build writes.
        """
        import re
        from core import pipeline, subtitle_translation
        from src.production_v2.stages import read_ledger, required_stages
        job_id = self.db.save_video(HINGLISH_SCRIPT["title"], "shorts", "hinglish",
                                    "physics", HINGLISH_SCRIPT)
        # Any provider call at all would mean Hinglish still needs the network to
        # caption itself, which is the restriction this test exists to remove.
        def no_network(*args, **kwargs):
            raise AssertionError("Hinglish captions must not require a translation provider")
        with patch.object(pipeline.cfg, "OUTPUT_DIR", self.output), \
                patch.object(pipeline.cfg, "BUILD_DIR", self.build), \
                patch.object(subtitle_translation, "_ask_gemini", no_network), \
                patch.dict(os.environ, {"SHORTS_SUBTITLE_LANGUAGE": "hinglish"}):
            video = Path(pipeline.build_shorts(HINGLISH_SCRIPT, job_id, language="hinglish"))
            self.assertTrue(video.is_file(), "a Hinglish Shorts build produced no deliverable")
            streams = ffmpeg_utils.probe_streams(video)
            self.assertEqual((streams["width"], streams["height"]), (1080, 1920))
            self.assertGreater(streams["duration_seconds"], 0)
            self.assertFalse(list(self.output.glob("*.partial*")))

        build = self.build / f"job_{job_id}"
        ass_path = build / "subs.ass"
        self.assertTrue(ass_path.is_file(), "no caption track was written for the Hinglish build")
        ass = ass_path.read_text(encoding="utf-8")
        devanagari = re.findall(r"[\u0900-\u097F]", ass)
        latin = re.findall(r"[A-Za-z]", ass)
        self.assertGreaterEqual(len(devanagari), 10,
                                "captions dropped the Devanagari half of a Hinglish script")
        self.assertGreaterEqual(len(latin), 20,
                                "captions dropped the Latin half of a Hinglish script")
        # Missing-glyph fallback shows up either as U+FFFD or as a run of
        # question marks; a Hinglish caption that lost its Devanagari would read
        # as boxes here even though the character counts above still pass.
        self.assertNotIn("\ufffd", ass, "glyph fallback produced replacement boxes")
        self.assertNotIn("?" * 3, ass, "captions contain a missing-glyph run")

        report = json.loads((build / "subtitle_translation.json").read_text(encoding="utf-8"))
        self.assertEqual(report["target_language"], "hinglish", report)
        self.assertEqual(report["mode"], "already_target_language", report)
        self.assertEqual(report["caption_check"]["status"], "PASS", report["caption_check"])

        ledger = read_ledger(build)
        self.assertIsNotNone(ledger, "the Hinglish build wrote no shared stage contract")
        self.assertEqual(ledger["content_type"], "general_short")
        for stage in ("narration", "timeline", "export"):
            self.assertEqual(ledger["stages"][stage]["status"], "done", stage)
        self.assertEqual(ledger["stages"]["narration"]["reported_as"], "voice")
        self.assertTrue(set(required_stages("general_short")) <= set(ledger["required_stages"]))

@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is not installed")
class CreditSlateQualityTests(unittest.TestCase):
    """An appended credit slate is dark and silent by design, not a defect."""

    def test_end_card_is_excluded_from_black_and_silence_totals(self):
        from core import quality
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "with_slate.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=6",
                "-f", "lavfi", "-i", "color=c=black:s=1920x1080:r=30:d=4",
                "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=44100:duration=6",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=4",
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v];[2:a][3:a]concat=n=2:v=0:a=1[a]",
                "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                "-t", "10", str(video)], check=True)
            whole = quality.inspect_video(video, profile="longform", sample_count=2)["metrics"]
            body = quality.inspect_video(video, profile="longform", sample_count=2, body_seconds=6.0)["metrics"]
        self.assertGreater(whole["black_seconds"], 3.0)
        self.assertGreater(whole["silence_seconds"], 3.0)
        self.assertEqual(body["black_seconds"], 0)
        self.assertEqual(body["silence_seconds"], 0)
        self.assertAlmostEqual(body["end_card_seconds"], 4.0, delta=0.3)


if __name__ == "__main__":
    unittest.main()
