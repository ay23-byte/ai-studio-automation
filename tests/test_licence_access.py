"""Option (c): prefer providers whose licence pages a CI runner can actually read.

The table in ``core/licence_access.py`` is a measurement (docs/audit/licence-page-access.txt),
and the sourcing order of every provider is derived from it. These tests keep the derivation
honest: no provider is dropped, nothing unmeasured is treated as readable, and the still/video
chains follow the measured order rather than a hand-written list.
"""
import unittest
from pathlib import Path
from unittest.mock import patch

from core import images, licence_access


class MeasurementTests(unittest.TestCase):
    def test_every_measurement_carries_its_notes_and_the_evidence_stays_in_the_repo(self):
        self.assertTrue(licence_access.MEASUREMENTS)
        for name, entry in licence_access.MEASUREMENTS.items():
            self.assertIn("notes", entry, name)
            for page in ("item_page", "licence_page"):
                self.assertIn(entry.get(page), (True, False, None), f"{name}/{page}")
        evidence = Path(licence_access.EVIDENCE)
        self.assertTrue(evidence.is_file(), "the measurement must stay readable next to the code")
        self.assertIn("pixabay.com/service/license-summary/", evidence.read_text(encoding="utf-8"))

    def test_a_provider_whose_pages_read_is_settled_live(self):
        self.assertTrue(licence_access.settles_live("Wikimedia Commons"))
        self.assertFalse(licence_access.settles_live("Pixabay"))

    def test_an_unknown_provider_is_unreadable_not_exempt(self):
        self.assertFalse(licence_access.settles_live("Unsplash"))
        self.assertFalse(licence_access.has_captured_evidence_policy("Unsplash"))
        self.assertIsNone(licence_access.measured("Unsplash"))

    def test_ranks_order_readable_first_and_blocked_last(self):
        order = licence_access.order(["Openverse", "Pixabay", "Wikimedia Commons", "Coverr", "Newcomer"])
        self.assertEqual(order, ["Wikimedia Commons", "Coverr", "Newcomer", "Pixabay", "Openverse"])
        self.assertEqual(licence_access.rank("Wikimedia Commons")[0], 0)
        self.assertEqual(licence_access.rank("Pixabay")[0], 2)
        self.assertEqual(licence_access.rank("Openverse")[0], 3)

    def test_order_never_adds_or_drops_a_provider(self):
        names = ["Pixabay", "Wikimedia Commons", "Coverr", "Mixkit", "Something else", "PIXABAY"]
        self.assertEqual(sorted(licence_access.order(names)), sorted(names))


class SourcingTests(unittest.TestCase):
    def test_stills_try_the_readable_provider_first(self):
        self.assertEqual([name for name, _ in images.still_providers()],
                         ["Wikimedia Commons", "Pixabay", "Openverse"])

    def test_stock_video_keeps_the_readable_provider_first(self):
        names = [provider.name for provider in images.stock_providers("a bridge at dusk")]
        self.assertEqual(names, ["Coverr", "Pixabay"])

    def test_a_commons_still_ends_the_search_before_pixabay_is_tried(self):
        calls = []

        def commons(query, path):
            calls.append("commons")
            return True

        def pixabay(query, path):
            calls.append("pixabay")
            return True

        # Every provider in the chain is stubbed: a stub that is missing reaches the live
        # service on a runner and decides the result (run 47842485006 failed exactly so).
        with patch.object(images, "_cloudflare", return_value=False), \
                patch.object(images, "_commons_still", side_effect=commons), \
                patch.object(images, "_pixabay_image", side_effect=pixabay), \
                patch.object(images, "_openverse_still", return_value=False), \
                patch.object(images, "_nvidia_flux_image", return_value=False), \
                patch.object(images, "_pollinations", return_value=False):
            self.assertTrue(images.generate_image("a bridge at dusk", Path("unused.jpg")))
        self.assertEqual(calls, ["commons"])

    def test_a_miss_on_commons_falls_through_to_pixabay(self):
        calls = []

        def commons(query, path):
            calls.append("commons")
            return False

        def pixabay(query, path):
            calls.append("pixabay")
            return True

        with patch.object(images, "_cloudflare", return_value=False), \
                patch.object(images, "_commons_still", side_effect=commons), \
                patch.object(images, "_pixabay_image", side_effect=pixabay), \
                patch.object(images, "_openverse_still", return_value=False), \
                patch.object(images, "_nvidia_flux_image", return_value=False), \
                patch.object(images, "_pollinations", return_value=False):
            self.assertTrue(images.generate_image("a bridge at dusk", Path("unused.jpg")))
        self.assertEqual(calls, ["commons", "pixabay"])

    def test_a_failing_provider_does_not_stop_the_chain(self):
        with patch.object(images, "_cloudflare", return_value=False), \
                patch.object(images, "_commons_still", side_effect=RuntimeError("commons down")), \
                patch.object(images, "_pixabay_image", return_value=False), \
                patch.object(images, "_openverse_still", side_effect=RuntimeError("openverse down")), \
                patch.object(images, "_nvidia_flux_image", return_value=True), \
                patch.object(images, "_pollinations", return_value=False):
            self.assertTrue(images.generate_image("a bridge at dusk", Path("unused.jpg")))


if __name__ == "__main__":
    unittest.main()
