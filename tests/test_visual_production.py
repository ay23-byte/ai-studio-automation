import json
import tempfile
import unittest
from pathlib import Path

from core.visual_production import build_visual_review
from tests.review_package_fixture import seal_documentary_render


class VisualProductionTests(unittest.TestCase):
    def test_review_report_marks_human_review_and_preserves_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "shot.jpg"
            image.write_bytes(b"placeholder")
            report = build_visual_review([{
                "_start": 0.0, "_dur": 4.0, "narration": "The company arrived in Bengal.",
                "visual_prompt": "East India Company ship approaching Bengal",
                "_media": {"type": "image", "path": str(image)}
            }], root, sample_video_frames=False)
            self.assertEqual(report["shot_count"], 1)
            self.assertFalse(report["publication_ready"])
            self.assertFalse(report["shots"][0]["semantic_match_verified"])
            self.assertTrue(report["shots"][0]["human_visual_review_required"])
            saved = json.loads((root / "visual_review_report.json").read_text())
            self.assertIn("East India Company", saved["shots"][0]["visual_prompt"])

    def test_dossier_binds_media_and_sidecar_to_the_render_timeline(self):
        from core.pipeline import _verify_documentary_visuals
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "nested" / "shot.jpg"
            image.parent.mkdir()
            image.write_bytes(b"visual")
            source = Path(str(image) + ".source.json")
            source.write_text('{"provider":"original"}')
            timeline = [{"_media": {"type": "image", "path": str(image)}}]
            report = build_visual_review(timeline, root, sample_video_frames=False)
            row = report["shots"][0]
            self.assertEqual(row["media_build_relative"], "nested/shot.jpg")
            self.assertTrue(row["media_sha256"])
            self.assertTrue(row["sidecar_sha256"])
            self.assertTrue(row["sample_frame_sha256"])
            _verify_documentary_visuals(timeline, report)
            source.write_text('{"provider":"changed"}')
            with self.assertRaisesRegex(ValueError, "provenance"):
                _verify_documentary_visuals(timeline, report)
            source.write_text('{"provider":"original"}')
            image.write_bytes(b"replaced")
            with self.assertRaisesRegex(ValueError, "media changed"):
                _verify_documentary_visuals(timeline, report)

    def test_render_checks_before_replacing_previous_output_and_records_success(self):
        from core.pipeline import _bind_voice_inputs, _render_verified_documentary
        from core.visual_integrity import verify_documentary_render_identity
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "shot.jpg"
            image.write_bytes(b"source-visual")
            sidecar = Path(str(image) + ".source.json")
            sidecar.write_text('{"provider":"original"}')
            timeline = [{"_media": {"type": "image", "path": str(image)}}]
            report = build_visual_review(timeline, root, sample_video_frames=False)
            captions, licences, credits, voice = (root / name for name in
                                                  ("subs.ass", "licenses.csv", "credits.txt", "voice.wav"))
            for path in (captions, licences, credits, voice):
                path.write_bytes(b"fixture")
            video = root / "output.mp4"
            video.write_bytes(b"previous video")
            script = {"sections": [{"narration": "A verified test narration."}]}
            (root / "script.json").write_text(json.dumps(script))
            seal_documentary_render(root, script, video, captions)
            timings = json.loads((root / "voice_timings.json").read_text())
            binding = _bind_voice_inputs(root, voice, "A verified test narration.", "english",
                                         timings, "documentary", script)

            def changed_render(_timeline, _voice, _captions, _total, candidate, _music, **_):
                candidate.write_bytes(b"new video")
                sidecar.write_text('{"provider":"changed"}')

            with self.assertRaisesRegex(ValueError, "provenance"):
                _render_verified_documentary(timeline, report, root, voice, captions, 1, video, None,
                                             changed_render, binding)
            self.assertEqual(video.read_bytes(), b"previous video")
            self.assertEqual(json.loads((root / "documentary_render_identity.json").read_text())["status"], "rendering")
            self.assertFalse(list(root.glob(".output.candidate-*")))
            sidecar.write_text('{"provider":"original"}')

            def successful_render(_timeline, _voice, _captions, _total, candidate, _music, **_):
                candidate.write_bytes(b"new video")

            identity = _render_verified_documentary(timeline, report, root, voice, captions, 1,
                                                     video, None, successful_render, binding)
            self.assertEqual(video.read_bytes(), b"new video")
            verify_documentary_render_identity(
                identity, video, captions, root / "visual_review_report.json", licences, credits,
                voice, root / "narration_synthesis_report.json", root / "script.json",
                root / "voice_timings.json")

    def test_report_preserves_evidence_and_graphic_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "shot.jpg"
            image.write_bytes(b"placeholder")
            chart = {"chart_title": "Revenue by year", "unit": "USD", "labels": ["2022"], "values": [12], "source_refs": ["S1"]}
            report = build_visual_review([{
                "_start": 2.0, "_dur": 5.0, "narration": "Revenue rose.",
                "visual_prompt": "A sourced revenue chart",
                "source_refs": ["S1"], "chart_spec": chart,
                "timeline_events": [{"date": "2022", "event": "Launch", "source_refs": ["S1"]}],
                "on_screen_text": "2022 • $12",
                "sound_design": "Subtle paper movement",
                "_media": {"type": "image", "path": str(image)}
            }], root, sample_video_frames=False)
            shot = report["shots"][0]
            self.assertEqual(shot["source_refs"], ["S1"])
            self.assertEqual(shot["chart_spec"], chart)
            self.assertEqual(shot["timeline_events"][0]["event"], "Launch")
            self.assertEqual(shot["on_screen_text"], "2022 • $12")
            self.assertEqual(shot["sound_design"], "Subtle paper movement")

    def test_archival_provenance_is_reported_and_authenticity_stays_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "archive.jpg"
            image.write_bytes(b"placeholder")
            image.with_suffix(".jpg.source.json").write_text(json.dumps({"provider": "Library of Congress", "page_url": "https://www.loc.gov/item/example/", "licence": "Public Domain", "creator": "Library of Congress"}), encoding="utf-8")
            report = build_visual_review([{"visual_type": "archival", "time_period": "1940s", "_media": {"type": "image", "path": str(image)}}], root, sample_video_frames=False)
            shot = report["shots"][0]
            self.assertTrue(shot["archival_material"])
            self.assertTrue(shot["archival_provenance_complete"])
            self.assertEqual(shot["archival_authenticity_status"], "pending_human_verification")
            self.assertEqual(report["archival_shot_count"], 1)
            self.assertFalse(report["historical_authenticity_verified"])

    def test_archival_provenance_gaps_are_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "archive.jpg"
            image.write_bytes(b"placeholder")
            image.with_suffix(".jpg.source.json").write_text(json.dumps({"provider": "Unknown archive"}), encoding="utf-8")
            report = build_visual_review([{"visual_type": "archival", "_media": {"type": "image", "path": str(image)}}], root, sample_video_frames=False)
            self.assertFalse(report["shots"][0]["archival_provenance_complete"])
            self.assertTrue(any("Archival provenance needs human completion" in issue["message"] for issue in report["issues"]))

    def test_missing_media_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = build_visual_review([{
                "_media": {"type": "video", "path": str(Path(tmp) / "missing.mp4")}
            }], tmp, sample_video_frames=False)
            self.assertTrue(any(issue["level"] == "error" for issue in report["issues"]))


if __name__ == "__main__":
    unittest.main()


    def test_research_audit_detects_missing_and_unresolved_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "shot.jpg"
            image.write_bytes(b"placeholder")
            report = build_visual_review([
                {"source_refs": ["S1"], "chart_spec": {"values": [4]},
                 "_media": {"type": "image", "path": str(image)}},
                {"on_screen_text": "Claim without a citation",
                 "_media": {"type": "image", "path": str(image)}},
                {"source_refs": ["UNKNOWN"],
                 "_media": {"type": "image", "path": str(image)}},
            ], root, sample_video_frames=False,
               research_sources=[{"title": "Official report", "url": "https://example.org/report"}])
            audit = report["research_audit"]
            self.assertEqual(audit["research_source_count"], 1)
            self.assertEqual(audit["shots_with_resolved_sources"], ["shot_0001"])
            self.assertEqual(audit["evidence_graphics_missing_source_refs"], ["shot_0002"])
            self.assertEqual(audit["unresolved_source_refs"][0]["refs"], ["UNKNOWN"])
            self.assertFalse(audit["citation_coverage_complete"])
            self.assertTrue(audit["human_fact_check_required"])
