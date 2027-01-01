import unittest
from unittest.mock import patch

from core import voice


class HinglishChatterboxLanguageTests(unittest.TestCase):
    def test_hindi_dominant_hinglish_phrase_uses_hindi_model(self):
        self.assertEqual(
            voice._chatterbox_language_id("आज हम इस technology को समझेंगे", "hinglish"),
            "hi",
        )

    def test_english_dominant_phrase_uses_english_model(self):
        self.assertEqual(
            voice._chatterbox_language_id("This technology changes the energy system", "hinglish"),
            "en",
        )

    def test_any_devanagari_selects_hindi_even_when_latin_terms_dominate(self):
        phrase = "Quantum sensors और gravitational waves की ultra precise measurement"
        self.assertEqual(voice._chatterbox_language_id(phrase, "hinglish"), "hi")

    def test_hinglish_chunks_split_language_switches_at_sentence_boundaries(self):
        text = (
            "आज हम quantum sensors समझेंगे। "
            "They measure tiny changes in physical systems. "
            "फिर हम इसका practical example देखेंगे।"
        )
        chunks = voice._speech_chunks(text, language="hinglish")
        self.assertEqual(
            [voice._chatterbox_language_id(chunk, "hinglish") for chunk in chunks],
            ["hi", "en", "hi"],
        )
        self.assertEqual(len(chunks), 3)

    def test_mixed_sentence_is_not_split_mid_sentence(self):
        text = "जब quantum sensor काम करता है, तो tiny signals detect होते हैं।"
        chunks = voice._speech_chunks(text, language="hinglish")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(voice._chatterbox_language_id(chunks[0], "hinglish"), "hi")

    def test_explicit_language_overrides_script_detection(self):
        self.assertEqual(voice._chatterbox_language_id("This is English", "hindi"), "hi")
        self.assertEqual(voice._chatterbox_language_id("यह हिंदी है", "english"), "en")

    def test_spoken_hindi_loanwords_and_initialisms_keep_whole_word_boundaries(self):
        text = "आज ISRO की satellite में AI है और NASA का data है।"
        self.assertEqual(voice._chatterbox_spoken_text(text, "hi"),
                         "आज इसरो की सैटेलाइट में ए आई है और नासा का डेटा है।")
        self.assertEqual(voice._chatterbox_spoken_text(text, "en"), text)
        self.assertEqual(voice._chatterbox_spoken_text("dataframe Said", "hi"), "dataframe Said")

    def test_custom_phrase_can_override_a_builtin_pronunciation(self):
        text = voice._apply_pronunciation_map("NASA का data", {"NASA": "एन ए एस ए"})
        self.assertEqual(voice._chatterbox_spoken_text(text, "hi"), "एन ए एस ए का डेटा")

    def test_gps_documentary_terms_are_spelled_for_hindi_synthesis_only(self):
        text = "GPS में Einstein की relativity का असर microseconds में दिखता है।"
        self.assertEqual(
            voice._chatterbox_spoken_text(text, "hi"),
            "जी पी एस में आइंस्टाइन की रिलेटिविटी का असर माइक्रोसेकंड्स में दिखता है।",
        )
        self.assertEqual(voice._chatterbox_spoken_text(text, "en"), text)

    def test_phrase_cache_fingerprint_tracks_actual_language(self):
        hindi = voice._chatterbox_phrase_signature("आज हम technology समझेंगे", "hinglish")
        english = voice._chatterbox_phrase_signature("Today we study technology", "hinglish")
        self.assertNotEqual(hindi, english)

    def test_scientific_context_and_initialisms(self):
        text = "आज quantum mechanics और DNA पर simulation करेंगे।"
        self.assertEqual(voice._chatterbox_spoken_text(text, "hi"),
                         "आज क्वांटम मेकैनिक्स और डी एन ए पर सिम्युलेशन करेंगे।")
        self.assertEqual(voice._chatterbox_spoken_text(text, "en"), text)

    def test_contextual_homograph_only(self):
        self.assertEqual(voice._chatterbox_spoken_text("lead metal और lead the team; use", "hi"),
                         "लेड मेटल और lead the team; use")

    def test_protected_identifiers_and_formulae(self):
        text = "AIभारत AI_data H2O E=mc^2 5GHz https://example.org/AI data@example.org"
        self.assertEqual(voice._chatterbox_spoken_text(text, "hi"), text)


