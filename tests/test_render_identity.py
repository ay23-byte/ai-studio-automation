"""Renders are reviewable only while their narration and visual evidence hold.

These tests use placeholder media and synthetic signal measurements: they check
fail-closed identity plumbing, not speech or picture quality.
"""
import csv
import json
import tempfile
import unittest
from pathlib import Path

from core import review_contract as contract
from core.pipeline import _bind_voice_inputs, _render_verified_documentary, _render_verified_short
from core.visual_integrity import verify_documentary_render_identity, verify_shorts_render_identity
from core.visual_production import build_visual_review
from tests.review_package_fixture import seal_documentary_render, seal_short_render

NASA = {"provider": "NASA", "page_url": "https://images.nasa.gov/details/PIA00001", "title": "Mars",
        "creator": "NASA/JPL", "licence": "Public Domain", "licence_url": "https://www.nasa.gov/media-guidelines",
        "attribution_text": "NASA/JPL"}


def _write_licence(build: Path) -> None:
    with (build / "licenses.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["shot_id", "source", "url", "author", "licence",
                                                    "attribution_text", "licence_url", "use_status",
                                                    "fallback_required"])
        writer.writeheader()
        writer.writerow({"shot_id": "shot_0001", "source": "NASA", "url": NASA["page_url"], "author": "NASA/JPL",
                         "licence": "Public Domain", "attribution_text": "NASA/JPL",
                         "licence_url": NASA["licence_url"], "use_status": "eligible_pending_human_review",
                         "fallback_required": "False"})


class DocumentaryRenderIdentityTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.build = Path(self._temp.name)
        media = self.build / "shot_0001.mp4"
        media.write_bytes(b"clip" * 64)
        (self.build / "subs.ass").write_text("[Script Info]\n")
        (self.build / "credits.txt").write_text("Credits\nNASA/JPL, Public Domain\n")
        _write_licence(self.build)
        (self.build / "visual_review_report.json").write_text(json.dumps({"issues": [], "shots": [{
            "shot_id": "shot_0001", "media_path": str(media), "media_type": "video",
            "media_build_relative": "shot_0001.mp4", "media_sha256": contract.sha256_file(media),
            "sidecar_sha256": None, "narration": "The probe left Earth in 1977.",
            "visual_prompt": "A probe", "start_seconds": 0.0, "duration_seconds": 3.0, "sample_frames": [],
            "source": NASA, "semantic_screening": {"status": "match", "match_score": 0.9}}]}))
        self.script = {"sections": [{"narration": "The probe left Earth in 1977."}]}
        (self.build / "script.json").write_text(json.dumps(self.script))
        self.video = self.build / "output.mp4"
        self.video.write_bytes(b"previous documentary")

    def _inputs(self):
        return (self.video, self.build / "subs.ass", self.build / "visual_review_report.json",
                self.build / "licenses.csv", self.build / "credits.txt", self.build / "voice.wav",
                self.build / "narration_synthesis_report.json", self.build / "script.json",
                self.build / "voice_timings.json")

    def _sealed(self):
        seal_documentary_render(self.build, self.script, self.video, self.build / "subs.ass")
        timings = json.loads((self.build / "voice_timings.json").read_text())
        return _bind_voice_inputs(self.build, self.build / "voice.wav", "The probe left Earth in 1977.",
                                  "english", timings, "documentary", self.script)

    def test_sealed_identity_verifies(self):
        self._sealed()
        identity = verify_documentary_render_identity(self.build / "documentary_render_identity.json",
                                                      *self._inputs())
        self.assertEqual(identity["kind"], "documentary")
        self.assertEqual(identity["schema_version"], 2)

    def test_legacy_unbound_identity_must_be_rebuilt(self):
        self._sealed()
        identity_path = self.build / "documentary_render_identity.json"
        identity = json.loads(identity_path.read_text())
        del identity["voice_sha256"]
        identity["schema_version"] = 1
        identity_path.write_text(json.dumps(identity))
        with self.assertRaisesRegex(ValueError, "rebuild"):
            verify_documentary_render_identity(identity_path, *self._inputs())

    def test_changed_or_missing_narration_is_refused(self):
        self._sealed()
        identity_path = self.build / "documentary_render_identity.json"
        (self.build / "voice.wav").write_bytes(b"different narration bytes")
        with self.assertRaisesRegex(ValueError, "missing or invalid"):
            verify_documentary_render_identity(identity_path, *self._inputs())
        seal_documentary_render(self.build, self.script, self.video, self.build / "subs.ass")
        (self.build / "narration_synthesis_report.json").unlink()
        with self.assertRaisesRegex(ValueError, "missing or invalid"):
            verify_documentary_render_identity(identity_path, *self._inputs())

    def test_changed_script_text_is_refused(self):
        self._sealed()
        (self.build / "script.json").write_text(json.dumps({"sections": [{"narration": "A different line."}]}))
        with self.assertRaisesRegex(ValueError, "missing or invalid"):
            verify_documentary_render_identity(self.build / "documentary_render_identity.json", *self._inputs())

    def test_interrupted_render_never_publishes_or_keeps_a_success_record(self):
        binding = self._sealed()
        timeline = [{"_media": {"type": "image", "path": str(self.build / "shot_0001.mp4")}}]
        report = build_visual_review(timeline, self.build, sample_video_frames=False)

        def interrupted(_timeline, _voice, _captions, _total, candidate, _music, **_):
            candidate.write_bytes(b"half a film")
            (self.build / "voice.wav").write_bytes(b"narration replaced mid-render")
            raise RuntimeError("renderer crashed")

        with self.assertRaises(RuntimeError):
            _render_verified_documentary(timeline, report, self.build, self.build / "voice.wav",
                                         self.build / "subs.ass", 3, self.video, None, interrupted, binding)
        self.assertEqual(self.video.read_bytes(), b"previous documentary")
        self.assertFalse(list(self.build.glob(".output.candidate-*")))
        record = json.loads((self.build / "documentary_render_identity.json").read_text())
        self.assertEqual(record["status"], "rendering")

    def test_narration_changed_during_render_refuses_publication(self):
        binding = self._sealed()
        timeline = [{"_media": {"type": "image", "path": str(self.build / "shot_0001.mp4")}}]
        report = build_visual_review(timeline, self.build, sample_video_frames=False)

        def swapped(_timeline, _voice, _captions, _total, candidate, _music, **_):
            candidate.write_bytes(b"new documentary")
            (self.build / "narration_synthesis_report.json").unlink()

        with self.assertRaisesRegex(Exception, "Narration, timings or script"):
            _render_verified_documentary(timeline, report, self.build, self.build / "voice.wav",
                                         self.build / "subs.ass", 3, self.video, None, swapped, binding)
        self.assertEqual(self.video.read_bytes(), b"previous documentary")
        self.assertFalse(list(self.build.glob(".output.candidate-*")))


class ShortsRenderIdentityTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.build = Path(self._temp.name)
        self.script = {"scenes": [{"say": "Mars looks red."}, {"say": "The reason is rust."}]}
        (self.build / "script.json").write_text(json.dumps(self.script))
        (self.build / "subs.ass").write_text("[Events]\n")
        media = []
        for index in range(2):
            name = f"img{index}.jpg"
            (self.build / name).write_bytes(b"jpeg-%d" % index)
            (self.build / (name + ".source.json")).write_text(json.dumps(NASA))
            media.append(self.build / name)
        (self.build / "asset_manifest.json").write_text(json.dumps({"assets": [
            {"scene": index + 1, "file": path.name, "sha256": contract.sha256_file(path),
             "source_sha256": contract.sha256_file(self.build / (path.name + ".source.json"))}
            for index, path in enumerate(media)]}))
        (self.build / "scene_timing.json").write_text(json.dumps(
            [{"scene": 1, "start": 0.0, "duration": 2.0}, {"scene": 2, "start": 2.0, "duration": 2.0}]))
        self.video = self.build / "shorts.mp4"
        self.video.write_bytes(b"previous short")
        self.media = media

    def _inputs(self):
        return (self.video, self.build / "subs.ass", self.build / "asset_manifest.json",
                self.build / "licenses.csv", self.build / "credits.txt", self.build / "voice.wav",
                self.build / "narration_synthesis_report.json", self.build / "script.json",
                self.build / "voice_timings.json", self.build / "scene_timing.json")

    def test_sealed_short_identity_verifies_and_binds_the_final_video(self):
        seal_short_render(self.build, self.script, self.video, self.build / "subs.ass")
        identity = verify_shorts_render_identity(self.build / "shorts_render_identity.json", *self._inputs())
        self.assertEqual(identity["video_sha256"], contract.sha256_file(self.video))
        self.video.write_bytes(b"a later unreviewed render")
        with self.assertRaisesRegex(ValueError, "changed or lacks"):
            verify_shorts_render_identity(self.build / "shorts_render_identity.json", *self._inputs())

    def test_render_race_keeps_the_previous_short_and_removes_the_candidate(self):
        seal_short_render(self.build, self.script, self.video, self.build / "subs.ass")
        timings = json.loads((self.build / "voice_timings.json").read_text())
        text = "Mars looks red. The reason is rust."
        binding = _bind_voice_inputs(self.build, self.build / "voice.wav", text, "english", timings,
                                     "standard_short", self.script)
        from core.pipeline import _digest_render_inputs
        prepared = _digest_render_inputs({
            "asset_manifest_sha256": self.build / "asset_manifest.json",
            "licences_sha256": self.build / "licenses.csv",
            "credits_sha256": self.build / "credits.txt",
            "scene_timing_sha256": self.build / "scene_timing.json"})

        def tampered(_media, _lens, _cuts, _voice, _captions, _total, candidate, _music, **_):
            candidate.write_bytes(b"rendered from tampered inputs")
            self.media[0].write_bytes(b"swapped picture")

        with self.assertRaisesRegex(ValueError, "recorded render visual|Short candidate|changed"):
            _render_verified_short(self.media, [2.0, 2.0], [0, 1], self.build, self.build / "voice.wav",
                                   self.build / "subs.ass", 4.0, self.video, None, tampered, binding, prepared)
        self.assertEqual(self.video.read_bytes(), b"previous short")
        self.assertFalse(list(self.build.glob(".shorts.candidate-*")))
        self.assertEqual(json.loads((self.build / "shorts_render_identity.json").read_text())["status"],
                         "rendering")


if __name__ == "__main__":
    unittest.main()
