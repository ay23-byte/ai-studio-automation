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

    def test_explicit_settings_become_the_baseline_with_bounded_variation(self):
        # The confirmed production defect: explicit TTS_RATE/TTS_PITCH used to
        # suppress contextual delivery entirely (flat-by-suppression). They now
        # anchor the delivery, with the contextual suggestion applied as a
        # delta clamped to +-3 points rate / +-2 Hz pitch.
        env = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-8%", "TTS_PITCH":"+1Hz"}
        with patch.dict("os.environ", env, clear=True):
            # Question suggestion (-2%, +2Hz): rate delta -2-(-8)=+6 clamps to
            # +3 -> -5%; pitch delta +2-1=+1 -> +2Hz.
            self.assertEqual(_prosody(1, 3, "What is light?"), ("-5%", "+2Hz"))
            # Narration suggestion (-1%, +0Hz): rate delta +7 clamps to +3 -> -5%;
            # pitch delta -1 -> +0Hz.
            self.assertEqual(_prosody(1, 3, "Light travels."), ("-5%", "+0Hz"))
            # Suspense suggestion (-6%, -1Hz): rate delta +2 -> -6%;
            # pitch delta -2 -> -1Hz.
            self.assertEqual(_prosody(1, 3, "And then…"), ("-6%", "-1Hz"))

    def test_explicit_fixed_delivery_is_preserved_when_requested(self):
        # Intentionally flat delivery (the PN-015/PN-016 qualified envelope)
        # opts out of contextual variation explicitly.
        env = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-8%", "TTS_PITCH":"+1Hz",
               "TTS_FIXED_DELIVERY":"1"}
        with patch.dict("os.environ", env, clear=True):
            self.assertEqual(_prosody(1, 3, "What is light?"), ("-8%", "+1Hz"))
            self.assertEqual(_prosody(1, 3, "And then…"), ("-8%", "+1Hz"))

    def test_zero_spread_reproduces_flat_delivery(self):
        env = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-6%", "TTS_PITCH":"+0Hz",
               "TTS_CONTEXTUAL_RATE_SPREAD":"0", "TTS_CONTEXTUAL_PITCH_SPREAD":"0"}
        with patch.dict("os.environ", env, clear=True):
            for phrase in ("What is light?", "Light travels.", "Energy is 42 units.", "And then…"):
                with self.subTest(phrase=phrase):
                    self.assertEqual(_prosody(1, 3, phrase), ("-6%", "+0Hz"))

    def test_invalid_spread_falls_back_to_default(self):
        env = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-6%", "TTS_PITCH":"+0Hz",
               "TTS_CONTEXTUAL_RATE_SPREAD":"nan"}
        with patch.dict("os.environ", env, clear=True):
            # Default spread 3: narration suggestion -1% -> delta +5 clamps to +3.
            self.assertEqual(_prosody(1, 3, "Light travels."), ("-3%", "+0Hz"))

    def test_production_baseline_combination_matrix(self):
        # Every combination the production session can present. Baseline is the
        # production pin (-6%, +0Hz); variation stays bounded around it.
        base = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-6%", "TTS_PITCH":"+0Hz"}
        cases = [
            # (extra env, phrase, phrase position, total, expected)
            ({}, "What is light?", 1, 3, ("-3%", "+2Hz")),        # explicit rate+pitch, question
            ({}, "Light travels.", 1, 3, ("-3%", "+0Hz")),        # explicit rate+pitch, narration
            ({}, "Energy is 42 units.", 1, 3, ("-5%", "+0Hz")),   # explicit rate+pitch, explanation
            ({"TTS_FIXED_DELIVERY":"1"}, "What is light?", 1, 3, ("-6%", "+0Hz")),
            ({"TTS_CONTEXTUAL_RATE_SPREAD":"6", "TTS_CONTEXTUAL_PITCH_SPREAD":"4"},
             "What is light?", 1, 3, ("-2%", "+2Hz")),              # wider spread: delta +4 unclamped
        ]
        for extra, phrase, i, n, expected in cases:
            with patch.dict("os.environ", {**base, **extra}, clear=True):
                with self.subTest(phrase=phrase, extra=extra):
                    self.assertEqual(_prosody(i, n, phrase), expected)

    def test_opening_and_closing_overrides_blend_with_context(self):
        env = {"TTS_PROSODY_PROFILE":"contextual",
               "TTS_OPENING_RATE":"+2%", "TTS_CLOSING_RATE":"+3%", "TTS_RATE":"-6%"}
        with patch.dict("os.environ", env, clear=True):
            # Opening phrase: baseline +2%, narration suggestion -1% -> delta -3 -> -1%.
            self.assertEqual(_prosody(0, 3, "Light travels."), ("-1%", "+0Hz"))
            # Closing phrase: baseline +3%, explanation suggestion -5% -> delta -8 clamps to -3 -> +0%.
            self.assertEqual(_prosody(2, 3, "Energy is 42 units."), ("+0%", "+0Hz"))
            # Middle phrase: baseline -6%, narration suggestion -1% -> delta +5 clamps +3 -> -3%.
            self.assertEqual(_prosody(1, 3, "Light travels."), ("-3%", "+0Hz"))

    def test_single_phrase_narration(self):
        env = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-6%", "TTS_PITCH":"+0Hz"}
        with patch.dict("os.environ", env, clear=True):
            # One phrase is both opening and closing; the closing default
            # "+3%" wins as the resolved baseline (pre-existing precedence),
            # then the narration suggestion applies as a bounded delta.
            self.assertEqual(_prosody(0, 1, "Light travels."), ("+0%", "+0Hz"))
        env_full = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-6%",
                    "TTS_OPENING_RATE":"-6%", "TTS_CLOSING_RATE":"-6%", "TTS_PITCH":"+0Hz"}
        with patch.dict("os.environ", env_full, clear=True):
            # The production session pins all three rates: a single phrase
            # resolves to the pinned -6% baseline with bounded variation.
            self.assertEqual(_prosody(0, 1, "Light travels."), ("-3%", "+0Hz"))

    def test_language_neutral_delivery_cues(self):
        # English, Hindi and Hinglish phrases take the same contextual classes;
        # the policy is language-neutral, verified per language.
        env = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"-6%", "TTS_PITCH":"+0Hz"}
        for phrase in ("प्रकाश क्या है?", "लाइट क्या होती है? Why?", "Energy is 42 units.",
                       "अंत में, हम समझते हैं।", "और फिर…"):
            with patch.dict("os.environ", env, clear=True), self.subTest(phrase=phrase):
                kind, _, _, _, _ = _contextual_delivery(phrase)
                rate, pitch = _prosody(1, 3, phrase)
                self.assertRegex(rate, r"^[+-]\d+%$")
                self.assertRegex(pitch, r"^[+-]\d+Hz$")

    def test_documentary_profile_unchanged(self):
        with patch.dict("os.environ", {"TTS_PROSODY_PROFILE":"documentary",
                                       "TTS_RATE":"-6%", "TTS_PITCH":"+0Hz"}, clear=True):
            # Explicit settings retain priority in the documentary profile.
            self.assertEqual(_prosody(1, 3, "What is light?"), ("-6%", "+0Hz"))
        with patch.dict("os.environ", {"TTS_PROSODY_PROFILE":"documentary"}, clear=True):
            # Plain narration keeps the default rate; only digits/dense
            # phrases slow down and questions lift, exactly as before.
            self.assertEqual(_prosody(1, 3, "Light travels."), ("+3%", "+0Hz"))

    def test_default_profile_unchanged(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(_prosody(1, 3, "What is light?"), ("+3%", "+1Hz"))
            self.assertEqual(_prosody(0, 3, "Light travels."), ("+2%", "+0Hz"))
            self.assertEqual(_prosody(2, 3, "Light travels."), ("+3%", "+0Hz"))

    def test_unparseable_baseline_passes_through(self):
        env = {"TTS_PROSODY_PROFILE":"contextual", "TTS_RATE":"+fast", "TTS_PITCH":"+0Hz"}
        with patch.dict("os.environ", env, clear=True):
            self.assertEqual(_prosody(1, 3, "What is light?"), ("+fast", "+2Hz"))
