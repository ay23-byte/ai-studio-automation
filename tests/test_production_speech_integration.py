"""Production adapters, cached evidence and real FFmpeg frame sampling."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core import animation_integration, news_auto, pipeline, production_speech
from src.narration_qwen_asr import QWEN_ID


class VoiceIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ref = self.root / "speaker.wav"
        self.ref.write_bytes(b"speaker" * 500)
        env = patch.dict(os.environ, dict(
            STUDIO_PRODUCTION_NARRATION="verified-v1", STUDIO_QWEN_ASR_PYTHON=sys.executable,
            TTS_REQUIRE_ENGINE="chatterbox", TTS_ENGINE="chatterbox", STUDIO_STRICT_NARRATION_QA="0",
            CHATTERBOX_REFERENCE_AUDIO_PATH=str(self.ref), CHATTERBOX_REFERENCE_REQUIRED="1"))
        env.start()
        self.addCleanup(env.stop)
        for context in (patch.object(production_speech, "_models", return_value=(self.root, self.root)),
                        patch.object(production_speech, "_secondary_asr_model", return_value=str(self.root)),
                        patch("core.ffmpeg_utils.probe_streams", return_value={"duration_seconds": 12})):
            context.start()
            self.addCleanup(context.stop)

    def test_real_gate_initializes_for_all_routes_and_restores_settings(self):
        from core import voice as voice_module
        from src.narration_production_gate import NarrationGate
        cases = (("english", "chatterbox"), ("hindi", "edge"), ("hinglish", "edge"))
        for language, engine in cases:
            with self.subTest(language=language):
                env = patch.dict(os.environ, dict(
                    TTS_ENGINE=engine, TTS_REQUIRE_ENGINE=engine,
                    TTS_VOICE="hi-IN-MadhurNeural" if engine == "edge" else "",
                    STUDIO_SPEAKER_REFERENCE_VOICE="hi-IN-MadhurNeural"))
                # Edge identity anchors are synthesized by the qualified voice in
                # production; here the anchor is pinned to the fixture reference,
                # and the gate's last-Edge-voice identity is pinned likewise.
                anchor = patch.object(production_speech, "_anchor", return_value=self.ref)
                edge_voice = patch.object(voice_module, "_LAST_EDGE_VOICE", "hi-IN-MadhurNeural")
                with env, anchor, edge_voice:
                    with production_speech.production_session(language, "male", None):
                        self.assertEqual(os.environ["STUDIO_STRICT_NARRATION_QA"], "1")
                        if engine == "edge":
                            # Qualified PN-015/PN-016 delivery baseline, fixed
                            # for the whole session (repairs included); under
                            # the contextual profile these values anchor a
                            # bounded contextual variation (voice._prosody).
                            self.assertEqual(os.environ["TTS_RATE"], "-6%")
                            self.assertEqual(os.environ["TTS_OPENING_RATE"], "-6%")
                            self.assertEqual(os.environ["TTS_CLOSING_RATE"], "-6%")
                            self.assertEqual(os.environ["TTS_PITCH"], "+0Hz")
                            # Indic sessions provision the bounded-rescue CTC
                            # recognizer; English sessions never consult it.
                            self.assertEqual(os.environ["STUDIO_SECONDARY_RESCUE"], "bounded-v1")
                            self.assertEqual(os.environ["STUDIO_LOCAL_HINDI_CTC_MODEL"], str(self.root))
                        else:
                            self.assertEqual(os.getenv("STUDIO_SECONDARY_RESCUE", ""), "")
                            # Batch B2: deterministic English spoken forms are
                            # production-connected for qualified English builds.
                            self.assertEqual(os.environ["TTS_ENGLISH_SPOKEN_FORMS"], "1")
                        gate = NarrationGate(self.root, language, engine)
                        self.assertEqual(gate.reference_hash, hashlib.sha256(self.ref.read_bytes()).hexdigest())
                        self.assertEqual(gate.asr_engine, "local_faster_whisper" if language == "english"
                                         else "local_qwen3_asr")
                self.assertEqual(os.environ["STUDIO_STRICT_NARRATION_QA"], "0")

    def test_invalid_pronunciation_map_fails_session_before_synthesis(self):
        with patch.dict(os.environ, {"TTS_PRONUNCIATION_MAP": "{broken"}):
            with self.assertRaisesRegex(ValueError, "TTS_PRONUNCIATION_MAP is not valid JSON"):
                with production_speech.production_session("english", "male", None):
                    pass

    def test_short_word_recovery_keeps_script_and_inspection_strict(self):
        from src.narration_phrase_qa import score
        line = "ध्यान से देखिए कि यह आकार कैसे दोहराया जाता है।"
        self.assertEqual(score(line, line.replace("यह", "ये"), language="hinglish")["status"], "REVIEW")
        attempts = []
        def fail(text, directory, language, gender):
            attempts.append((text, os.getenv("CHATTERBOX_CFG_WEIGHT"), os.getenv("STUDIO_STRICT_NARRATION_QA")))
            raise ValueError("Independent narration phrase QA failed: unresolved=[0], uninspected=0")
        options = dict(language="hinglish", gender="male")
        with patch.dict(os.environ, CHATTERBOX_CFG_WEIGHT="0.3", STUDIO_STRICT_NARRATION_QA="1"):
            with self.assertRaisesRegex(ValueError, "unresolved"):
                production_speech.synthesise_checked(fail, line, self.root, **options)
            self.assertEqual(attempts, [(line, "0.3", "1"), (line, "0.75", "1")])
            self.assertEqual(os.environ["CHATTERBOX_CFG_WEIGHT"], "0.3")
            with self.assertRaisesRegex(ValueError, "unresolved"):
                production_speech.synthesise_checked(fail, (line + " ") * 30, self.root, **options)
            self.assertEqual(len(attempts), 3)
            failed = Mock(side_effect=ValueError("Speaker consistency QA requires review"))
            with self.assertRaisesRegex(ValueError, "Speaker"):
                production_speech.synthesise_checked(failed, line, self.root, **options)
            failed.assert_called_once()

    def test_conditioned_speaker_is_not_reused_across_jobs(self):
        from core import voice
        with patch.object(voice, "_CHATTERBOX_MODEL", object()):
            with production_speech.production_session("english", "male", None):
                self.assertIsNone(voice._CHATTERBOX_MODEL)
                voice._CHATTERBOX_MODEL = object()
            self.assertIsNone(voice._CHATTERBOX_MODEL)

    def test_bad_reference_and_engine_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "changed during"):
            with production_speech.production_session("english", "male", None):
                self.ref.write_bytes(b"changed")
        self.assertEqual(os.environ["STUDIO_STRICT_NARRATION_QA"], "0")
        os.environ["TTS_ENGINE"] = "edge"
        with self.assertRaisesRegex(ValueError, "qualified chatterbox"):
            with production_speech.production_session("english", "male", None):
                self.fail("Unexpected provider")

    def test_qualified_engine_mapping(self):
        self.assertEqual(production_speech._qualified_engine("english"), ("chatterbox", None))
        self.assertEqual(production_speech._qualified_engine("hinglish"),
                         ("edge", {"hi-IN-MadhurNeural"}))
        engine, voices = production_speech._qualified_engine("hindi")
        self.assertEqual(engine, "edge")
        self.assertEqual(voices, {"hi-IN-MadhurNeural", "hi-IN-SwaraNeural"})

    def test_session_rejects_unqualified_engine_per_language(self):
        cases = (("hinglish", "chatterbox"), ("hindi", "chatterbox"), ("english", "edge"))
        for language, engine in cases:
            with self.subTest(language=language, engine=engine):
                with patch.dict(os.environ, dict(TTS_ENGINE=engine, TTS_REQUIRE_ENGINE=engine)):
                    with self.assertRaisesRegex(ValueError, "qualified"):
                        with production_speech.production_session(language, "male", None):
                            self.fail("unqualified engine entered session")

    def test_verify_report_names_failed_clauses(self):
        gate = dict(status="TECHNICAL_PASS", engine="chatterbox", speaker_status="MATCH",
                    mastering_status="TECHNICAL_PASS", lexical_asr_engine="local_faster_whisper",
                    repair_status="PASS", uninspected_phrase_count=0,
                    unresolved_phrase_indices=[], audio_sha256="digest")
        report = dict(actual_engine="chatterbox", requested_engine="chatterbox",
                      fallback_reason=None, language="english", audio_sha256="digest",
                      production_narration_profile="verified-v1",
                      voice_identity_mode="reference_conditioned",
                      speaker_reference_sha256="refdigest", strict_narration_qa=gate)
        production_speech.verify_report(report, "english", "default-speaker")
        broken = dict(report, strict_narration_qa=dict(gate, speaker_status="REVIEW"))
        with self.assertRaisesRegex(ValueError, "failed=speaker_status"):
            production_speech.verify_report(broken, "english", "default-speaker")

    def test_anchor_rejects_unqualified_edge_voice(self):
        def synth(text, path, language, gender):
            path.mkdir(parents=True, exist_ok=True)
            wav = path / "voice.wav"
            wav.write_bytes(b"anchor audio")
            (path / "narration_synthesis_report.json").write_text(json.dumps(dict(
                actual_engine="edge", voice="hi-IN-SwaraNeural", language=language,
                audio_sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),
                text_sha256=hashlib.sha256(text.encode()).hexdigest())))
            return wav, []
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            production_speech._anchor("hinglish", "male", self.root, synth,
                                      lambda p: {"duration_seconds": 12},
                                      "edge", {"hi-IN-MadhurNeural"})

    def test_calibration_is_ephemeral_and_restores_the_environment(self):
        def synth(text, path, language, gender):
            self.assertEqual(os.environ["STUDIO_STRICT_NARRATION_QA"], "0")
            path.mkdir()
            wav = path / "voice.wav"
            wav.write_bytes(self.ref.read_bytes())
            (path / "narration_synthesis_report.json").write_text(json.dumps(dict(
                actual_engine="chatterbox", language=language,
                audio_sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),
                text_sha256=hashlib.sha256(text.encode()).hexdigest())))
            return wav, []
        os.environ.update(CHATTERBOX_REFERENCE_AUDIO_PATH="", CHATTERBOX_REFERENCE_REQUIRED="0")
        with production_speech.production_session("english", "male", synth):
            reference = Path(os.environ["STUDIO_SPEAKER_REFERENCE"])
            self.assertTrue(reference.is_file())
            self.assertEqual(os.environ["CHATTERBOX_REFERENCE_AUDIO_PATH"], str(reference))
        self.assertFalse(reference.exists())
        self.assertEqual(os.environ["CHATTERBOX_REFERENCE_AUDIO_PATH"], "")

    def test_checkpoint_rechecks_exact_narration_and_qa(self):
        text = "This is a complete sentence."
        wav = self.root / "voice.wav"
        report = self.root / "narration_synthesis_report.json"
        def synth(text, path, language, gender):
            self.assertEqual(os.environ["STUDIO_STRICT_NARRATION_QA"], "1")
            wav.write_bytes(b"test audio")
            digest = hashlib.sha256(wav.read_bytes()).hexdigest()
            gate = dict(status="TECHNICAL_PASS", engine="chatterbox", speaker_status="MATCH",
                        mastering_status="TECHNICAL_PASS", lexical_asr_engine="local_faster_whisper",
                        repair_status="PASS", uninspected_phrase_count=0, unresolved_phrase_indices=[],
                        audio_sha256=digest)
            report.write_text(json.dumps(dict(
                actual_engine="chatterbox", requested_engine="chatterbox", language=language,
                text_sha256=hashlib.sha256(text.encode()).hexdigest(), audio_sha256=digest,
                assembled_duration_seconds=3,
                signal_screen=dict(version=1, phrase_count=1, minimum_phrase_non_silent_seconds=2,
                                   assembled_non_silent_seconds=2), strict_narration_qa=gate)))
            return wav, [(0, 3, text)]
        checkpoint = Mock()
        checkpoint.run.side_effect = lambda name, run, **kw: run()
        args = checkpoint, text, self.root, "english", "male"
        with patch.object(pipeline, "synthesise", side_effect=synth) as provider:
            self.assertEqual(pipeline._voice_stage(*args)[0], wav)
            checkpoint.run.side_effect = None
            checkpoint.run.return_value = str(wav)
            self.assertEqual(pipeline._voice_stage(*args)[1], [(0, 3, text)])
            self.assertEqual(provider.call_count, 1)
        data = json.loads(report.read_text())
        for key, value in (("speaker_status", "REVIEW"), ("audio_sha256", "stale"),
                           ("uninspected_phrase_count", 1), ("unresolved_phrase_indices", [0]),
                           ("mastering_status", "REVIEW"), ("lexical_asr_engine", "wrong")):
            broken = dict(data, strict_narration_qa={**data["strict_narration_qa"], key: value})
            report.write_text(json.dumps(broken))
            with self.subTest(key=key), self.assertRaises(ValueError):
                pipeline._voice_stage(*args)
        data.update(language="hindi")
        data["strict_narration_qa"].update(lexical_asr_engine="local_qwen3_asr")
        with self.assertRaises(ValueError):
            production_speech.verify_report(data, "hindi", "default-speaker")
        data["strict_narration_qa"]["lexical_asr_model"] = QWEN_ID
        # Chatterbox Hindi is no longer a qualified production configuration
        # (CI-002): only the qualified Edge voice passes with identical evidence.
        with self.assertRaises(ValueError):
            production_speech.verify_report(data, "hindi", "default-speaker")
        data.update(actual_engine="edge", requested_engine="edge", voice="hi-IN-MadhurNeural",
                    voice_identity_mode="provider_voice")
        data["strict_narration_qa"].update(engine="edge")
        production_speech.verify_report(data, "hindi", "default-speaker")
        # Resumed Edge reports carry no pre-session expected fingerprint.
        production_speech.verify_report(data, "hindi", None)
        with self.assertRaises(ValueError):
            production_speech.verify_report(data, "hindi", "other-reference")
        data.update(language="hinglish", voice="hi-IN-SwaraNeural")
        with self.assertRaises(ValueError):
            production_speech.verify_report(data, "hinglish", "default-speaker")
        data.update(voice="hi-IN-MadhurNeural")
        production_speech.verify_report(data, "hinglish", "default-speaker")

    def test_three_production_build_steps_are_wired(self):
        for workflow in ("make_shorts", "make_longform", "daily-news-auto-short"):
            source = Path(".github/workflows", workflow + ".yml").read_text()
            self.assertIn('STUDIO_PRODUCTION_NARRATION: "verified-v1"', source)
            # CI-002: engine is routed per language (English=chatterbox,
            # Hindi/Hinglish=qualified edge), never blanket Chatterbox.
            self.assertIn("TTS_REQUIRE_ENGINE:", source)
            self.assertIn("'chatterbox'", source)
            self.assertIn("'edge'", source)
            self.assertIn("bash scripts/ci/install_production_speech.sh", source)
            self.assertIn("studio-animation/bin/python", source)


class NewsEvidenceTests(unittest.TestCase):
    def test_no_unit_or_publisher_laundering(self):
        story = {"sources": [{"publisher": "News24", "title": "Revenue rises 8 percent"},
                             {"title": "A total of 12 million", "text_snippet": "x" * 301 + " 46"}]}
        script = {"title": "८ प्रतिशत", "hook": "8 million", "scenes": [
            {"say": "12 million", "label": "24", "caption": "46"}]}
        rows = news_auto.quantity_evidence(script, story)
        self.assertEqual([row["source_indices"] for row in rows], [[1], [], [2], [], []])
        problems = news_auto.validate_news_script(script, story)
        self.assertTrue(any("8million" in issue and "24" in issue for issue in problems))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class AnimationChecks(unittest.TestCase):
    def test_motion_and_bounded_rerender(self):
        from src.production_v2.config import V2Config
        from src.production_v2.errors import RenderError
        from src.production_v2.visuals import animation_frames
        from dataclasses import replace
        self.assertEqual(animation_frames(2.25, 30), 68)
        for bad in (float("nan"), 0, -1, 121, True):
            with self.assertRaises(ValueError):
                animation_frames(bad, 30)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, PV2_ANIMATION_MODE="auto_strict"):
            root = Path(folder)
            config = V2Config.from_env({"PV2_ANIMATION_MODE": "auto_strict"})
            config.rules["physics_short"] = replace(config.rules["physics_short"], width=320, height=180)
            def asset(source, filename, seconds):
                path = root / filename
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                f"{source}:s=320x180:r=30:d={seconds}", "-pix_fmt", "yuv420p",
                                "-c:v", "libx264", str(path)], check=True)
                return [SimpleNamespace(image_path=path)]
            frozen = asset("color=c=blue", "static.mp4", 2)
            moving = asset("testsrc2=alpha=255", "moving.mp4", 2)
            args = dict(narration="A sine wave.", visual_type="diagram", visual_prompt="",
                        output_dir=root, scene_id="wave", duration_seconds=2)
            with patch.object(V2Config, "from_env", return_value=config), \
                 patch("src.production_v2.visuals.plan_visuals", side_effect=[frozen, moving]) as render:
                result = animation_integration.render_animation(**args)
                self.assertEqual(render.call_count, 2)
                qa = json.loads(result["path"].with_suffix(".mp4.source.json").read_text())["automated_qa"]
                self.assertEqual(qa["render_retries"], ["RuntimeError"])
                # The frozen asset was rejected for being static and the moving replacement
                # accepted: that exchange is what this test protects. The motion record is now
                # the shared rendered-content report rather than the old sampler's fixed
                # ten-frame count, so assert on what it proves instead.
                motion = qa["motion"]
                self.assertEqual(motion["status"], "PASS")
                self.assertFalse(motion["is_static"])
                self.assertEqual(motion["sampled_frames"], 20)          # 2 s at 10 fps
                self.assertGreater(motion["changed_region_fraction"],
                                   motion["thresholds"]["min_changed_region_fraction"])
                self.assertEqual(motion["flash_frame_count"], 0)
                from src.visual_content_qa import inspect_render
                rejected = inspect_render(frozen[0].image_path, expect_motion=True)
                self.assertEqual(rejected["status"], "FAIL")
                self.assertTrue(any("static" in row for row in rejected["failures"]))
                render.reset_mock()
                render.side_effect = [RenderError("encode failed"), moving]
                with self.assertRaisesRegex(RuntimeError, "length"):
                    animation_integration.render_animation(**dict(args, duration_seconds=3))
                self.assertEqual(render.call_count, 2)
