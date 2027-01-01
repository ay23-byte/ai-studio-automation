import unittest
from unittest.mock import patch

from core.subtitle_translation import shorts_subtitle_language, translate_short_subtitles


class EnglishShortSubtitleTests(unittest.TestCase):
    @patch("core.subtitle_translation._ask_gemini")
    def test_translates_captions_labels_hook_and_cta_without_changing_timing(self, ask):
        ask.return_value = (
            '{"translations":['
            '{"id":0,"text":"The river is changing."},'
            '{"id":1,"text":"A changing landscape"},'
            '{"id":2,"text":"Why is this happening?"},'
            '{"id":3,"text":"Follow for more science"}]}'
        )
        captions = [(1.25, 3.5, "नदी बदल रही है।")]
        labels = [(0.0, 1.25, "बदलता परिदृश्य")]
        result = translate_short_subtitles(
            captions, labels, "ऐसा क्यों हो रहा है?", "और जानने के लिए फॉलो करें",
            source_language="hinglish")
        translated, translated_labels, hook, cta, report = result
        self.assertEqual(translated, [(1.25, 3.5, "The river is changing.")])
        self.assertEqual(translated_labels, [(0.0, 1.25, "A changing landscape")])
        self.assertEqual(hook, "Why is this happening?")
        self.assertEqual(cta, "Follow for more science")
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["mode"], "translated")

    @patch("core.subtitle_translation._ask_gemini")
    def test_english_narration_does_not_call_translation_provider(self, ask):
        captions, labels, hook, cta, report = translate_short_subtitles(
            [(0, 2, "The experiment begins.")], [], "Watch closely", "Follow for more",
            source_language="english")
        ask.assert_not_called()
        self.assertEqual(captions[0][2], "The experiment begins.")
        self.assertEqual(report["mode"], "already_target_language")

    @patch("core.subtitle_translation._ask_gemini")
    def test_hinglish_narration_with_already_english_captions_does_not_need_translation(self, ask):
        captions, labels, hook, cta, report = translate_short_subtitles(
            [(0, 2, "The river is changing.")], [], "What happens next?",
            "Follow for more science", source_language="hinglish")
        ask.assert_not_called()
        self.assertEqual(captions[0][2], "The river is changing.")
        self.assertEqual(report["mode"], "already_target_language")

    @patch("core.subtitle_translation._ask_gemini")
    def test_rejects_latin_script_hinglish_left_in_english_subtitles(self, ask):
        ask.return_value = '{"translations":[{"id":0,"text":"Yeh gaon ab dheere dheere badal raha hai aur log"}]}'
        with self.assertRaisesRegex(RuntimeError, "not English"):
            translate_short_subtitles([(0, 2, "यह गाँव बदल रहा है")], [], source_language="hindi")

    def test_channel_shorts_default_to_english_subtitles(self):
        self.assertEqual(shorts_subtitle_language(), "english")

    def test_non_english_subtitles_are_blocked_by_default_policy(self):
        with self.assertRaisesRegex(ValueError, "English only"):
            shorts_subtitle_language("hinglish")


if __name__ == "__main__":
    unittest.main()


