"""V2 creates a review package and resumes the same render without re-rendering."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from filelock import FileLock
from core import review_contract as contract
from scripts.apply_review_decisions import apply_decisions
from src.production_v2.config import V2Config
from src.production_v2.licenses import AssetRecord
from src.production_v2.models import Claim, QualityReport, ResearchDossier, Scene, Script, Source, VisualSpec
from src.production_v2.review import CHECKS, MODE, create_review_package, resume_private
from src.production_v2.visuals import VisualAsset
from tests.review_package_fixture import approve, fake_media
from tests.test_v2_publishing import FakeUploader


class V2ReviewHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        self.config = V2Config.from_env({"PV2_OUTPUT_DIR": str(self.output), "PV2_UPLOAD": "1"})
        self.run = self.output / "run-123"
        self.run.mkdir()
        (self.run / "final.mp4").write_bytes(b"\0" * 4096)
        (self.run / "subs.ass").write_text("[Script Info]\n[Events]\n")
        self.quality = QualityReport(**{name: "PASS" for name in QualityReport.FIELD_NAMES},
                                     evidence={"checks": {name: "PASS" for name in CHECKS}})
        self.metadata = {"title": "Test title", "description": "Test description", "tags": ["physics"],
                         "category_id": "27", "contains_synthetic": None}
        self.setup_content("physics_short")

    def setup_content(self, content_type):
        self.content_type = content_type
        self.scenes = [Scene("scene_a", "The reviewed narration.", VisualSpec("Recorded visual", duration=6.0)),
                       Scene("scene_b", "Another reviewed narration.", VisualSpec("Next visual", duration=6.0))]
        self.script = Script(content_type, "Test title", "Question", "Hook", self.scenes, "Takeaway")
        self.dossier = ResearchDossier("Test title", content_type, "Thesis", demo_mode=False,
                                      sources=[Source("S1", "Source", "Publisher", "https://example.org/source",
                                                      "2026-12-01", reliability="primary",
                                                      retrieved_at="2026-12-02",
                                                      licensing="publisher terms",
                                                      evidence_passage="Reviewed source passage")],
                                      claims=[Claim("C1", "A sourced claim.", status="established",
                                                    source_ids=["S1"], evidence="Source passage")])
        self.visuals = []
        for number, scene in enumerate(self.scenes):
            path = self.run / f"visual_{number}.png"
            path.write_bytes(f"image-{number}".encode())
            record = AssetRecord(scene.id, "generated-locally://v2", "Studio renderer", "project graphic",
                                 sha256=hashlib.sha256(path.read_bytes()).hexdigest(), synthetic=True,
                                 used_in=scene.id)
            self.visuals.append(VisualAsset(scene.id, path, "diagram", scene.visual.description, record))

    def create(self, narrator="edge-tts-free"):
        return create_review_package(self.run, content_type=self.content_type, script=self.script,
                                     dossier=self.dossier, visuals=self.visuals, quality=self.quality,
                                     metadata=self.metadata, narrator=narrator)

    def test_all_modes_create_a_review_package_then_resume_the_exact_render(self):
        for content_type in MODE:
            with self.subTest(content_type=content_type), tempfile.TemporaryDirectory() as temp:
                self.output = Path(temp)
                self.config.output_dir = self.output
                self.run = self.output / "unique-run"
                self.run.mkdir()
                (self.run / "final.mp4").write_bytes(b"\0" * 4096)
                (self.run / "subs.ass").write_text("[Script Info]\n[Events]\n")
                self.setup_content(content_type)
                uploader = FakeUploader()
                with fake_media(MODE[content_type]):
                    summary = self.create()
                    self.assertEqual(summary["status"], "REVIEW_REQUIRED", summary["errors"])
                    package = Path(summary["package_dir"])
                    manifest = contract.read_manifest(package)
                    self.assertEqual(manifest["source"]["pipeline_job_id"], self.run.name)
                    self.assertEqual(manifest["scenes"][1]["start_seconds"], 6.0)
                    self.assertIsNone(manifest["publish"]["contains_synthetic"])
                    self.assertIn("Not specified; review disclosure in YouTube Studio",
                                  (package / "review_dashboard.html").read_text())
                    self.assertTrue(manifest["scenes"][0]["assets"][0]["provenance"]["recorded_synthetic"])
                    self.assertEqual(resume_private(self.run, self.config, uploader=uploader).state, "REVIEW_REQUIRED")
                    self.assertEqual(uploader.calls, 0)
                    decisions = self.output / "review.json"
                    decisions.write_text(json.dumps(approve(package)))
                    apply_decisions(package, decisions)
                    original = (self.run / "final.mp4").read_bytes()
                    result = resume_private(self.run, self.config, uploader=uploader)
                    self.assertEqual(result.state, "UPLOADED_PRIVATE", result.error)
                    self.assertEqual(result.video_id, "VIDEO123")
                    self.assertEqual((self.run / "final.mp4").read_bytes(), original)
                    self.assertEqual(uploader.calls, 1)
                    retry = resume_private(self.run, self.config, uploader=uploader)
                    self.assertEqual(retry.state, "UPLOADED_PRIVATE", retry.error)
                    self.assertTrue(retry.reused_existing_upload)
                    self.assertEqual(uploader.calls, 1)

    def test_missing_stale_wrong_run_and_changed_file_are_blocked(self):
        with fake_media("shortform"):
            package = Path(self.create()["package_dir"])
            decisions = approve(package)
            decisions_path = package / contract.DECISIONS_NAME
            uploader = FakeUploader()
            self.assertEqual(resume_private(self.run, self.config, uploader=uploader).state, "REVIEW_REQUIRED")
            decisions_path.write_text(json.dumps({**decisions, "video_sha256": "f" * 64}))
            self.assertEqual(resume_private(self.run, self.config, uploader=uploader).state, "REVIEW_REQUIRED")
            decisions_path.write_text(json.dumps(decisions))
            manifest_path = package / contract.MANIFEST_NAME
            original = manifest_path.read_text()
            manifest = json.loads(original)
            manifest["production_v2"]["run_id"] = "other-run"
            manifest_path.write_text(json.dumps(manifest))
            self.assertEqual(resume_private(self.run, self.config, uploader=uploader).state, "REVIEW_REQUIRED")
            manifest_path.write_text(original)
            (self.run / "final.mp4").write_bytes(b"different" * 600)
            self.assertEqual(resume_private(self.run, self.config, uploader=uploader).state, "REVIEW_REQUIRED")
            self.assertEqual(uploader.calls, 0)

    def test_package_cannot_overwrite_approvals_or_invent_visual_or_voice_evidence(self):
        with fake_media("shortform"):
            with self.assertRaisesRegex(ValueError, "narration"):
                self.create(narrator="mock_offline_tone")
            self.visuals[0].image_path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "rights record"):
                self.create()
            self.setup_content("physics_short")
            package = Path(self.create()["package_dir"])
            decisions_path = package / contract.DECISIONS_NAME
            decisions_path.write_text(json.dumps(approve(package)))
            with self.assertRaisesRegex(ValueError, "already exists"):
                self.create()
            self.assertTrue(decisions_path.is_file())

    def test_pipeline_creates_handoff_and_resumes_without_another_render(self):
        # All providers, QA and media here are test doubles; this proves the
        # orchestration, not that real narration or a real video is publishable.
        from src.production_v2.pipeline import run_pipeline
        from src.production_v2.narration import MockNarrator

        class FakeNarrator(MockNarrator):
            backend = "edge-tts-free"  # test double: no real provider call

        dossier = ResearchDossier("Example production", "physics_short", "A test thesis", demo_mode=False,
            sources=[Source("S1", "Example source", "Example publisher", "https://example.org/source",
                            "2024-01-01", reliability="primary", retrieved_at="2026-01-01",
                            licensing="publisher terms", evidence_passage="Retrieved excerpt")],
            claims=[Claim("C1", "One sourced test claim.", status="established", source_ids=["S1"], evidence="Excerpt"),
                    Claim("C2", "Another sourced test claim.", status="established", source_ids=["S1"], evidence="Excerpt")])
        uploader = FakeUploader()
        ok = {"status": "PASS", "issues": [], "warnings": [], "evidence": {}}
        def render(*, store, **kwargs):
            video = store.path("final.mp4")
            video.write_bytes(b"\0" * 4096)
            return {"video": str(video), "warnings": []}
        def mix(segments, output, **kwargs):
            output.write_bytes(b"test audio")
            return {}
        def normalize(input_path, output, config):
            output.write_bytes(b"test audio")
            return {}
        with fake_media("shortform"), \
             patch("src.production_v2.pipeline.Editor.render", side_effect=render) as renderer, \
             patch("src.production_v2.pipeline.concat_segments", side_effect=mix), \
             patch("src.production_v2.pipeline.loudness_normalize", side_effect=normalize), \
             patch("src.production_v2.deps.require_dependencies") as deps, \
             patch("src.production_v2.qa.subtitles", return_value=dict(ok)), \
             patch("src.production_v2.qa.technical", return_value=dict(ok)), \
             patch("src.production_v2.qa.visual", return_value=dict(ok)), \
             patch("src.production_v2.qa.audio", return_value=dict(ok)), \
             patch("src.production_v2.qa.research", return_value=dict(ok)), \
             patch("src.production_v2.qa.content", return_value=dict(ok)), \
             patch("src.production_v2.qa.copyright", return_value=dict(ok)):
            deps.return_value.status = "PASS"
            deps.return_value.as_dict.return_value = {"status": "PASS"}
            result = run_pipeline("physics_short", dossier.topic, dossier, self.config,
                                  narrator=FakeNarrator(), uploader=uploader, run_id="pipeline-run")
            self.assertEqual(result["state"], "REVIEW_REQUIRED", result.get("error"))
            self.assertEqual(result["review_package"]["status"], "REVIEW_REQUIRED")
            self.assertEqual(uploader.calls, 0)
            package = Path(result["review_package"]["package_dir"])
            decisions = self.output / "pipeline-decisions.json"
            decisions.write_text(json.dumps(approve(package)))
            apply_decisions(package, decisions)
            released = resume_private(self.output / "pipeline-run", self.config, uploader=uploader)
            self.assertEqual(released.state, "UPLOADED_PRIVATE", released.error)
            renderer.assert_called_once()
            self.assertEqual(uploader.calls, 1)

    def test_source_rights_url_is_carried_into_human_review(self):
        visual = self.visuals[0]
        visual.record.synthetic = False
        visual.record.source_url = "https://commons.wikimedia.org/wiki/File:Example.png"
        visual.record.creator = "Alice"
        visual.record.license = "CC BY 4.0"
        visual.record.license_url = "https://creativecommons.org/licenses/by/4.0/"
        visual.record.attribution_text = "Example by Alice, CC BY 4.0"
        with fake_media("shortform"):
            package = Path(self.create()["package_dir"])
            asset = contract.read_manifest(package)["scenes"][0]["assets"][0]
            self.assertEqual(asset["provenance"]["origin"], "source")
            self.assertFalse(asset["provenance"]["recorded_synthetic"])
            self.assertEqual(asset["rights"]["license_url"], visual.record.license_url)
            self.assertEqual(asset["rights"]["attribution"], visual.record.attribution_text)
            self.assertEqual(contract.rights_evidence_problems(asset), [])
            self.assertTrue(contract.evaluate_release(package, approve(package))["allowed"])

    def test_unrecognised_remote_synthetic_is_not_mislabelled_as_source_evidence(self):
        visual = self.visuals[0]
        visual.record.source_url = "https://example.org/synthetic-image"
        with fake_media("shortform"):
            package = Path(self.create()["package_dir"])
            asset = contract.read_manifest(package)["scenes"][0]["assets"][0]
            self.assertEqual(asset["provenance"]["origin"], "unknown")
            self.assertTrue(asset["provenance"]["recorded_synthetic"])
            report = contract.evaluate_release(package, approve(package))
            self.assertFalse(report["allowed"])
            self.assertIn("origin is unknown", " ".join(report["blocking"]))

    def test_corrupt_or_locked_v2_ledger_never_triggers_an_insert(self):
        with fake_media("shortform"):
            package = Path(self.create()["package_dir"])
            (package / contract.DECISIONS_NAME).write_text(json.dumps(approve(package)))
            uploader = FakeUploader()
            ledger = self.output / "publish_ledger.json"
            with FileLock(str(ledger) + ".lock", timeout=0):
                result = resume_private(self.run, self.config, uploader=uploader)
                self.assertEqual(result.state, "UPLOAD_FAILED")
                self.assertIn("already in progress", result.error)
            ledger.write_text("{bad json")
            result = resume_private(self.run, self.config, uploader=uploader)
            self.assertEqual(result.state, "UPLOAD_FAILED")
            self.assertIn("ledger", result.error.lower())
            self.assertEqual(uploader.calls, 0)


if __name__ == "__main__":
    unittest.main()
