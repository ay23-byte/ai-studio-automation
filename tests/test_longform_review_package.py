"""Documentary dossier -> shared review package (schema v2)."""
import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import review_contract as contract
from scripts.package_longform_review import create_package, main
from tests.review_package_fixture import approve, fake_media


def _bind_fixture_render(build, video):
    """Simulate the producer's identity record; the media in this fixture is fake."""
    from core.visual_integrity import documentary_render_identity
    contract.write_json(build / "documentary_render_identity.json", documentary_render_identity(
        video, build / "subs.ass", build / "visual_review_report.json", build / "licenses.csv", build / "credits.txt"))


class LongformReviewPackageTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def _fixture(self, *, consistency=None, licence="CC BY 4.0", use_status="eligible_pending_human_review",
                 screening="mismatch", research=True, audio="PASS", ai_presenter=False, quality=None):
        build = self.root / "build" / "job_42"
        build.mkdir(parents=True)
        media = build / "shot.mp4"
        media.write_bytes(b"media" * 100)
        (build / "subs.ass").write_text("[Script Info]\n", encoding="utf-8")
        (build / "credits.txt").write_text("DOCUMENTARY SOURCE CREDITS\nTest credit, CC BY 4.0\n", encoding="utf-8")
        (build / "script.json").write_text(json.dumps({"title": "Test documentary", "description": "About a test."}),
                                           encoding="utf-8")
        (build / "release_metadata.json").write_text(json.dumps(
            {"title": "Test documentary", "description": "About a test.", "tags": ["history"]}), encoding="utf-8")
        (build / "visual_review_report.json").write_text(json.dumps({
            "shots": [{
                "shot_id": "shot_0001", "media_path": str(media), "media_type": "video",
                "media_build_relative": "shot.mp4", "media_sha256": contract.sha256_file(media),
                "sidecar_sha256": None,
                "narration": "A verified test narration.", "visual_prompt": "A test visual",
                "start_seconds": 0.0, "duration_seconds": 6.0, "sample_frames": [],
                "source": ({
                    "provider": "AI Studio Avatar Studio (Talking Avatar SDK)",
                    "asset_type": "ai_generated_video", "ai_generated": True,
                    "model": "AI Studio Avatar Studio 3D renderer",
                    "prompt": "3D virtual documentary presenter generated from chapter narration audio."
                } if ai_presenter else {
                    "provider": "Test Archive", "page_url": "https://example.org/item/1",
                    "title": "Item one", "creator": "A. Maker"
                }),
                "semantic_screening": {"status": screening, "match_score": 0.12, "reason": "Different subject.",
                                       "recommendation": "Replace with a scene matching the narration."},
            }],
            "semantic_screening_enabled": True, "issues": [],
        }), encoding="utf-8")
        fields = ["shot_id", "source", "url", "author", "licence", "attribution_text", "licence_url", "use_status",
                  "fallback_required"]
        with (build / "licenses.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerow({"shot_id": "shot_0001", "source": "Test Archive", "url": "https://example.org/item/1",
                             "author": "A. Maker", "licence": licence, "attribution_text": "Test credit",
                             "licence_url": "https://creativecommons.org/licenses/by/4.0/",
                             "use_status": use_status, "fallback_required": "False"})
        reports = {
            "visual_consistency_report.json": consistency or {
                "status": "PASS", "summary": {"fail_count": 0, "review_count": 0, "unavailable_count": 0}},
            "quality_report.json": quality or {"status": "PASS"},
            "narration_synthesis_report.json": {"requested_engine": "edge", "actual_engine": "edge",
                                                "voice": "test fixture", "language": "english"},
        }
        if audio:
            reports["audio_quality_report.json"] = {"status": audio}
        if research:
            reports["research_verification_report.json"] = {
                "source_count": 1, "claim_count": 1,
                "sources": [{"source_id": "S1", "title": "A paper", "publisher": "Journal",
                             "url": "https://example.org/paper", "url_valid": True, "metadata_complete": True}],
                "claims": [{"claim_id": "C1", "text": "The test happened in 1969.", "evidence": "Page 2.",
                            "valid_source_ids": ["S1"], "traceability_status": "source_linked_pending_human_review"}]}
        for name, data in reports.items():
            (build / name).write_text(json.dumps(data), encoding="utf-8")
        video = self.root / "output" / "longform_42.mp4"
        video.parent.mkdir()
        video.write_bytes(b"video" * 30000)
        _bind_fixture_render(build, video)
        return build, video

    def package(self, **kwargs):
        build, video = self._fixture(**kwargs)
        with fake_media("longform"):
            root = create_package(build, video, pipeline_job_id=42)
        return root, json.loads((root / "production_manifest.json").read_text()), \
            json.loads((root / "package_summary.json").read_text())

    def qa(self, root, name):
        return json.loads((root / "qa" / f"{name}.json").read_text())

    def test_rebuild_preserves_uncertain_upload_and_obeys_shared_lock(self):
        from core.upload_guard import review_package_lock

        build, video = self._fixture()
        with fake_media("longform"):
            root = create_package(build, video, pipeline_job_id=42)
            evidence = root / "upload_intent.json"
            evidence.write_text('{"status":"unknown"}')
            with self.assertRaisesRegex(ValueError, "release recovery evidence"):
                create_package(build, video, pipeline_job_id=42)
            self.assertEqual(evidence.read_text(), '{"status":"unknown"}')
            evidence.unlink()
            with review_package_lock(root):
                with self.assertRaisesRegex(ValueError, "already in progress"):
                    create_package(build, video, pipeline_job_id=42)
        for unsafe in (self.root, build.parent, build, video.parent):
            with self.subTest(unsafe=unsafe), self.assertRaisesRegex(ValueError, "dedicated"):
                create_package(build, video, unsafe, pipeline_job_id=42)
            self.assertTrue(video.is_file())
            self.assertTrue((build / "licenses.csv").is_file())

    def test_creates_review_required_package_without_approving_anything(self):
        root, manifest, summary = self.package()
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])
        self.assertEqual(manifest["schema_version"], 2)
        self.assertEqual(manifest["mode"], "longform")
        self.assertIn("-j42", manifest["job_id"])
        scene = manifest["scenes"][0]
        asset = scene["assets"][0]
        self.assertEqual(asset["provenance"]["origin"], "source")
        self.assertEqual(asset["provenance"]["source_url"], "https://example.org/item/1")
        self.assertEqual(asset["rights"]["status"], "unreviewed")
        self.assertEqual(asset["rights"]["license"], "CC BY 4.0")
        self.assertEqual(asset["rights"]["attribution"], "Test credit")
        self.assertEqual(scene["screening"]["status"], "mismatch")
        self.assertEqual(scene["start_seconds"], 0.0)
        self.assertEqual(manifest["research"]["claims"][0]["claim_id"], "C1")
        self.assertEqual(manifest["publish"]["title"], "Test documentary")
        for name in ("video.mp4", "captions.ass", "review_dashboard.html", "review_decisions_template.json",
                     "evidence/licenses.csv", "evidence/credits.txt"):
            self.assertTrue((root / name).is_file(), name)
        self.assertEqual(json.loads((root / "review_checklist.json").read_text())["human_review_status"], "pending")
        semantic = self.qa(root, "semantic")
        self.assertEqual(semantic["status"], "REVIEW")           # a mismatch is evidence for the human, not a pass
        self.assertEqual(semantic["screening_counts"]["mismatch"], 1)
        self.assertEqual(self.qa(root, "audio")["status"], "REVIEW")   # metering PASS never approves the audio

    def test_package_can_be_approved_and_released_only_with_claim_and_source_reviews(self):
        root, manifest, _ = self.package()
        decisions = approve(root)
        with fake_media("longform"):
            self.assertTrue(contract.evaluate_release(root, decisions, expected_mode="longform")["allowed"])
            decisions["claim_reviews"][0]["decision"] = "pending"
            report = contract.evaluate_release(root, decisions)
        self.assertFalse(report["allowed"])
        self.assertIn("claim C1", "\n".join(report["blocking"]))

    def test_inherited_documentary_gates_still_block(self):
        cases = (
            ({"consistency": {"status": "FAIL", "summary": {"fail_count": 1, "review_count": 0},
                              "shots": [{"shot_id": "shot_0001", "status": "fail", "issues": ["below 640x360"]}]}},
             "technical", "blocking defects"),
            ({"consistency": {"status": "FAIL", "summary": {"fail_count": 1, "review_count": 0},
                              "shots": [{"shot_id": "shot_0001", "status": "fail", "issues": ["underexposed"]}]}},
             "technical", "blocking defects"),
            ({"use_status": "blocked_unclear_licence"}, "assets", "licence register status 'blocked_unclear_licence'"),
            ({"research": False}, "semantic", "no research_verification_report.json"),
            ({"audio": "FAIL"}, "audio", "FAIL"),
            ({"audio": None}, "audio", "No automated audio metering report"),
        )
        for index, (kwargs, report_name, fragment) in enumerate(cases):
            with self.subTest(case=fragment):
                self.root = Path(self._temp.name) / f"case{index}"
                self.root.mkdir()
                root, _, summary = self.package(**kwargs)
                self.assertEqual(summary["status"], "FAIL")
                report = self.qa(root, report_name)
                self.assertEqual(report["status"], "FAIL")
                self.assertIn(fragment, " ".join(str(item) for item in report["details"]))
                if report_name == "technical":
                    # The failing checks are stored on their own, without the passing probe line.
                    self.assertIn(fragment, " ".join(report["failures"]))
                    self.assertFalse([item for item in report["failures"] if "audio channel" in item])


    def test_editorial_visual_defects_block_technical_release_gate(self):
        build, video = self._fixture()
        visual_path = build / "visual_review_report.json"
        visual = json.loads(visual_path.read_text(encoding="utf-8"))
        visual["editorial_audit"] = {
            "status": "FAIL",
            "issues": [{
                "level": "error", "shot": "shot_0001",
                "code": "chart_without_data",
                "message": "Chart has no structured labels and values.",
            }],
        }
        visual_path.write_text(json.dumps(visual), encoding="utf-8")
        _bind_fixture_render(build, video)
        with fake_media("longform"):
            root = create_package(build, video, pipeline_job_id=42)
        summary = json.loads((root / "package_summary.json").read_text(encoding="utf-8"))
        technical = self.qa(root, "technical")
        self.assertEqual(summary["status"], "FAIL")
        self.assertEqual(technical["status"], "FAIL")
        self.assertIn("Chart has no structured labels and values", " ".join(technical["failures"]))

    def test_quality_review_is_not_a_technical_failure_but_release_block_stays_blocking(self):
        root, _, summary = self.package(quality={
            "status": "REVIEW",
            "warnings": ["Repeated sampled frames need human inspection."],
            "upload_blocked": False,
        })
        self.assertEqual(self.qa(root, "technical")["status"], "PASS")
        self.assertEqual(self.qa(root, "assets")["status"], "REVIEW")
        self.assertEqual(summary["status"], "REVIEW_REQUIRED")

        self.root = Path(self._temp.name) / "fallback_blocked"
        self.root.mkdir()
        root, _, summary = self.package(quality={
            "status": "REVIEW",
            "warnings": ["Fallback visual share exceeds the allowed maximum."],
            "upload_blocked": True,
            "upload_block_reason": "Fallback visuals are 61.1%; maximum allowed is 35%.",
        })
        self.assertEqual(self.qa(root, "technical")["status"], "PASS")
        self.assertEqual(self.qa(root, "assets")["status"], "FAIL")
        self.assertEqual(summary["status"], "FAIL")
        self.assertIn("61.1%", " ".join(self.qa(root, "assets")["details"]))

    def test_visual_review_metrics_do_not_fail_technical_qa(self):
        root, _, summary = self.package(consistency={
            "status": "REVIEW",
            "summary": {"fail_count": 0, "review_count": 2, "unavailable_count": 1},
            "shots": [
                {"shot_id": "shot_0001", "status": "review", "issues": ["soft focus"]},
                {"shot_id": "shot_0002", "status": "unavailable", "issues": ["No readable sample frames."]},
            ],
        })
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])
        self.assertEqual(self.qa(root, "technical")["status"], "PASS")
        semantic = self.qa(root, "semantic")
        self.assertEqual(semantic["status"], "REVIEW")
        self.assertEqual(semantic["visual_review_count"], 2)
        self.assertEqual(semantic["visual_unavailable_count"], 1)
        self.assertIn("soft focus", " ".join(semantic["details"]))

    def test_declared_ai_presenter_is_review_required_not_unknown_source_failure(self):
        root, manifest, summary = self.package(
            ai_presenter=True, licence="", use_status="ai_reconstruction_disclosure_and_terms_review"
        )
        self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])
        asset = manifest["scenes"][0]["assets"][0]
        self.assertEqual(asset["provenance"]["origin"], "ai_generated")
        self.assertIn("virtual documentary presenter", asset["provenance"]["prompt"])
        assets_qa = self.qa(root, "assets")
        self.assertEqual(assets_qa["status"], "REVIEW")
        self.assertIn("AI-generated presenter", " ".join(assets_qa["details"]))

    def test_unaccepted_licence_keeps_the_package_unreleasable(self):
        root, _, summary = self.package(licence="All rights reserved")
        self.assertEqual(summary["status"], "REVIEW_REQUIRED")
        with fake_media("longform"):
            report = contract.evaluate_release(root, approve(root))
        self.assertFalse(report["allowed"])
        self.assertIn("is unclear or not accepted", "\n".join(report["blocking"]))

    def test_changed_media_or_provenance_and_unhashed_legacy_dossier_are_refused(self):
        for index, change in enumerate(("media", "new_sidecar", "changed_sidecar", "missing_sidecar", "legacy")):
            with self.subTest(change=change):
                self.root = Path(self._temp.name) / f"tamper-{index}"
                self.root.mkdir()
                build, video = self._fixture()
                media, report_path = build / "shot.mp4", build / "visual_review_report.json"
                sidecar = Path(str(media) + ".source.json")
                report = json.loads(report_path.read_text())
                if change in {"changed_sidecar", "missing_sidecar"}:
                    sidecar.write_text('{"provider":"original"}')
                    report["shots"][0]["sidecar_sha256"] = contract.sha256_file(sidecar)
                    report_path.write_text(json.dumps(report))
                    _bind_fixture_render(build, video)
                with fake_media("longform"):
                    package = create_package(build, video, pipeline_job_id=42)
                previous = (package / "production_manifest.json").read_bytes()
                if change == "media":
                    media.write_bytes(b"changed")
                elif change in {"new_sidecar", "changed_sidecar"}:
                    sidecar.write_text('{"provider":"changed"}')
                elif change == "missing_sidecar":
                    sidecar.unlink()
                else:
                    report["shots"][0].pop("media_sha256")
                    report_path.write_text(json.dumps(report))
                with fake_media("longform"), self.assertRaises(ValueError):
                    create_package(build, video, pipeline_job_id=42)
                self.assertEqual((package / "production_manifest.json").read_bytes(), previous)

    def test_changed_render_dossier_captions_rights_or_missing_identity_are_refused(self):
        for index, change in enumerate(("video", "captions", "dossier", "licences", "credits", "missing", "interrupted")):
            with self.subTest(change=change):
                self.root = Path(self._temp.name) / f"identity-{index}"
                self.root.mkdir()
                build, video = self._fixture()
                with fake_media("longform"):
                    package = create_package(build, video, pipeline_job_id=42)
                previous = (package / "production_manifest.json").read_bytes()
                targets = {"video": video, "captions": build / "subs.ass",
                           "dossier": build / "visual_review_report.json", "licences": build / "licenses.csv",
                           "credits": build / "credits.txt"}
                if change in targets:
                    with targets[change].open("ab") as handle:
                        handle.write(b" ")
                elif change == "missing":
                    (build / "documentary_render_identity.json").unlink()
                else:
                    contract.write_json(build / "documentary_render_identity.json",
                                        {"schema_version": 1, "status": "rendering"})
                with fake_media("longform"), self.assertRaises(ValueError):
                    create_package(build, video, pipeline_job_id=42)
                self.assertEqual((package / "production_manifest.json").read_bytes(), previous)

    def test_copy_failure_preserves_the_existing_review_package(self):
        build, video = self._fixture()
        with fake_media("longform"):
            package = create_package(build, video, pipeline_job_id=42)
            previous = (package / "production_manifest.json").read_bytes()
            with patch("scripts.package_longform_review.packaging.copy_into", side_effect=OSError("disk failure")):
                with self.assertRaisesRegex(OSError, "disk failure"):
                    create_package(build, video, pipeline_job_id=42)
        self.assertEqual((package / "production_manifest.json").read_bytes(), previous)
        self.assertFalse(list(package.parent.glob(f".{package.name}.staging-*")))

    def test_traversal_unsafe_shot_id_and_tampered_preview_are_rejected(self):
        for index, change in enumerate(("traversal", "unsafe_id", "preview")):
            with self.subTest(change=change):
                self.root = Path(self._temp.name) / f"boundary-{index}"
                self.root.mkdir()
                build, video = self._fixture()
                report_path = build / "visual_review_report.json"
                report = json.loads(report_path.read_text())
                shot = report["shots"][0]
                if change == "traversal":
                    shot["media_build_relative"] = "../../outside.mp4"
                elif change == "unsafe_id":
                    shot["shot_id"] = "../../escape"
                else:
                    frame = build / "frame.jpg"
                    frame.write_bytes(b"original-frame")
                    shot["sample_frames"] = [str(frame)]
                    shot["sample_frame_sha256"] = {str(frame.resolve()): contract.sha256_file(frame)}
                    frame.write_bytes(b"changed-frame!")
                report_path.write_text(json.dumps(report))
                with fake_media("longform"), self.assertRaises(ValueError):
                    create_package(build, video, pipeline_job_id=42)

    def test_missing_visual_media_fails_closed(self):
        build, video = self._fixture()
        report = json.loads((build / "visual_review_report.json").read_text())
        report["shots"][0]["media_path"] = str(build / "missing.mp4")
        report["shots"][0]["media_build_relative"] = "missing.mp4"
        (build / "visual_review_report.json").write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(FileNotFoundError, "media for shot_0001"):
            create_package(build, video)

    def test_cli_exit_codes_distinguish_review_from_unapprovable(self):
        build, video = self._fixture()
        # stdout is captured: an "::error::" line printed by a passing test would
        # otherwise appear as a failure annotation on the Actions run.
        with fake_media("longform"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--build-dir", str(build), "--video", str(video)]), 0)
            (build / "quality_report.json").write_text(json.dumps({"status": "FAIL"}))
            self.assertEqual(main(["--build-dir", str(build), "--video", str(video)]), 2)
            self.assertEqual(main(["--build-dir", str(build / "nope"), "--video", str(video)]), 1)


if __name__ == "__main__":
    unittest.main()