class HinglishFirstClassSubtitleTests(unittest.TestCase):
    """Mission 02 item 7: Hinglish captions must be a real production path.

    The restriction was never editorial policy alone. Asking for Hinglish captions
    raised ValueError, and even when the gate was lifted the caption text was sent
    to a language model to be "translated" into the language it was already
    written in -- so a key-free build could not produce a Hinglish Short at all.
    """

    MIXED = [(0.0, 1.5, "दो coils, one shared iron core.")]
    LABELS = [(0.0, 1.5, "field induces voltage, दूसरी coil में.")]
    ROMAN = [(0.0, 1.5, "Do coils ek iron core mein hai, aur field badalta rehta hai.")]

    @patch("core.subtitle_translation._ask_gemini")
    def test_mixed_script_captions_need_no_provider(self, ask):
        captions, labels, hook, cta, report = translate_short_subtitles(
            self.MIXED, self.LABELS, "यह कैसे work करता है?", "और जानने के लिए follow करें",
            target_language="hinglish", source_language="hinglish")
        ask.assert_not_called()
        self.assertEqual(report["mode"], "already_target_language")
        self.assertEqual(report["target_language"], "hinglish")
        self.assertEqual(report["caption_check"]["status"], "PASS")
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(captions, self.MIXED)
        self.assertEqual(labels, self.LABELS)

    @patch("core.subtitle_translation._ask_gemini")
    def test_roman_script_hinglish_is_also_accepted(self, ask):
        _captions, _labels, _hook, _cta, report = translate_short_subtitles(
            self.ROMAN, [], "", "", target_language="hinglish", source_language="hinglish")
        ask.assert_not_called()
        self.assertEqual(report["mode"], "already_target_language")
        self.assertEqual(report["caption_check"]["status"], "PASS")

    @patch("core.subtitle_translation._ask_gemini")
    def test_english_captions_are_still_offered_to_the_provider(self, ask):
        # Honest limit: this change stops pointless round-trips, it does not
        # invent Hinglish wording that the script never contained.
        ask.return_value = '{"translations":[{"id":0,"text":"Do coils ek core mein hai, aur yeh field hai."}]}'
        translate_short_subtitles([(0.0, 1.5, "Two coils share one iron core.")], [], "", "",
                                  target_language="hinglish", source_language="hinglish")
        ask.assert_called_once()

    def test_the_spoken_language_is_no_longer_refused(self):
        self.assertEqual(shorts_subtitle_language("hinglish", spoken_language="hinglish"), "hinglish")
        self.assertEqual(shorts_subtitle_language("hindi", spoken_language="hindi"), "hindi")
        self.assertEqual(shorts_subtitle_language("source", spoken_language="hinglish"), "source")
        self.assertEqual(shorts_subtitle_language("english", spoken_language="hinglish"), "english")

    def test_the_channel_default_still_refuses_an_unrequested_language(self):
        with self.assertRaises(ValueError) as caught:
            shorts_subtitle_language("hinglish", spoken_language="english")
        self.assertIn("English only", str(caught.exception))
        with self.assertRaises(ValueError):
            shorts_subtitle_language("hinglish")

    def test_policy_any_still_lifts_the_gate(self):
        self.assertEqual(shorts_subtitle_language("hinglish", policy="any"), "hinglish")

    def test_english_behaviour_is_unchanged(self):
        with patch("core.subtitle_translation._ask_gemini") as ask:
            ask.return_value = '{"translations":[{"id":0,"text":"Two coils share one core."}]}'
            _c, _l, _h, _cta, report = translate_short_subtitles(
                self.MIXED, [], "", "", target_language="english", source_language="hinglish")
            ask.assert_called_once()
            self.assertEqual(report["mode"], "translated")
            self.assertEqual(report["caption_check"]["status"], "PASS")

    def test_a_hinglish_request_that_yields_english_captions_is_blocked(self):
        # A provider that ignores the requested language must not be able to ship
        # an English-captioned "Hinglish" short: the final check runs on what the
        # build actually wrote, not on what was asked for.
        with patch("core.subtitle_translation._ask_gemini") as ask:
            ask.return_value = '{"translations":[{"id":0,"text":"Two coils share one core."}]}'
            with self.assertRaises(RuntimeError) as caught:
                translate_short_subtitles(
                    [(0.0, 1.5, "Two coils share one iron core.")], [], "", "",
                    target_language="hinglish", source_language="hinglish")
            self.assertIn("hinglish", str(caught.exception).lower())
            ask.assert_called_once()

    def test_hindi_target_behaviour_is_unchanged(self):
        # Documenting the boundary of this change: no post-translation check was
        # added for a Hindi target, so it must not be claimed as protected.
        with patch("core.subtitle_translation._ask_gemini") as ask:
            ask.return_value = '{"translations":[{"id":0,"text":"दो कुंडलियाँ एक कोर साझा करती हैं।"}]}'
            captions, _l, _h, _c, report = translate_short_subtitles(
                [(0.0, 1.5, "Two coils share one iron core.")], [], "", "",
                target_language="hindi", source_language="english")
            ask.assert_called_once()
            self.assertEqual(report["mode"], "translated")
            self.assertEqual(captions, [(0.0, 1.5, "दो कुंडलियाँ एक कोर साझा करती हैं।")])
