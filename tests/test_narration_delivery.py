"""Mission 03 item 9: delivery intents are named, matched to the engine, and inert-safe."""
import os
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import narration_delivery as delivery

PHRASES = [
    "Light travels.",
    "What is light?",
    "And then…",
    "Look at this!",
    "In conclusion, orbit holds.",
    "निष्कर्षतः कक्षा स्थिर रहती है।",
    "Energy is 42 units.",
    ("The mirror was flawed in 1990 after deployment, and the team had to redesign the whole "
     "support structure because a single actuator had been specified against the wrong thermal "
     "model, which nobody noticed for years."),
]


class IntentVocabularyTests(unittest.TestCase):
    def test_all_six_mission_intents_are_named(self):
        for intent in ("curiosity", "suspense", "serious_explanation", "educational_clarity",
                       "documentary_storytelling", "neutral_news_reporting"):
            self.assertIn(intent, delivery.INTENTS, intent)

    def test_every_intent_declares_availability_and_a_basis(self):
        for name, entry in delivery.INTENTS.items():
            self.assertIn("available", entry, name)
            self.assertTrue(str(entry.get("basis", "")).strip(), f"{name} has no basis")

    def test_an_unavailable_intent_has_no_envelope(self):
        # The honest failure mode: a mission-named intent the engine cannot
        # deliver is reported as unavailable, never approximated by a lookup
        # that would make a report claim coverage it does not have.
        for name in delivery.unavailable_intents():
            self.assertIsNone(delivery.envelope(name), name)
            self.assertIsNone(delivery.INTENTS[name]["envelope"], name)

    def test_curiosity_and_educational_clarity_are_reported_unavailable(self):
        self.assertIn("curiosity", delivery.unavailable_intents())
        self.assertIn("educational_clarity", delivery.unavailable_intents())

    def test_suspense_serious_and_documentary_are_delivered_today(self):
        for name in ("suspense", "serious_explanation", "documentary_storytelling",
                     "neutral_news_reporting"):
            self.assertIn(name, delivery.available_intents(), name)
            self.assertIsInstance(delivery.envelope(name), dict, name)


class EngineAgreementTests(unittest.TestCase):
    """The resolver must describe the engine, not a private theory of it."""

    def test_cue_detection_matches_contextual_delivery_exactly(self):
        from core.voice import _contextual_delivery
        for phrase in PHRASES:
            with self.subTest(phrase=phrase[:32]):
                self.assertEqual(_contextual_delivery(phrase)[0], delivery.cue_for(phrase))

    def test_envelopes_are_the_numbers_the_engine_uses(self):
        from core.voice import _contextual_delivery
        for phrase in PHRASES:
            _cue, intensity, rate, pitch, _pause = _contextual_delivery(phrase)
            entry = delivery.envelope(delivery.intent_for(phrase))
            with self.subTest(phrase=phrase[:32]):
                self.assertIsNotNone(entry, phrase[:32])
                self.assertEqual(entry["rate"], rate)
                self.assertEqual(entry["pitch"], pitch)
                self.assertEqual(entry["intensity"], intensity)

    def test_resolve_is_deterministic(self):
        first = delivery.resolve("What is light?", profile="general_shorts", position=1, total=3)
        second = delivery.resolve("What is light?", profile="general_shorts", position=1, total=3)
        self.assertEqual(first, second)

    def test_phrase_digest_identifies_the_row(self):
        row = delivery.resolve("Light travels.")
        self.assertEqual(len(row["phrase_sha256"]), 16)
        self.assertNotEqual(row["phrase_sha256"], delivery.resolve("Light travelled.")["phrase_sha256"])


class ProfileHonestyTests(unittest.TestCase):
    def test_declared_profiles_that_do_nothing_are_reported_as_such(self):
        # Every production workflow sets one of these. Two of them have no
        # acoustic effect, and pretending otherwise would be the exact kind of
        # silent claim this mission exists to remove.
        self.assertFalse(delivery.profile_is_consulted("general_shorts"))
        self.assertFalse(delivery.profile_is_consulted("daily_news"))
        self.assertTrue(delivery.profile_is_consulted("longform_documentary"))

    def test_each_pipeline_profile_names_the_intent_it_targets(self):
        self.assertEqual(delivery.profile_for("general_shorts")["intent"], "curiosity")
        self.assertEqual(delivery.profile_for("daily_news")["intent"], "neutral_news_reporting")
        self.assertEqual(delivery.profile_for("longform_documentary")["intent"],
                         "documentary_storytelling")

    def test_the_shorts_profile_targets_an_unavailable_intent(self):
        # make_shorts.yml declares general_shorts, whose intent the engine
        # cannot currently deliver. Surfaced, not hidden.
        profile = delivery.profile_for("general_shorts")
        self.assertIn(profile["intent"], delivery.unavailable_intents())

    def test_unknown_profile_is_reported_not_defaulted_silently(self):
        row = delivery.profile_for("cinematic_warm")
        self.assertIsNone(row["intent"])
        self.assertIn("unrecognised", str(row["note"]))

    def test_resolve_carries_the_declared_profile_state(self):
        row = delivery.resolve("Light travels.", profile="daily_news")
        self.assertEqual(row["declared_profile"], "daily_news")
        self.assertEqual(row["declared_profile_intent"], "neutral_news_reporting")
        self.assertFalse(row["declared_profile_acoustic"])


class VoiceIntegrationTests(unittest.TestCase):
    def test_rows_are_produced_for_every_phrase(self):
        from core.voice import _delivery_intent_rows
        rows = _delivery_intent_rows(PHRASES, language="english")
        self.assertEqual(len(rows), len(PHRASES))
        for row in rows:
            self.assertIn("cue", row)
            self.assertIn("intent", row)
            self.assertNotIn("error", row)

    def test_observability_failure_cannot_break_synthesis(self):
        from core.voice import _delivery_intent_rows
        with mock.patch("src.narration_delivery.resolve",
                                 side_effect=RuntimeError("injected")):
            rows = _delivery_intent_rows(["Light travels."], language="english")
        self.assertEqual(len(rows), 1)
        self.assertIn("error", rows[0])

    def test_report_documented_the_notice(self):
        row = delivery.report("And then…", profile="longform_documentary")
        self.assertEqual(row["intent"], "suspense")
        self.assertIn("unavailable_intents", row)
        self.assertIn("certifies", row["notice"])


if __name__ == "__main__":
    unittest.main()
