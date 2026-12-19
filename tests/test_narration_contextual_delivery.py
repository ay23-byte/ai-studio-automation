import unittest
from unittest.mock import patch
from core.voice import _contextual_delivery, _chatterbox_delivery_options, _pause_after, _prosody


class ContextualDeliveryTests(unittest.TestCase):
    def test_multilingual_cues(self):
        for phrase, expected in (
            ("What is light?", "question"),
            ("प्रकाश क्या है?", "question"),
            ("And then…", "suspense"),
            ("Energy is 42 units.", "explanation"),
            ("अंत में, हम समझते हैं।", "conclusion"),
            ("Light travels.", "narration"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(_contextual_delivery(phrase)[0], expected)

    def test_profile_is_opt_in(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(_chatterbox_delivery_options("What is light?"), {})
            normal = _pause_after("What is light?")
        with patch.dict("os.environ", {"TTS_PROSODY_PROFILE":"contextual"}, clear=True):
            self.assertEqual(_chatterbox_delivery_options("What is light?"), {"exaggeration":0.55})
            self.assertGreater(_pause_after("What is light?"), normal)
            self.assertEqual(_prosody(1, 3, "What is light?"), ("-2%", "+2Hz"))

    def test_explicit_settings_remain_authoritative(self):
        with patch.dict("os.environ", {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-8%", "TTS_PITCH":"+1Hz", "CHATTERBOX_EXAGGERATION":"0.4"}, clear=True):
            self.assertEqual(_prosody(1, 3, "What is light?"), ("-8%", "+1Hz"))
            self.assertEqual(_chatterbox_delivery_options("What is light?"), {"exaggeration":0.4})
