"""Offline reviewed-news render with real FFmpeg and explicitly non-speech tones.

This exercises the producer's identity records through the package builder. It
is not a live provider, factual review, natural-voice test or release approval.
"""
import json
import math
import os
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from core import review_contract as contract
from core.ffmpeg_utils import ffmpeg_bin, tools_available
from core.news_short_production import render_review_copy
from scripts.package_daily_news_review import create_package
from scripts.verify_rendered_media import verify
from tests.review_package_fixture import fake_media



def _write_moving_colour_fixture(asset: Path, colour: str) -> None:
    """Distinct colour plus real motion; a short loop must not become a freeze.

    A moving white rectangle leaves the dominant scene colour intact for
    boundary assertions. Unlike temporal grain, its movement is visible in
    the actual encoded video. Keep the original 0.8 s source length to
    exercise looping over the narration and its final tail.
    """
    subprocess.run([
        ffmpeg_bin(), "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={colour}:s=180x320:r=30:d=0.8",
        "-f", "lavfi", "-i", "color=c=white:s=64x100:r=30:d=0.8",
        "-filter_complex", "[0:v][1:v]overlay=x=10+120*t:y=100:shortest=1",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(asset),
    ], check=True, timeout=90)


@unittest.skipUnless(all(tools_available().values()), "FFmpeg and FFprobe are required")
class ReviewedNewsRealMediaTests(unittest.TestCase):
    def test_real_render_records_and_packages_the_exact_diagnostic_tone_inputs(self):
        from core import voice
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scenes = []
            # Distinct sources let us verify the actual scene cuts, not just the
            # renderer's reported timeline. These are local diagnostic media.
            for index, colour in enumerate(("red", "green", "blue", "yellow")):
                asset = root / f"source-{index}.mp4"
                _write_moving_colour_fixture(asset, colour)
                Path(str(asset) + ".source.json").write_text(json.dumps({
                    "provider": "Local test archive", "asset_type": "video", "title": f"Fixture {index}",
                    "page_url": f"https://example.org/fixture/{index}", "creator": "Test author",
                    "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/",
                    "attribution_text": "Test author, CC BY 4.0"}))
                scenes.append({"say": f"Test scene {index}.", "caption": f"Scene {index}",
                               "asset_type": "video", "asset_path": str(asset), "source_ids": ["S1"],
                               "image": "A local FFmpeg test pattern", "ai_disclosure": False})
            script = root / "approved.json"
            script.write_text(json.dumps({"editorial_status": "approved_for_production", "title": "Fixture only",
                                          "language": "english", "scenes": scenes,
                                          "sources": [{"source_id": "S1", "title": "Fixture source",
                                                       "publisher": "Example", "url": "https://example.org/article"}]}))
            approval = root / "approval.json"
            approval.write_text('{"status":"approved"}')

            def tone_provider(sentences, language, gender, build_dir):
                paths = []
                for index, _ in enumerate(sentences):
                    path = Path(build_dir) / f"tone-{index}.wav"
                    rate, samples = 16000, []
                    for sample in range(int(rate * 0.8)):
                        value = 0 if sample < rate // 20 or sample >= int(rate * 0.75) else \
                            round(700 * math.sin(2 * math.pi * 300 * sample / rate))
                        samples.append(struct.pack("<h", value))
                    with wave.open(str(path), "wb") as output:
                        output.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
                        output.writeframes(b"".join(samples))
                    paths.append(path)
                return paths

            def diagnostic_synth(text, build_dir, language="english", gender="female"):
                audio, timings = voice._synthesise_raw(text, build_dir, language=language, gender=gender)
                report_path = Path(build_dir) / "narration_synthesis_report.json"
                report = json.loads(report_path.read_text())
                report.update(requested_engine="tone", actual_engine="tone", voice="diagnostic tone, not speech")
                contract.write_json(report_path, report)
                return audio, timings

            render = root / "rendered news"  # exercises FFmpeg subtitle-path escaping
            with patch.dict(os.environ, {"TTS_ENGINE": "edge", "NVIDIA_TTS_ENABLED": "0",
                                         "TTS_REQUIRE_ENGINE": "", "CI": "false", "GITHUB_ACTIONS": "false"}), \
                    patch.object(voice, "_synth_all_edge", side_effect=tone_provider), \
                    patch.object(voice, "synthesise", side_effect=diagnostic_synth):
                manifest = render_review_copy(script, approval, render)
            self.assertEqual(len(manifest["narration_scenes"]), 4)
            self.assertEqual(len(manifest["visual_renderer"]["segments"]), 4)
            self.assertEqual(verify(render / "production_manifest.json")["narration_evidence_verified"], True)
            video = render / "review_short.mp4"
            self.assertTrue(video.is_file())

            # Mission 02: the real News pipeline must reach the shared stage
            # contract through its own entry point, and the verdict must be earned
            # rather than asserted -- research is credited only because the approved
            # script carries source references.
            from src.production_v2.stages import StageLedger, required_stages
            ledger = StageLedger.load(render / "build")
            self.assertIsNotNone(ledger, "the news render wrote no stage ledger")
            self.assertEqual(ledger.content_type, "news_short")
            self.assertEqual(manifest["stages"]["final_status"], "success")
            self.assertEqual(manifest["stages"]["missing_stages"], [])
            self.assertEqual(manifest["stages"]["failed_stages"], [])
            for stage in required_stages("news_short"):
                status = ledger.records[stage]["status"]
                self.assertIn(status, {"done", "reused"}, f"{stage} = {status}")
            self.assertEqual(ledger.records["research"]["status"], "reused")
            events = (render / "build" / "production_events.jsonl")
            self.assertTrue(events.is_file())
            rows = [json.loads(line) for line in
                    events.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertTrue(rows)
            for row in rows:
                for key in ("timestamp", "level", "run_id", "event", "fields"):
                    self.assertIn(key, row)

            def assert_colour(timestamp, expected):
                pixels = subprocess.check_output([
                    ffmpeg_bin(), "-v", "error", "-ss", f"{timestamp:.3f}", "-i", str(video),
                    "-frames:v", "1", "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
                ], timeout=90)
                self.assertEqual(len(pixels), 3, f"no frame at {timestamp:.3f}s")
                red, green, blue = pixels
                if expected == 0:
                    self.assertGreater(red, max(green, blue) * 1.5)
                elif expected == 1:
                    self.assertGreater(green, max(red, blue) * 1.5)
                elif expected == 2:
                    self.assertGreater(blue, max(red, green) * 1.5)
                else:
                    self.assertGreater(min(red, green), blue * 1.5)

            # Each previous visual must persist through the narration pause,
            # then switch close to the next scene's declared start.
            for index, shot in enumerate(manifest["shots"][1:], 1):
                start = shot["start_seconds"]
                assert_colour(start - 0.08, index - 1)
                assert_colour(start + 0.08, index)
            end = manifest["visual_renderer"]["total_frames"] / manifest["visual_renderer"]["frames_per_second"]
            assert_colour(end - 0.08, 3)  # the final picture covers the audio tail

            def rms(timestamp):
                raw = subprocess.check_output([
                    ffmpeg_bin(), "-v", "error", "-ss", f"{timestamp:.3f}", "-t", "0.12", "-i", str(video),
                    "-vn", "-ar", "16000", "-ac", "1", "-f", "s16le", "-",
                ], timeout=90)
                samples = [sample[0] for sample in struct.iter_unpack("<h", raw)]
                self.assertTrue(samples)
                return math.sqrt(sum(sample * sample for sample in samples) / len(samples))

            last_start = manifest["shots"][-1]["start_seconds"]
            self.assertGreater(rms(last_start + 0.55), rms(last_start + 0.22) * 0.78,
                               "the final narration was faded before the sentence ended")

            # QA metadata is simulated here because this deliberately tiny test
            # clip does not meet the production duration or contain speech.
            qa_dir = render / "qa"
            advanced = qa_dir / "advanced_qa"
            advanced.mkdir(parents=True)
            qa_identity = {"video_sha256": manifest["video_sha256"],
                           "renderer_manifest_sha256": contract.sha256_file(render / "production_manifest.json")}
            for name in ("audio_quality_report", "caption_qa_report", "semantic_qa_report",
                         "scene_asset_provenance_report"):
                contract.write_json(advanced / f"{name}.json", {"status": "PASS", **qa_identity})
            qa = qa_dir / "technical.json"
            contract.write_json(qa, {"status": "PASS", "errors": [], **qa_identity})
            with fake_media("daily_news"):
                package = create_package(script, render, qa, root / "review_package")
            summary = json.loads((package / "package_summary.json").read_text())
            self.assertEqual(summary["qa_statuses"]["audio"], "FAIL")
            self.assertIn("tone", (package / "qa/audio.json").read_text())

    def test_narration_routes_through_the_verified_production_session(self):
        # Mission: one narration engine across all three pipelines. The news
        # review renderer must synthesize inside production_session (qualified
        # engine, speaker reference, contextual prosody) and run the strict
        # verify_report gate for every scene — not call raw synthesis.
        from contextlib import contextmanager
        from core import voice
        entered, verified, recorded = [], [], []

        @contextmanager
        def recording_session(language, gender, synth):
            entered.append((language, gender, synth is voice.synthesise))
            yield

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scenes = []
            # Distinct assets per scene: the licence register blocks the same
            # asset reused within a 90-second window ("duplicate asset reused
            # within 90 seconds"), so every scene needs its own local media.
            for index, colour in enumerate(("red", "green", "blue", "yellow")):
                asset = root / f"source-{index}.mp4"
                _write_moving_colour_fixture(asset, colour)
                Path(str(asset) + ".source.json").write_text(json.dumps({
                    "provider": "Local test archive", "asset_type": "video",
                    "title": f"Fixture {index}",
                    "page_url": f"https://example.org/fixture/{index}", "creator": "Test author",
                    "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/",
                    "attribution_text": "Test author, CC BY 4.0"}))
                # validate_render_inputs enforces 4-6 reviewed scenes per news Short.
                scenes.append({"say": f"Test scene {index}.", "caption": f"Scene {index}",
                               "asset_type": "video", "asset_path": str(asset), "source_ids": ["S1"],
                               "image": "A local FFmpeg test pattern", "ai_disclosure": False})
            script = root / "approved.json"
            script.write_text(json.dumps({"editorial_status": "approved_for_production",
                                          "title": "Fixture only", "language": "english",
                                          "voice_gender": "female", "scenes": scenes,
                                          "sources": [{"source_id": "S1", "title": "Fixture source",
                                                       "publisher": "Example",
                                                       "url": "https://example.org/article"}]}))
            approval = root / "approval.json"
            approval.write_text('{"status":"approved"}')

            def tone_provider(sentences, language, gender, build_dir):
                paths = []
                for index, _ in enumerate(sentences):
                    path = Path(build_dir) / f"tone-{index}.wav"
                    rate, samples = 16000, []
                    for sample in range(int(rate * 0.8)):
                        value = 0 if sample < rate // 20 or sample >= int(rate * 0.75) else \
                            round(700 * math.sin(2 * math.pi * 300 * sample / rate))
                        samples.append(struct.pack("<h", value))
                    with wave.open(str(path), "wb") as output:
                        output.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
                        output.writeframes(b"".join(samples))
                    paths.append(path)
                return paths

            def diagnostic_synth(text, build_dir, language="english", gender="female"):
                audio, timings = voice._synthesise_raw(text, build_dir, language=language, gender=gender)
                report_path = Path(build_dir) / "narration_synthesis_report.json"
                report = json.loads(report_path.read_text())
                report.update(requested_engine="tone", actual_engine="tone", voice="diagnostic tone, not speech")
                contract.write_json(report_path, report)
                return audio, timings

            render = root / "rendered"
            # render_review_copy imports the production-speech names from
            # core.production_speech inside the function, so the source module
            # is the patch target (a module-attr patch on the caller's module
            # would not intercept a function-local import).
            with patch.dict(os.environ, {"TTS_ENGINE": "edge", "NVIDIA_TTS_ENABLED": "0",
                                         "TTS_REQUIRE_ENGINE": "", "CI": "false",
                                         "GITHUB_ACTIONS": "false"}), \
                    patch.object(voice, "_synth_all_edge", side_effect=tone_provider), \
                    patch.object(voice, "synthesise", side_effect=diagnostic_synth), \
                    patch("core.production_speech.production_session", recording_session), \
                    patch("core.production_speech.synthesise_checked",
                          side_effect=lambda synth, text, directory, *, language, gender:
                          synth(text, directory, language=language, gender=gender)), \
                    patch("core.production_speech.verify_report",
                          side_effect=lambda report, language, reference:
                          verified.append((language, bool(reference) or reference == ""))), \
                    patch("core.production_speech.record_session",
                          side_effect=lambda path, report, language, reference:
                          recorded.append((language, Path(path).is_file()))):
                manifest = render_review_copy(script, approval, render)
            self.assertEqual(len(entered), 1)
            language, gender, passed_synth = entered[0]
            self.assertEqual((language, gender), ("english", "female"))
            self.assertTrue(passed_synth, "the session must wrap the same synthesise used for scenes")
            self.assertEqual(len(verified), 4)
            self.assertEqual({row[0] for row in verified}, {"english"})
            # Regression (Phase 8 cycle 1): the report must be stamped with
            # the session profile/fingerprint before verification, exactly
            # as the pipeline narration path does via record_session.
            self.assertEqual(len(recorded), 4)
            self.assertEqual({row[0] for row in recorded}, {"english"})
            self.assertTrue(all(row[1] for row in recorded))
            # Diagram stage 7 (independent QA): the workflow's rendered-media
            # verification must pass on this fixture WITH the editing-defect
            # gate active (verify runs the freeze/flash scan on the review MP4).
            from scripts.verify_rendered_media import verify as verify_rendered
            self.assertEqual(
                verify_rendered(render / "production_manifest.json")["narration_evidence_verified"], True)
            self.assertEqual(
                json.loads((render / "editing_defect_qa.json").read_text())["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
