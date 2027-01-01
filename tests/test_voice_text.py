import sys
import types
import unittest

# Sentence-splitting tests do not need the Edge TTS network client.
sys.modules.setdefault("edge_tts", types.ModuleType("edge_tts"))
from core.voice import _sentences, _speech_chunks


class VoiceTextTests(unittest.TestCase):
    def test_splits_hindi_and_english_sentence_boundaries(self):
        text = "पहला वाक्य। दूसरा वाक्य! Third sentence. Fourth?"
        self.assertEqual(
            _sentences(text),
            ["पहला वाक्य।", "दूसरा वाक्य!", "Third sentence.", "Fourth?"],
        )

    def test_collapses_extra_whitespace(self):
        self.assertEqual(_sentences("पहला।   दूसरा।\nतीसरा।"),
                         ["पहला।", "दूसरा।", "तीसरा।"])

    def test_speech_chunks_respect_maximum_length(self):
        chunks = _speech_chunks("एक। दूसरा। तीसरा।", max_chars=8)
        self.assertEqual(chunks, ["एक।", "दूसरा।", "तीसरा।"])

    def test_pause_length_matches_spoken_punctuation(self):
        from core.voice import _pause_after
        self.assertGreater(_pause_after("Really?"), _pause_after("A short phrase,"))
        self.assertGreater(_pause_after("A sentence।"), _pause_after("A short phrase"))

    def test_pronunciation_map_replaces_whole_words_case_insensitively(self):
        from core.voice import _apply_pronunciation_map
        self.assertEqual(
            _apply_pronunciation_map("OpenAI helps AI.", {"OpenAI": "Open A I"}),
            "Open A I helps AI.",
        )

    def test_pronunciation_map_does_not_replace_inside_words(self):
        from core.voice import _apply_pronunciation_map
        self.assertEqual(
            _apply_pronunciation_map("AIndia and India", {"India": "In-dee-ah"}),
            "AIndia and In-dee-ah",
        )

    def test_pronunciation_map_is_non_cascading(self):
        from core.voice import _apply_pronunciation_map
        self.assertEqual(_apply_pronunciation_map("OpenAI and AI", {"OpenAI": "Open AI", "AI": "ए आई"}),
                         "Open AI and ए आई")

    def test_unicode_word_boundaries(self):
        from core.voice import _apply_pronunciation_map
        self.assertEqual(_apply_pronunciation_map("भारत भारतीय भारत। AIभारत AI", {"भारत": "इंडिया", "AI": "ए आई"}),
                         "इंडिया भारतीय इंडिया। AIभारत ए आई")

    def test_longest_phrase_and_invalid_values(self):
        from core.voice import _apply_pronunciation_map
        self.assertEqual(_apply_pronunciation_map("quantum physics, physics, data",
                         {"quantum physics": "क्वांटम फ़िज़िक्स", "physics": "फ़िज़िक्स", "data": None}),
                         "क्वांटम फ़िज़िक्स, फ़िज़िक्स, data")

    def test_quoted_punctuation_and_ellipsis(self):
        import os
        from unittest.mock import patch
        from core.voice import _pause_after
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_pause_after("क्या हुआ?”"), .30)
            self.assertEqual(_pause_after("फिर क्या हुआ…"), .38)
            self.assertEqual(_pause_after("समाप्त॥"), .26)

    def test_invalid_pause_scale(self):
        import os
        from unittest.mock import patch
        from core.voice import _pause_after
        for value in ("nan", "inf", "invalid"):
            with patch.dict(os.environ, {"TTS_PAUSE_SCALE": value}, clear=True):
                self.assertEqual(_pause_after("Sentence."), .26)

    def test_documentary_prosody_preserves_explicit_settings(self):
        import os
        from unittest.mock import patch
        from core.voice import _prosody
        with patch.dict(os.environ, {"TTS_PROSODY_PROFILE": "documentary"}, clear=True):
            self.assertEqual(_prosody(1, 3, "यह 300 K पर होता है।"), ("-3%", "+0Hz"))
            self.assertEqual(_prosody(1, 3, "क्यों?”"), ("-1%", "+2Hz"))
        with patch.dict(os.environ, {"TTS_PROSODY_PROFILE": "documentary", "TTS_RATE": "+5%", "TTS_PITCH": "-2Hz"}, clear=True):
            self.assertEqual(_prosody(1, 3, "Why 300 K?"), ("+5%", "-2Hz"))


if __name__ == "__main__":
    unittest.main()