class EdgeScriptChunkTests(unittest.TestCase):
    """Qualified Edge Indic chunking: script-pure phrases for Qwen decode."""

    def test_hinglish_edge_splits_multiword_spans_keeps_singles_embedded(self):
        # Matrix semantics (hinglish_phrases): multi-word English spans decode
        # separately; a single loanword stays in Hindi context.
        text = ("क्या आप जानते हैं कि अंतरिक्ष में gravity कैसे काम करती है? "
                "जब mission launch हुआ।")
        with patch.dict("os.environ", {"TTS_ENGINE": "edge"}):
            pieces = voice._speech_chunks(text, language="hinglish")
        self.assertEqual(" ".join(pieces), " ".join(text.split()))
        self.assertIn("mission launch", pieces)
        self.assertNotIn("gravity", pieces)
        self.assertTrue(any("gravity" in piece and "काम" in piece for piece in pieces))

    def test_pronunciation_map_validation_is_strict(self):
        parse = voice.parse_pronunciation_map
        self.assertEqual(parse(""), {})
        self.assertEqual(parse('{"GPU": "G P U"}'), {"GPU": "G P U"})
        for invalid in ("{not json", '["GPU"]', '{"GPU": 3}', "{'GPU': 'x'}"):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "TTS_PRONUNCIATION_MAP"):
                    parse(invalid)
        with patch.dict("os.environ", {"TTS_PRONUNCIATION_MAP": "{broken"}):
            with self.assertRaisesRegex(ValueError, "not valid JSON"):
                voice._apply_pronunciation_map("GPU ships today")

    def test_matrix_split_explicit_override_beats_env(self):
        # Verification must reproduce synthesis-time segmentation from the
        # recorded engine, not ambient env (packaging runs without it).
        text = "यह पानी telemetry data के साथ गरम होता है।"
        with patch.dict("os.environ", {"TTS_ENGINE": ""}):
            self.assertIn("telemetry data",
                          voice._speech_chunks(text, language="hindi", matrix_split=True))
        with patch.dict("os.environ", {"TTS_ENGINE": "edge"}):
            self.assertEqual(len(voice._speech_chunks(
                text, language="hindi", matrix_split=False)), 1)

    def test_hindi_edge_splits_multiword_latin_phrases(self):
        text = "यह पानी telemetry data के साथ गरम होता है।"
        with patch.dict("os.environ", {"TTS_ENGINE": "edge"}):
            pieces = voice._speech_chunks(text, language="hindi")
        self.assertIn("telemetry data", pieces)
        self.assertEqual(" ".join(pieces), " ".join(text.split()))

    def test_hindi_edge_applies_conditional_clause_split(self):
        text = ("यदि आप किसी धातु का तापमान धीरे धीरे बहुत अधिक बढ़ाएंगे "
                "तो वह फैल जाएगी और उसकी लंबाई भी बढ़ जाएगी।")
        with patch.dict("os.environ", {"TTS_ENGINE": "edge"}):
            pieces = voice._speech_chunks(text, language="hindi")
        self.assertEqual(len(pieces), 2)
        self.assertEqual(" ".join(pieces), " ".join(text.split()))

    def test_edge_split_isolates_clause_final_aap_before_english(self):
        text = "ध्यान से देखिए आप mission scientists से मिलिए।"
        with patch.dict("os.environ", {"TTS_ENGINE": "edge"}):
            pieces = voice._speech_chunks(text, language="hinglish")
        self.assertIn("आप", pieces)
        self.assertEqual(" ".join(pieces), " ".join(text.split()))

    def test_edge_split_keeps_authored_pause_on_break_piece(self):
        text = "आज हम gravity समझेंगे। यह बहुत रोचक है।"
        with patch.dict("os.environ", {"TTS_ENGINE": "edge"}):
            rows = voice._paced_chunks(text, language="hinglish", breaks={4: 1.5})
        self.assertEqual(" ".join(c for c, _ in rows), " ".join(text.split()))
        self.assertEqual([p for _, p in rows if p], [1.5])
        paused = [c for c, p in rows if p][0]
        self.assertTrue(paused.endswith("समझेंगे।"), paused)

    def _edge_capture(self, text, env):
        import asyncio
        import tempfile
        from pathlib import Path

        captured = []

        class FakeCommunicate:
            def __init__(self, spoken, voice, rate=None, pitch=None):
                captured.append(spoken)

            async def save(self, path):
                Path(path).write_bytes(b"mp3-bytes")

        fake = type("FakeEdgeModule", (), {"Communicate": FakeCommunicate})()
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", env), \
                patch.object(voice, "_edge_module", return_value=fake):
            asyncio.run(voice._synth_edge(
                text, "hi-IN-MadhurNeural", "-6%", "+0Hz", Path(tmp) / "x.mp3"))
        return captured

    def test_edge_synth_respells_loanwords_under_policy(self):
        captured = self._edge_capture(
            "यह whip की आवाज़ है और drop देखा।",
            {"STUDIO_HINDI_TTS_PRONUNCIATION_POLICY": "nasal-mark"})
        self.assertEqual(len(captured), 1)
        self.assertIn("व्हिप", captured[0])
        self.assertIn("ड्रॉप", captured[0])
        self.assertNotIn("whip", captured[0])
        self.assertNotIn("drop", captured[0])

    def test_edge_synth_without_policy_keeps_authored_text(self):
        captured = self._edge_capture(
            "यह whip की आवाज़ है।",
            {"STUDIO_HINDI_TTS_PRONUNCIATION_POLICY": ""})
        self.assertEqual(captured, ["यह whip की आवाज़ है।"])

    def test_non_edge_chunking_unchanged(self):
        text = "जब quantum sensor काम करता है, तो tiny signals detect होते हैं।"
        with patch.dict("os.environ", {"TTS_ENGINE": "chatterbox"}):
            self.assertEqual(len(voice._speech_chunks(text, language="hinglish")), 1)
            hindi = ("यदि आप किसी धातु का तापमान धीरे धीरे बहुत अधिक बढ़ाएंगे "
                     "तो वह फैल जाएगी और उसकी लंबाई भी बढ़ जाएगी।")
            self.assertEqual(len(voice._speech_chunks(hindi, language="hindi")), 1)
        with patch.dict("os.environ", {"TTS_ENGINE": "edge"}):
            self.assertGreater(len(voice._speech_chunks(text, language="hinglish")), 1)


if __name__ == "__main__":
    unittest.main()
