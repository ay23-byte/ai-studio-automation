import os
import unittest
from unittest.mock import patch

from core import voice


class DeliveryProfileTests(unittest.TestCase):
    def test_default_preserves_existing_generation(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(voice._chatterbox_delivery_options("Why?"), {})

    def test_documentary_phrase_profiles(self):
        with patch.dict(os.environ, {"TTS_PROSODY_PROFILE": "documentary"}, clear=True):
            for phrase, value in [("Why?", .60), ("फिर क्या हुआ…", .55),
                                  ("Temperature is 300 K.", .35), ("A quiet morning.", .45)]:
                self.assertEqual(voice._chatterbox_delivery_options(phrase),
                                 {"exaggeration": value})

    def test_explicit_override_and_bounds(self):
        for value in ("nan", "inf", "-1", "2", "invalid"):
            with patch.dict(os.environ, {"TTS_PROSODY_PROFILE":"documentary",
                                         "CHATTERBOX_EXAGGERATION":value}, clear=True):
                with self.assertRaises(ValueError):
                    voice._chatterbox_delivery_options("Hello")
        with patch.dict(os.environ, {"TTS_PROSODY_PROFILE":"documentary",
                                     "CHATTERBOX_EXAGGERATION":".5"}, clear=True):
            self.assertEqual(voice._chatterbox_delivery_options("Hello"), {"exaggeration":.5})

    def test_cache_signature_tracks_delivery_settings(self):
        with patch.dict(os.environ, {}, clear=True):
            original = voice._chatterbox_phrase_signature("Why?", "english")
        with patch.dict(os.environ, {"TTS_PROSODY_PROFILE":"documentary"}, clear=True):
            expressive = voice._chatterbox_phrase_signature("Why?", "english")
        with patch.dict(os.environ, {"TTS_PROSODY_PROFILE":"documentary",
                                     "CHATTERBOX_EXAGGERATION":".4"}, clear=True):
            override = voice._chatterbox_phrase_signature("Why?", "english")
        self.assertEqual(len({original, expressive, override}), 3)
