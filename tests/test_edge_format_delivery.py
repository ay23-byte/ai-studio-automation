"""Verify production pacing without requiring live speech or private audio."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import production_speech, voice
from src.narration_production_gate import synth_hindi_edge_candidate


class EdgeFormatDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wav = Path(tmp.name) / "speaker.wav"
        self.wav.write_bytes(b"reference")
        self.enterContext(patch.dict(os.environ, dict(
            STUDIO_PRODUCTION_NARRATION="verified-v1", STUDIO_QWEN_ASR_PYTHON=sys.executable,
            TTS_ENGINE="edge", TTS_REQUIRE_ENGINE="edge", TTS_VOICE="hi-IN-MadhurNeural",
            TTS_RATE="-2%", TTS_PAUSE_SCALE="1.4"), clear=True))
        self.enterContext(patch.object(production_speech, "_models", return_value=("asr", "speaker")))
        self.enterContext(patch.object(production_speech, "_secondary_asr_model", return_value="ctc"))
        self.enterContext(patch.object(production_speech, "_anchor", side_effect=self.anchor))

    def anchor(self, *args):
        self.assertEqual(os.environ["STUDIO_EDGE_CADENCE"], "")
        self.assertEqual(os.environ["TTS_RATE"], "-6%")
        return self.wav

    def test_pipeline_sessions_restore_delivery_and_apply_native_cues(self):
        for profile, rate, pause in (("general_shorts", "+10%", 0.187),
                                     ("daily_news", "+8%", 0.203),
                                     ("longform_documentary", "+4%", 0.247)):
            for language in ("hindi", "hinglish"):
                with self.subTest(profile=profile, language=language):
                    os.environ["TTS_DELIVERY_PROFILE"] = profile
                    with production_speech.production_session(language, "male", None):
                        self.assertEqual(voice._prosody(1, 3, "यह एक तरंग है।"), (rate, "+0Hz"))
                        self.assertEqual(voice._pause_after("यह एक तरंग है।"), pause)
                        self.assertGreater(int(voice._prosody(0, 3, "कैसे?")[1][:-2]), 0)
                        self.assertLess(int(voice._prosody(1, 3, "300 K")[0][:-1]), int(rate[:-1]))
                        self.assertTrue(voice._delivery_intent_rows(["कैसे?"], language)[0]["declared_profile_acoustic"])
                        self.assertEqual(os.environ["STUDIO_STRICT_NARRATION_QA"], "1")
                    self.assertNotIn("STUDIO_EDGE_CADENCE", os.environ)
                    self.assertEqual(os.environ["TTS_PAUSE_SCALE"], "1.4")
                    self.assertEqual(os.environ["TTS_RATE"], "-2%")

    def test_repairs_keep_voice_and_avoid_extreme_slowdown(self):
        os.environ["TTS_DELIVERY_PROFILE"] = "daily_news"
        with production_speech.production_session("hinglish", "male", None), \
                patch.object(voice, "_synth_edge") as synth, patch.object(voice, "_to_wav"):
            for i in range(4):
                synth_hindi_edge_candidate("यह तरंग कैसे बदलती है?", "hi-IN-MadhurNeural",
                                           i, self.wav.with_name("take.wav"))
            self.assertEqual([c.args[2] for c in synth.await_args_list], ["+5%", "+9%", "+3%", "+6%"])
            for call in synth.await_args_list:
                self.assertEqual(call.args[1], "hi-IN-MadhurNeural")
                self.assertEqual(call.args[3], "+1Hz")

    def test_fixed_qualification_is_unchanged(self):
        os.environ.update(TTS_FIXED_DELIVERY="1", TTS_DELIVERY_PROFILE="daily_news")
        with production_speech.production_session("hindi", "male", None):
            self.assertEqual(voice._prosody(0, 2, "कैसे?"), ("-6%", "+0Hz"))
