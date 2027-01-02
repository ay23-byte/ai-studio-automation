"""Reviewed daily-news render -> shared review package (schema v2)."""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import review_contract as contract
from scripts.package_daily_news_review import create_package, main
from tests.review_package_fixture import approve, fake_media

SIDECAR = {"provider": "Wikimedia Commons", "page_url": "https://commons.wikimedia.org/wiki/File:Dam.jpg",
           "title": "Dam", "creator": "A. Photographer", "licence": "CC BY-SA 4.0",
           "licence_url": "https://creativecommons.org/licenses/by-sa/4.0/",
           "attribution_text": "A. Photographer, CC BY-SA 4.0"}


class DailyNewsPackageTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def fixture(self, *, qa_status="PASS", advanced=None, sidecar=True, scene_count=2):
        assets = self.root / "assets"
        render = self.root / "rendered"
        assets.mkdir()
        (render / "qa" / "advanced_qa").mkdir(parents=True)
        scenes = []
        for index in range(scene_count):
            asset = assets / f"scene{index}.jpg"
            asset.write_bytes(b"jpeg-%d" % index)
            if sidecar:
                Path(str(asset) + ".source.json").write_text(json.dumps(SIDECAR))
            scenes.append({"say": f"Sentence {index}.", "caption": f"Caption {index}", "image": "A dam",
                           "asset_path": str(asset), "asset_type": "image",
                           "source_ids": ["S1"], "ai_disclosure": False})
        script = self.root / "approved_script.json"
        script.write_text(json.dumps({
            "title": "New dam opens", "language": "english", "scenes": scenes,
            "sources": [{"source_id": "S1", "title": "Dam opens", "publisher": "Reuters",
                         "url": "https://www.reuters.com/world/dam-opens", "tier": 1},
                        {"source_id": "S2", "title": "Ministry note", "publisher": "PIB",
                         "url": "https://pib.gov.in/release/1", "tier": 1}]}))
        (render / "review_short.mp4").write_bytes(b"\0" * 4096)
        (render / "captions.ass").write_text("[Events]\n")
        (render / "voice.wav").write_bytes(b"fake concatenated narration")
        (render / "credits.txt").write_text("Credits\n")
        (render / "licenses.csv").write_text("source,licence\nTest,CC BY-SA 4.0\n")
        from core.news_short_evidence import (NEWS_FPS, NEWS_SCENE_GAP, NEWS_TIMELINE_VERSION,
                                              scene_narration_identity, visual_frame_spans)
        spans = visual_frame_spans([4.0] * scene_count)
        narration_scenes, segments, shots = [], [], []
        for index, scene in enumerate(scenes):
            asset = Path(scene["asset_path"])
            folder = render / "build" / f"voice_{index:02d}"
            folder.mkdir(parents=True)
            audio = folder / "voice.wav"
            audio.write_bytes(b"fake audio: fixture only" * 64)
            report_path = folder / "narration_synthesis_report.json"
            report_path.write_text(json.dumps({
                "requested_engine": "edge", "actual_engine": "edge", "voice": "fixture, not speech",
                "language": "english", "audio_sha256": contract.sha256_file(audio),
                "text_sha256": hashlib.sha256(scene["say"].encode()).hexdigest(),
                "signal_screen": {"version": 1, "phrase_count": 1,
                                  "minimum_phrase_non_silent_seconds": 3.5, "assembled_non_silent_seconds": 3.5},
                "assembled_duration_seconds": 4.0}))
            identity, _ = scene_narration_identity(audio, report_path, scene["say"])
            narration_scenes.append({"scene": index + 1, **identity})
            source = Path(str(asset) + ".source.json")
            segments.append({"shot": index + 1, "asset_type": "image", "asset_path": str(asset),
                             "source_sha256": contract.sha256_file(asset),
                             "sidecar_sha256": contract.sha256_file(source) if source.is_file() else None,
                             "duration_seconds": 4.0, "start_frame": spans[index][0],
                             "frame_count": spans[index][1], "renderer": "ffmpeg_media_asset"})
            shots.append({"shot_id": f"shot_{index + 1:02d}", "narration": scene["say"],
                          "visual_type": scene["asset_type"], "caption": scene["caption"],
                          "source_ids": scene["source_ids"], "ai_disclosure": False,
                          "start_seconds": (4.0 + NEWS_SCENE_GAP) * index, "duration_seconds": 4.0})
        manifest = {"shots": shots, "narration_scenes": narration_scenes,
                    "visual_renderer": {"renderer": "ffmpeg_media_asset_timeline", "segments": segments,
                                        "timeline_version": NEWS_TIMELINE_VERSION, "frames_per_second": NEWS_FPS,
                                        "total_frames": sum(count for _, count in spans),
                                        "actual_assets_rendered": len(segments)},
                    "script_sha256": contract.sha256_file(script),
                    "video_sha256": contract.sha256_file(render / "review_short.mp4"),
                    "captions_sha256": contract.sha256_file(render / "captions.ass"),
                    "voice_mix_sha256": contract.sha256_file(render / "voice.wav"),
                    "licence_sha256": contract.sha256_file(render / "licenses.csv"),
                    "credits_sha256": contract.sha256_file(render / "credits.txt")}
        manifest_path = render / "production_manifest.json"
        manifest_path.write_text(json.dumps(manifest))
        qa_identity = {"video_sha256": manifest["video_sha256"],
                       "renderer_manifest_sha256": contract.sha256_file(manifest_path)}
        reports = {"semantic_qa_report": {"status": "REVIEW"}, "audio_quality_report": {"status": "PASS"},
                   "caption_qa_report": {"status": "PASS"}, "scene_asset_provenance_report": {"status": "PASS"}}
        reports.update(advanced or {})
        for name, data in reports.items():
            if data is not None:
                (render / "qa" / "advanced_qa" / f"{name}.json").write_text(json.dumps({**data, **qa_identity}))
        qa = render / "qa" / "technical.json"
        qa.write_text(json.dumps({"status": qa_status, "errors": ["loudness out of range"] if qa_status == "FAIL" else [],
                                  **qa_identity}))
        return script, render, qa

    def package(self, **kwargs):
        script, render, qa = self.fixture(**kwargs)
        with fake_media("daily_news"):
            root = create_package(script, render, qa, self.root / "review_package")
        return root, json.loads((root / "production_manifest.json").read_text()), \
            json.loads((root / "package_summary.json").read_text())

    def rebind_fixture_qa(self, render):
        """Simulate fresh QA after the fake producer changes its manifest."""
        manifest = render / "production_manifest.json"
        identity = {"video_sha256": contract.sha256_file(render / "review_short.mp4"),
                    "renderer_manifest_sha256": contract.sha256_file(manifest)}
        for report in [render / "qa" / "technical.json", *(render / "qa" / "advanced_qa").glob("*.json")]:
            data = json.loads(report.read_text())
            report.write_text(json.dumps({**data, **identity}))

    def set_fixture_narrator(self, render, provider, index=0):
        report_path = render / "build" / f"voice_{index:02d}" / "narration_synthesis_report.json"
        report = json.loads(report_path.read_text())
        report["actual_engine"] = provider
        report_path.write_text(json.dumps(report))
        manifest_path = render / "production_manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["narration_scenes"][index]["report_sha256"] = contract.sha256_file(report_path)
        manifest_path.write_text(json.dumps(manifest))
        self.rebind_fixture_qa(render)

    def test_rebuild_preserves_recovery_evidence_and_respects_release_lock(self):
        from core.upload_guard import review_package_lock

        script, render, qa = self.fixture()
        with fake_media("daily_news"):
            root = create_package(script, render, qa, self.root / "review_package")
            manifest = (root / contract.MANIFEST_NAME).read_bytes()
            for name in ("upload_intent.json", ".private-release.lock", "release_report.json",
                         "release_report.md", "youtube-upload-result.json"):
                with self.subTest(name=name):
                    evidence = root / name
                    evidence.write_text("earlier release evidence")
                    with self.assertRaisesRegex(ValueError, "release recovery evidence"):
                        create_package(script, render, qa, root)
                    self.assertEqual(evidence.read_text(), "earlier release evidence")
                    self.assertEqual((root / contract.MANIFEST_NAME).read_bytes(), manifest)
                    evidence.unlink()
            with review_package_lock(root):
                with self.assertRaisesRegex(ValueError, "already in progress"):
                    create_package(script, render, qa, root)

    def test_output_cannot_be_an_ancestor_of_the_script_or_qa(self):
        script, render, qa = self.fixture()
        for root in (self.root, render, script.parent):
            with self.subTest(root=root), self.assertRaisesRegex(ValueError, "dedicated"):
                create_package(script, render, qa, root)
            self.assertTrue(script.is_file())
            self.assertTrue(qa.is_file())

    def test_reviewed_news_render_becomes_a_reviewable_package(self):
        root, manifest, summary = self.package()
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])
        self.assertEqual((manifest["schema_version"], manifest["mode"]), (2, "daily_news"))
        self.assertEqual([item["source_id"] for item in manifest["research"]["sources"]], ["S1", "S2"])
        scene = manifest["scenes"][0]
        self.assertEqual(scene["source_ids"], ["S1"])
        self.assertEqual(scene["assets"][0]["provenance"]["origin"], "source")
        self.assertEqual(scene["assets"][0]["rights"]["license"], "CC BY-SA 4.0")
        self.assertEqual(scene["assets"][0]["rights"]["status"], "unreviewed")
        self.assertEqual(manifest["narration"]["provider"], "edge")
        self.assertEqual(len(manifest["narration"]["scene_reports"]), 2)
        self.assertEqual(manifest["narration"]["scene_reports"][0]["report_sha256"],
                         contract.sha256_file(root / "evidence/narration/scene_01.json"))
        for name in ("video.mp4", "captions.ass", "review_dashboard.html", "review_decisions_template.json",
                     "evidence/approved_script.json", "evidence/technical_qa.json", "evidence/credits.txt",
                     "evidence/narration/scene_01.json"):
            self.assertTrue((root / name).is_file(), name)
        self.assertEqual(contract.find_packages(self.root), [root])
        from scripts.production_acceptance import collect_case_evidence
        bundle = self.root / "acceptance"
        collect_case_evidence("NW-30-HI", bundle, [root], measured_seconds=28, git_sha="a"*40)
        visual = json.loads((bundle / "evidence/visual_asset_manifest.json").read_text())
        self.assertEqual(visual["video_sha256"], manifest["video"]["sha256"])
        self.assertEqual(len(visual["assets"]), len(manifest["scenes"]))
        for row in visual["assets"]:
            self.assertEqual(row["sha256"], contract.sha256_file(root / row["file"]))
            self.assertEqual(row["rights"]["status"], "unreviewed")
        decisions = approve(root)
        with fake_media("daily_news"):
            self.assertTrue(contract.evaluate_release(root, decisions, expected_mode="daily_news")["allowed"])
            self.assertFalse(contract.evaluate_release(root, decisions, expected_mode="shortform")["allowed"])

    def test_automated_passes_are_not_upgraded_into_approval(self):
        root, _, summary = self.package()
        # every report a human can resolve stays REVIEW even when the tool said PASS
        for name in ("semantic", "audio", "captions", "assets"):
            self.assertIn(summary["qa_statuses"][name], {"REVIEW"}, name)
        self.assertEqual(summary["qa_statuses"]["technical"], "PASS")

    def test_failed_or_missing_checks_make_the_package_unapprovable(self):
        cases = (({"qa_status": "FAIL"}, "technical"),
                 ({"advanced": {"audio_quality_report": {"status": "FAIL"}}}, "audio"),
                 ({"advanced": {"audio_quality_report": None}}, "audio"),
                 ({"advanced": {"scene_asset_provenance_report": {"status": "FAIL"}}}, "assets"))
        for index, (kwargs, report) in enumerate(cases):
            with self.subTest(kwargs=kwargs):
                self.root = Path(self._temp.name) / f"case{index}"
                self.root.mkdir()
                _, _, summary = self.package(**kwargs)
                self.assertEqual(summary["status"], "FAIL")
                self.assertEqual(summary["qa_statuses"][report], "FAIL")

    def test_a_provider_that_refuses_the_runner_is_captured_in_the_package(self):
        # Pixabay answers HTTP 403 to CI runners, so the build's own provider record is
        # captured into the manifest (see docs/LICENCE_EVIDENCE_POLICY.md).
        pixabay = {"provider": "Pixabay", "asset_type": "stock_image",
                   "page_url": "https://pixabay.com/photos/engineer-broadcast-4922416/",
                   "licence": "Pixabay Content License",
                   "licence_url": "https://pixabay.com/service/license-summary/",
                   "creator": "ann", "date_accessed": "2026-12-07",
                   "attribution_text": "Engineer by ann — Pixabay Content License"}
        from core import licence_evidence
        with patch.object(sys.modules[__name__], "SIDECAR", pixabay):
            _, manifest, _ = self.package()
        for scene in manifest["scenes"]:
            for asset in scene["assets"]:
                record = asset["rights"].get("captured_evidence")
                self.assertIsNotNone(record, "the build must capture the provider record")
                self.assertTrue(licence_evidence.verify(record, url=asset["provenance"]["source_url"])[0])

    def test_advisory_checks_that_did_not_run_need_a_human_but_do_not_block(self):
        _, _, summary = self.package(advanced={"semantic_qa_report": {"status": "NOT_RUN"},
                                               "caption_qa_report": None})
        self.assertEqual(summary["status"], "REVIEW_REQUIRED")
        self.assertEqual(summary["qa_statuses"]["semantic"], "REVIEW")
        self.assertEqual(summary["qa_statuses"]["captions"], "REVIEW")

    def test_only_bound_complete_caption_evidence_counts_for_automatic_review(self):
        root, manifest, _ = self.package(advanced={"caption_qa_report": {
            "status": "PASS", "caption_text_and_timing_verified": True, "caption_count": 2, "scene_count": 2,
        }})
        source = manifest["source"]
        with fake_media("daily_news"):
            result = contract.evaluate_release(root, automated=True, expected_mode="daily_news",
                                               expected_run_id=source.get("workflow_run_id"),
                                               expected_commit=source.get("commit"))
        self.assertIn("captions", result["automated_qa_passes"])
        self.assertFalse(result["allowed"])
        self.assertEqual(result["qa_statuses"]["captions"], "REVIEW")
        (root / "evidence/renderer_manifest.json").write_text("{}")
        with fake_media("daily_news"):
            changed = contract.evaluate_release(root, automated=True)
        self.assertNotIn("captions", changed["automated_qa_passes"])

    def test_robotic_mock_and_unrecognised_scene_engines_cannot_be_approved(self):
        for index, provider in enumerate(("espeak-ng", "tone", "silence", "mock", "edge-mock", "espeak_ng", "")):
            with self.subTest(provider=provider):
                self.root = Path(self._temp.name) / f"voice-{index}"
                self.root.mkdir()
                script, render, qa = self.fixture()
                # Simulated producer evidence: the second scene is the bad one.
                self.set_fixture_narrator(render, provider, index=1)
                with fake_media("daily_news"):
                    root = create_package(script, render, qa, self.root / "review_package")
                    summary = json.loads((root / "package_summary.json").read_text())
                    self.assertEqual(summary["qa_statuses"]["audio"], "FAIL")
                    self.assertFalse(contract.evaluate_release(root, approve(root))["allowed"])
                self.assertIn("Scene 2", (root / "qa" / "audio.json").read_text())

    def test_changed_or_unverified_render_evidence_cannot_replace_existing_package(self):
        cases = ("asset", "sidecar", "missing_sidecar", "legacy_visual", "wrong_visual_path",
                 "legacy_timing", "timeline_frames", "timeline_start", "timeline_duration",
                 "scene_audio", "report", "missing_report", "legacy_voice", "script", "video", "captions",
                 "mix", "licence", "credits")
        for index, change in enumerate(cases):
            with self.subTest(change=change):
                self.root = Path(self._temp.name) / f"tamper-{index}"
                self.root.mkdir()
                script, render, qa = self.fixture()
                with fake_media("daily_news"):
                    package = create_package(script, render, qa, self.root / "review_package")
                previous = (package / "production_manifest.json").read_bytes()
                asset = self.root / "assets" / "scene0.jpg"
                sidecar = Path(str(asset) + ".source.json")
                report = render / "build" / "voice_00" / "narration_synthesis_report.json"
                manifest_path = render / "production_manifest.json"
                if change == "asset":
                    asset.write_bytes(b"jpeg-X")  # same size as the rendered source
                elif change == "sidecar":
                    sidecar.write_text(sidecar.read_text().replace("Wikimedia Commons", "Different Archive"))
                elif change == "missing_sidecar":
                    sidecar.unlink()
                elif change in {"legacy_visual", "wrong_visual_path", "legacy_voice", "legacy_timing",
                                "timeline_frames", "timeline_start", "timeline_duration"}:
                    data = json.loads(manifest_path.read_text())
                    if change == "legacy_visual":
                        data["visual_renderer"]["segments"][0].pop("sidecar_sha256")
                    elif change == "legacy_voice":
                        data.pop("narration_scenes")
                    elif change == "legacy_timing":
                        data["visual_renderer"].pop("timeline_version")
                    elif change == "timeline_frames":
                        data["visual_renderer"]["segments"][0]["frame_count"] -= 1
                    elif change == "timeline_start":
                        data["shots"][1]["start_seconds"] -= 0.25
                    elif change == "timeline_duration":
                        data["shots"][0]["duration_seconds"] -= 0.1
                    else:
                        other = self.root / "assets" / "identical.jpg"
                        other.write_bytes(asset.read_bytes())
                        data["visual_renderer"]["segments"][0]["asset_path"] = str(other)
                    manifest_path.write_text(json.dumps(data))
                elif change == "scene_audio":
                    (report.parent / "voice.wav").write_bytes(b"changed audio")
                elif change == "report":
                    data = json.loads(report.read_text())
                    data["actual_engine"] = "tone"
                    report.write_text(json.dumps(data))
                elif change == "missing_report":
                    report.unlink()
                else:
                    paths = {"script": script, "video": render / "review_short.mp4",
                             "captions": render / "captions.ass", "mix": render / "voice.wav",
                             "licence": render / "licenses.csv", "credits": render / "credits.txt"}
                    with paths[change].open("ab") as handle:
                        handle.write(b"changed")
                with fake_media("daily_news"), self.assertRaises((ValueError, OSError)):
                    create_package(script, render, qa, package)
                self.assertEqual((package / "production_manifest.json").read_bytes(), previous)

    def test_stale_or_unbound_qa_is_not_a_passing_audio_or_technical_check(self):
        for index, change in enumerate(("technical", "audio", "missing_hash", "not_run")):
            with self.subTest(change=change):
                self.root = Path(self._temp.name) / f"stale-qa-{index}"
                self.root.mkdir()
                script, render, qa = self.fixture()
                report = qa if change == "technical" else render / "qa" / "advanced_qa" / "audio_quality_report.json"
                data = json.loads(report.read_text())
                if change == "missing_hash":
                    data.pop("video_sha256")
                elif change == "not_run":
                    data["status"] = "NOT_RUN"
                else:
                    data["video_sha256"] = "a" * 64
                report.write_text(json.dumps(data))
                with fake_media("daily_news"):
                    root = create_package(script, render, qa, self.root / "review_package")
                summary = json.loads((root / "package_summary.json").read_text())
                self.assertEqual(summary["status"], "FAIL")
                self.assertEqual(summary["qa_statuses"]["technical" if change == "technical" else "audio"], "FAIL")

    def test_avatar_composite_updates_video_identity_and_requires_new_qa(self):
        from core.news_short_avatar import add_3d_presenter
        from core.news_short_evidence import verify_news_render_outputs
        script, render, qa = self.fixture(scene_count=4)
        original_hash = contract.sha256_file(render / "review_short.mp4")

        def fake_runner(command, *, cwd, env=None):
            if command[0] == "node":
                clips = Path(env["AVATAR_OUTPUT_DIR"])
                for index in range(1, 5):
                    (clips / f"presenter_section_{index:02d}.mp4").write_bytes(b"fixture clip" * 1000)
            else:
                Path(command[-1]).write_bytes(b"fixture composite" * 8000)

        def fake_probe(command, **_kwargs):
            return "video\naudio\n" if "stream=codec_type" in command else "4.0"

        manifest_before = (render / "production_manifest.json").read_bytes()
        with patch("core.news_short_avatar._run", side_effect=fake_runner), \
                patch("core.news_short_avatar.subprocess.check_output", side_effect=fake_probe), \
                patch("core.news_short_production._assert_video_frames", side_effect=[None, RuntimeError("wrong timing")]):
            with self.assertRaisesRegex(RuntimeError, "wrong timing"):
                add_3d_presenter(render)
        self.assertEqual(contract.sha256_file(render / "review_short.mp4"), original_hash)
        self.assertEqual((render / "production_manifest.json").read_bytes(), manifest_before)
        self.assertFalse((render / "review_short_3d_tmp.mp4").exists())
        with patch("core.news_short_avatar._run", side_effect=fake_runner), \
                patch("core.news_short_avatar.subprocess.check_output", side_effect=fake_probe), \
                patch("core.news_short_production._assert_video_frames") as verify_frames:
            result = add_3d_presenter(render)
        self.assertEqual(verify_frames.call_count, 2)
        self.assertEqual(result["presenter_clips"], 4)
        manifest = json.loads((render / "production_manifest.json").read_text())
        self.assertNotEqual(manifest["video_sha256"], original_hash)
        self.assertEqual(manifest["video_sha256"], contract.sha256_file(render / "review_short.mp4"))
        verify_news_render_outputs(manifest, render)
        with fake_media("daily_news"):
            package = create_package(script, render, qa, self.root / "review_package")
            stale = json.loads((package / "package_summary.json").read_text())
            self.assertEqual(stale["qa_statuses"]["technical"], "FAIL")
            self.rebind_fixture_qa(render)  # simulated post-composite QA, not a real visual inspection
            package = create_package(script, render, qa, package)
        summary = json.loads((package / "package_summary.json").read_text())
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])
        packaged = json.loads((package / "production_manifest.json").read_text())
        self.assertEqual(packaged["presenter"]["mode"], "required_3d_talking_avatar_picture_in_picture")

    def test_copy_failure_preserves_the_existing_review_package(self):
        script, render, qa = self.fixture()
        with fake_media("daily_news"):
            package = create_package(script, render, qa, self.root / "review_package")
            previous = (package / "production_manifest.json").read_bytes()
            with patch("scripts.package_daily_news_review.packaging.copy_into", side_effect=OSError("disk failure")):
                with self.assertRaisesRegex(OSError, "disk failure"):
                    create_package(script, render, qa, package)
        self.assertEqual((package / "production_manifest.json").read_bytes(), previous)
        self.assertFalse(list(package.parent.glob(f".{package.name}.staging-*")))

    def test_missing_provenance_or_mismatched_render_fails_closed(self):
        script, render, qa = self.fixture(sidecar=False)
        with fake_media("daily_news"), self.assertRaisesRegex(FileNotFoundError, "provenance sidecar is missing"):
            create_package(script, render, qa, self.root / "review_package")
        (render / "production_manifest.json").write_text(json.dumps({"shots": [{"shot_id": "only-one"}]}))
        with fake_media("daily_news"), self.assertRaisesRegex(ValueError, "shot count does not match"):
            create_package(script, render, qa, self.root / "review_package")
        with self.assertRaisesRegex(ValueError, "dedicated package directory"):
            create_package(script, render, qa, render)

    def test_cli_exit_codes(self):
        script, render, qa = self.fixture()
        args = ["--script", str(script), "--render-dir", str(render), "--qa-report", str(qa),
                "--output-dir", str(self.root / "review_package")]
        with fake_media("daily_news"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(args), 0)
            report = json.loads(qa.read_text())
            qa.write_text(json.dumps({**report, "status": "FAIL", "errors": ["black video"]}))
            self.assertEqual(main(args), 2)
            (render / "review_short.mp4").unlink()
            self.assertEqual(main(args), 1)


if __name__ == "__main__":
    unittest.main()
