"""Pipeline-built Short -> shared review package (schema v2)."""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core import review_contract as contract
from scripts.package_standard_short_review import create_review_package, main
from tests.review_package_fixture import approve, fake_media, seal_short_render

NASA = {"provider": "NASA", "page_url": "https://images.nasa.gov/details/PIA00001", "title": "Mars",
        "creator": "NASA/JPL", "licence": "Public Domain", "licence_url": "https://www.nasa.gov/media-guidelines",
        "attribution_text": "NASA/JPL"}
CARD = {"provider": "LabLens/AI Studio local graphic renderer", "asset_type": "programmatic_graphic",
        "ai_generated": False, "fallback": True, "fallback_kind": "local_explainer_card",
        "licence": "Project-created original graphic"}


class StandardShortPackageTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.script = {"title": "Why Mars is red", "description": "Iron oxide.", "language": "english",
                       "scenes": [{"say": "Mars looks red.", "image": "Mars from orbit"},
                                  {"say": "The reason is rust.", "image": "Rusty iron surface"}]}

    def build(self, sidecars=(NASA, NASA), files=("img0.jpg", "raw1.mp4"), quality=None, fallback=None,
              narration=None, verification=None):
        build = self.root / "build" / "job_7"
        build.mkdir(parents=True)
        assets = []
        for index, (name, sidecar) in enumerate(zip(files, sidecars)):
            (build / name).parent.mkdir(parents=True, exist_ok=True)
            (build / name).write_bytes(b"media-%d" % index)
            if sidecar is not None:
                (build / (name + ".source.json")).write_text(json.dumps(sidecar))
            source = build / (name + ".source.json")
            assets.append({"scene": index + 1, "file": name, "sha256": contract.sha256_file(build / name),
                           "source_sha256": contract.sha256_file(source) if source.is_file() else None})
        (build / "asset_manifest.json").write_text(json.dumps({"assets": assets}))
        (build / "subs.ass").write_text("[Events]\n")
        (build / "script.json").write_text(json.dumps(self.script))
        (build / "scene_timing.json").write_text(json.dumps(
            [{"scene": 1, "start": 0.0, "duration": 3.0}, {"scene": 2, "start": 3.0, "duration": 4.0}]))
        (build / "quality_report.json").write_text(json.dumps(quality or {"status": "PASS"}))
        (build / "audio_quality_report.json").write_text(json.dumps({"status": "PASS"}))  # fixture, not real QA
        if fallback:
            (build / "visual_fallback_report.json").write_text(json.dumps(fallback))
        (build / "narration_synthesis_report.json").write_text(json.dumps(narration or {
            "requested_engine": "edge", "actual_engine": "edge", "fallback_reason": None,
            "voice": "en-GB-RyanNeural", "language": "english"}))
        if verification:
            (build / "verification.json").write_text(json.dumps(verification))
        video = self.root / "output" / "shorts_7.mp4"
        video.parent.mkdir(exist_ok=True)
        video.write_bytes(b"\0" * 4096)
        seal_short_render(build, self.script, video, build / "subs.ass")
        return build, video

    def package(self, mode="shortform", **kwargs):
        build, video = self.build(**kwargs)
        with fake_media(mode):
            root = create_review_package(self.script, build, video=video, mode=mode, pipeline_job_id=7)
        return root, json.loads((root / "production_manifest.json").read_text()), \
            json.loads((root / "package_summary.json").read_text())

    def test_sourced_short_becomes_a_reviewable_package(self):
        root, manifest, summary = self.package()
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])
        self.assertEqual(manifest["mode"], "shortform")
        first, second = manifest["scenes"]
        self.assertEqual(first["narration"], "Mars looks red.")
        self.assertEqual((first["start_seconds"], second["start_seconds"]), (0.0, 3.0))
        self.assertEqual(first["assets"][0]["provenance"]["origin"], "source")
        self.assertEqual(first["assets"][0]["rights"]["license"], "Public Domain")
        self.assertEqual(first["assets"][0]["rights"]["status"], "unreviewed")
        self.assertEqual(second["assets"][0]["asset_type"], "video")
        self.assertIn("#Shorts", manifest["publish"]["title"])
        self.assertEqual(manifest["narration"]["provider"], "edge")
        self.assertFalse(manifest["narration"]["fallback_used"])
        with fake_media():
            self.assertTrue(contract.evaluate_release(root, approve(root), expected_mode="shortform")["allowed"])

    def test_unknown_provenance_is_recorded_as_unknown_and_blocks_release(self):
        root, manifest, summary = self.package(sidecars=(None, NASA))
        self.assertEqual(manifest["scenes"][0]["assets"][0]["provenance"]["origin"], "unknown")
        self.assertEqual(summary["status"], "REVIEW_REQUIRED")
        with fake_media():
            report = contract.evaluate_release(root, approve(root))
        self.assertIn("origin is unknown", "\n".join(report["blocking"]))

    def test_fallback_cards_are_found_and_a_card_slideshow_is_not_approvable(self):
        root, manifest, summary = self.package(
            sidecars=(CARD, CARD), files=("card0.jpg", "card1.jpg"),
            fallback={"status": "FAIL", "fallback_card_count": 2, "visual_count": 2})
        self.assertEqual(manifest["scenes"][0]["assets"][0]["provenance"]["origin"], "project_graphic")
        self.assertEqual(summary["status"], "FAIL")
        self.assertEqual(summary["qa_statuses"]["assets"], "FAIL")
        self.assertIn("card slideshow", (root / "qa" / "assets.json").read_text())

    def test_robotic_fallback_voice_is_never_silently_accepted(self):
        root, manifest, summary = self.package(narration={
            "requested_engine": "edge", "actual_engine": "espeak-ng", "language": "english",
            "fallback_reason": "All Edge TTS voices failed", "voice": "espeak-ng offline fallback"})
        self.assertTrue(manifest["narration"]["fallback_used"])
        self.assertEqual(summary["qa_statuses"]["audio"], "FAIL")
        self.assertIn("robotic fallback voice", (root / "qa" / "audio.json").read_text())

    def test_explicit_tone_or_robotic_narration_is_not_a_production_voice(self):
        for index, provider in enumerate(("tone", "silence", "espeak-ng", "espeak_ng", "mock", "edge-mock", "unknown")):
            with self.subTest(provider=provider):
                self.root = Path(self._temp.name) / f"narrator-{index}"
                self.root.mkdir()
                _, _, summary = self.package(narration={
                    "requested_engine": provider, "actual_engine": provider,
                    "language": "english", "voice": "test only"})
                self.assertEqual(summary["qa_statuses"]["audio"], "FAIL")

    def test_missing_or_error_audio_metering_cannot_be_approved(self):
        for index, status in enumerate((None, "ERROR", "unknown")):
            with self.subTest(status=status):
                self.root = Path(self._temp.name) / f"audio-{index}"
                self.root.mkdir()
                build, video = self.build()
                report = build / "audio_quality_report.json"
                if status is None:
                    report.unlink()
                else:
                    report.write_text(json.dumps({"status": status}))
                with fake_media():
                    package = create_review_package(self.script, build, video=video)
                summary = json.loads((package / "package_summary.json").read_text())
                self.assertEqual(summary["qa_statuses"]["audio"], "FAIL")
                with fake_media():
                    self.assertFalse(contract.evaluate_release(package, approve(package))["allowed"])

    def test_edge_indic_package_verifies_without_build_env(self):
        """Regression (probes 51276850971/51294274760): the pipeline sealed the
        render under TTS_ENGINE=edge (matrix-split phrases), but the separate
        packaging step runs without that env and recomputed an unsplit phrase
        count, rejecting every verified Edge Indic Short. Segmentation must
        come from the report's recorded engine."""
        self.script = {"title": "पानी क्यों उबलता है", "language": "hindi", "scenes": [
            {"say": "यह पानी telemetry data के साथ गरम होता है।", "image": "boiling water"},
            {"say": "जब धातु गरम होती है तो कण हिलते हैं।", "image": "hot metal"}]}
        with patch.dict(os.environ, {"TTS_ENGINE": "edge"}):
            build, video = self.build(narration={
                "requested_engine": "edge", "actual_engine": "edge",
                "language": "hindi", "voice": "hi-IN-MadhurNeural"})
        with patch.dict(os.environ, {"TTS_ENGINE": ""}):
            with fake_media():
                package = create_review_package(self.script, build, video=video)
        summary = json.loads((package / "package_summary.json").read_text())
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])

    def test_missing_narrator_metadata_refuses_the_package(self):
        build, video = self.build()
        with fake_media():
            existing = create_review_package(self.script, build, video=video)
        before = (existing / "package_summary.json").read_bytes()
        (build / "narration_synthesis_report.json").unlink()
        with fake_media(), self.assertRaisesRegex(ValueError, "render identity or its inputs"):
            create_review_package(self.script, build, video=video)
        # The previous, complete package survives the refused rebuild.
        self.assertEqual((existing / "package_summary.json").read_bytes(), before)

    def test_pipeline_quality_failure_or_upload_block_carries_over(self):
        for index, quality in enumerate(({"status": "FAIL", "issues": [{"message": "black frames"}]},
                                         {"status": "REVIEW", "upload_blocked": True, "upload_block_reason": "x"})):
            with self.subTest(quality=quality):
                self.root = Path(self._temp.name) / f"q{index}"
                self.root.mkdir()
                _, _, summary = self.package(quality=quality)
                self.assertEqual(summary["qa_statuses"]["technical"], "FAIL")

    def test_news_short_carries_its_sources_for_review(self):
        verification = {"status": "PASS", "method": "source-tier gate", "sources": [
            {"source_id": "N1", "title": "Headline", "publisher": "Reuters", "url": "https://reuters.com/a"},
            {"source_id": "N2", "title": "Headline 2", "publisher": "AP", "url": "https://apnews.com/b"}]}
        root, manifest, _ = self.package(mode="daily_news", verification=verification)
        self.assertEqual(manifest["mode"], "daily_news")
        self.assertEqual([item["source_id"] for item in manifest["research"]["sources"]], ["N1", "N2"])
        decisions = approve(root)
        decisions["source_reviews"][1]["decision"] = "pending"
        with fake_media("daily_news"):
            report = contract.evaluate_release(root, decisions)
        self.assertIn("research source N2", "\n".join(report["blocking"]))

    def test_missing_visual_or_captions_fail_closed(self):
        build, video = self.build()
        (build / "raw1.mp4").unlink()
        with fake_media(), self.assertRaisesRegex(FileNotFoundError, r"scene\(s\): 2"):
            create_review_package(self.script, build, video=video)
        (build / "subs.ass").write_text("")
        with fake_media(), self.assertRaisesRegex(FileNotFoundError, "captions file is missing or empty"):
            create_review_package(self.script, build, video=video)

    def test_nested_manifest_visual_is_the_exact_file_packaged(self):
        build, video = self.build(files=("visual_attempts/one/img0.jpg", "visual_attempts/two/raw1.mp4"))
        (build / "img0.jpg").write_bytes(b"stale-visual")
        with fake_media():
            package = create_review_package(self.script, build, video=video)
        self.assertEqual((package / "assets" / "scene_01.jpg").read_bytes(), b"media-0")
        self.assertEqual((package / "assets" / "scene_02.mp4").read_bytes(), b"media-1")

    def test_missing_recorded_visual_is_not_replaced_by_a_stale_basename(self):
        build, video = self.build(files=("visual_attempts/one/img0.jpg", "raw1.mp4"))
        (build / "visual_attempts/one/img0.jpg").unlink()
        (build / "img0.jpg").write_bytes(b"stale-visual")
        with fake_media(), self.assertRaisesRegex(FileNotFoundError, r"scene\(s\): 1"):
            create_review_package(self.script, build, video=video)

    def test_manifest_rejects_traversal_absolute_paths_and_escaping_symlinks(self):
        build, video = self.build()
        outside = self.root / "outside.jpg"
        outside.write_bytes(b"outside")
        link = build / "link.jpg"
        link.symlink_to(outside)
        for name in ("../outside.jpg", str(outside), "link.jpg"):
            with self.subTest(name=name):
                (build / "asset_manifest.json").write_text(json.dumps({"assets": [
                    {"scene": 1, "file": name}, {"scene": 2, "file": "raw1.mp4"}]}))
                with fake_media(), self.assertRaises(ValueError):
                    create_review_package(self.script, build, video=video)

    def test_symlinked_sidecar_is_refused_not_used_as_provenance(self):
        build, video = self.build()
        external = self.root / "external.json"
        external.write_text(json.dumps(NASA))
        sidecar = build / "img0.jpg.source.json"
        sidecar.unlink()
        sidecar.symlink_to(external)
        with fake_media(), self.assertRaisesRegex(ValueError, "symbolic link"):
            create_review_package(self.script, build, video=video)

    def test_changed_visual_or_sidecar_and_legacy_manifest_cannot_be_reviewed(self):
        for index, change in enumerate(("visual", "sidecar", "legacy", "new_sidecar")):
            with self.subTest(change=change):
                self.root = Path(self._temp.name) / f"tamper-{index}"
                self.root.mkdir()
                build, video = self.build(sidecars=(None, NASA) if change == "new_sidecar" else (NASA, NASA))
                if change == "visual":
                    (build / "img0.jpg").write_bytes(b"changed")
                elif change == "sidecar":
                    (build / "img0.jpg.source.json").write_text('{"provider":"altered"}')
                elif change == "new_sidecar":
                    (build / "img0.jpg.source.json").write_text(json.dumps(NASA))
                else:
                    manifest = json.loads((build / "asset_manifest.json").read_text())
                    manifest["assets"][0].pop("sha256")
                    (build / "asset_manifest.json").write_text(json.dumps(manifest))
                with fake_media(), self.assertRaises(ValueError):
                    create_review_package(self.script, build, video=video)

    def test_failed_exact_visual_check_keeps_previous_review_package(self):
        build, video = self.build()
        with fake_media():
            package = create_review_package(self.script, build, video=video)
        previous = (package / "production_manifest.json").read_bytes()
        (build / "img0.jpg").write_bytes(b"changed")
        with fake_media(), self.assertRaisesRegex(ValueError, "changed"):
            create_review_package(self.script, build, video=video)
        self.assertEqual((package / "production_manifest.json").read_bytes(), previous)

    def test_copy_failure_preserves_previous_package_and_removes_stage(self):
        build, video = self.build()
        with fake_media():
            package = create_review_package(self.script, build, video=video)
            previous = (package / "production_manifest.json").read_bytes()
            with patch("scripts.package_standard_short_review.packaging.copy_into", side_effect=OSError("disk failure")):
                with self.assertRaisesRegex(OSError, "disk failure"):
                    create_review_package(self.script, build, video=video)
        self.assertEqual((package / "production_manifest.json").read_bytes(), previous)
        self.assertFalse(list(package.parent.glob(f".{package.name}.staging-*")))

    def test_rebuild_cannot_race_or_erase_a_release_attempt(self):
        from scripts.release_review_package import release_package
        from tests.review_package_fixture import FakeUploader

        build, video = self.build()
        started, resume = threading.Event(), threading.Event()
        errors = []

        class BlockingUploader(FakeUploader):
            def upload(self, *args, **kwargs):
                started.set()
                if not resume.wait(10):
                    raise RuntimeError("test timed out waiting to resume")
                return super().upload(*args, **kwargs)

        with fake_media():
            root = create_review_package(self.script, build, video=video, pipeline_job_id=7)
            decisions = approve(root)
            digest = contract.read_manifest(root)["video"]["sha256"]
            before = (root / contract.MANIFEST_NAME).read_bytes()

            def release():
                try:
                    release_package(root, decisions, digest, True, uploader=BlockingUploader(),
                                    processing_wait_seconds=0)
                except BaseException as exc:
                    errors.append(exc)

            worker = threading.Thread(target=release)
            worker.start()
            try:
                self.assertTrue(started.wait(10), "release did not reach the upload")
                with self.assertRaisesRegex(ValueError, "already in progress"):
                    create_review_package(self.script, build, video=video, pipeline_job_id=7)
                self.assertEqual((root / contract.MANIFEST_NAME).read_bytes(), before)
            finally:
                resume.set()
                worker.join(10)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            intent = (root / "upload_intent.json").read_bytes()
            with self.assertRaisesRegex(ValueError, "release recovery evidence"):
                create_review_package(self.script, build, video=video, pipeline_job_id=7)
            self.assertEqual((root / "upload_intent.json").read_bytes(), intent)

    def test_output_must_not_remove_inputs_or_unrecognised_files(self):
        build, video = self.build()
        for root in (self.root, self.root / "build", build, video.parent):
            with self.subTest(root=root), self.assertRaisesRegex(ValueError, "dedicated"):
                create_review_package(self.script, build, video=video, output_dir=root)
            self.assertTrue(video.is_file())
            self.assertTrue((build / "script.json").is_file())
        other = self.root / "not-a-package"
        other.mkdir()
        (other / "important.txt").write_text("keep")
        with self.assertRaisesRegex(ValueError, "unrecognised"):
            create_review_package(self.script, build, video=video, output_dir=other)
        self.assertEqual((other / "important.txt").read_text(), "keep")

    def test_cli_and_legacy_render_dir_call(self):
        build, video = self.build()
        # stdout is captured: an "::error::" line printed by a passing test would
        # otherwise appear as a failure annotation on the Actions run.
        with fake_media(), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--build-dir", str(build), "--video", str(video)]), 0)
            self.assertEqual(main(["--build-dir", str(build), "--video", str(self.root / "none.mp4")]), 1)
        render = self.root / "render"
        render.mkdir()
        (render / "video.mp4").write_bytes(b"\0" * 4096)
        (render / "captions.ass").write_text("[Events]\n")
        with fake_media():
            package = create_review_package(self.script, build, render)
        self.assertEqual(package, (render / "shared_review_package").resolve())


if __name__ == "__main__":
    unittest.main()
