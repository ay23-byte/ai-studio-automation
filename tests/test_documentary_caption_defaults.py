import unittest
from unittest.mock import patch

from core import subtitle_translation as captions


class SourceCaptionTests(unittest.TestCase):
    @patch.object(captions, "_ask_gemini", side_effect=AssertionError("unexpected translation"))
    def test_permitted_default_preserves_source(self, translate):
        for language, text in (("hindi", "आज का सवाल क्या है?"),
                               ("hinglish", "Aaj ka question kya hai?"),
                               ("english", "What is today's question?")):
            with self.subTest(language=language):
                target = captions.documentary_subtitle_language(None, policy="any")
                self.assertEqual(target, "source")
                timings = [(0.125, 2.625, text)]
                actual = captions.translate_longform_subtitles(
                    timings, [{"title": text}], target_language=target, source_language=language)
                self.assertEqual(actual, (timings, [text]))
        translate.assert_not_called()

    def test_explicit_request_and_existing_channel_default(self):
        self.assertEqual(captions.documentary_subtitle_language("english", policy="any"), "english")
        self.assertEqual(captions.documentary_subtitle_language(None, policy="english_only"), "english")
