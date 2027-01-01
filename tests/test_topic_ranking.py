"""Topic selection ordering: default file order is unchanged; the SEO editorial mode is opt-in and paid-free."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import config, seo_signals, topics


class _Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.queue = self.root / "topics.json"
        for item in (patch.object(config, "STATE_DIR", self.root / "state"),
                     patch.object(config, "LOG_DIR", self.root / "logs"),
                     patch("core.dedupe.known_titles_from_db", return_value=[])):
            item.start()
            self.addCleanup(item.stop)

    def queue_of(self, items):
        self.queue.write_text(json.dumps(items), encoding="utf-8")

    def pick(self, mode=None):
        env = dict(os.environ)
        env.pop("STUDIO_TOPIC_RANKING", None)
        if mode is not None:
            env["STUDIO_TOPIC_RANKING"] = mode
        with patch.dict(os.environ, env, clear=True):
            _, item = topics.next_topic("shorts", self.queue)
        return item


class DefaultOrderTests(_Sandbox):
    def test_default_keeps_file_order_even_when_a_later_topic_scores_higher(self):
        self.queue_of([{"title": "Plain first topic"},
                       {"title": "Strong later topic", "educational_value": 1.0, "timeliness": 1.0}])
        self.assertEqual(self.pick()["title"], "Plain first topic")

    def test_explicit_file_order_matches_default(self):
        self.queue_of([{"title": "Alpha"}, {"title": "Beta", "educational_value": 0.9}])
        self.assertEqual(self.pick("file_order")["title"], "Alpha")

    def test_mode_defaults_and_rejects_unknown_values(self):
        self.assertEqual(topics.ranking_mode({}), "file_order")
        self.assertEqual(topics.ranking_mode({"STUDIO_TOPIC_RANKING": " SEO_EDITORIAL "}), "seo_editorial")
        with self.assertRaises(ValueError):
            topics.ranking_mode({"STUDIO_TOPIC_RANKING": "paid_demand"})


class SeoEditorialModeTests(_Sandbox):
    def test_higher_editorial_score_is_selected(self):
        self.queue_of([{"title": "Plain first topic"},
                       {"title": "Strong later topic", "educational_value": 0.9, "audience_relevance": 0.9}])
        self.assertEqual(self.pick("seo_editorial")["title"], "Strong later topic")

    def test_unscored_entries_keep_file_order(self):
        self.queue_of([{"title": "Zeta first"}, {"title": "Alpha second"}, {"title": "Mid third"}])
        self.assertEqual(self.pick("seo_editorial")["title"], "Zeta first")

    def test_ties_keep_file_position(self):
        self.queue_of([{"title": "Same one", "educational_value": 0.5},
                       {"title": "Same two", "educational_value": 0.5}])
        self.assertEqual(self.pick("seo_editorial")["title"], "Same one")

    def test_never_calls_a_paid_service(self):
        self.queue_of([{"title": "Only topic", "educational_value": 0.7}])
        with patch.object(seo_signals, "fetch_search_volume", side_effect=AssertionError("paid call")) as paid:
            self.assertEqual(self.pick("seo_editorial")["title"], "Only topic")
        paid.assert_not_called()

    def test_duplicate_top_scorer_is_skipped_and_next_eligible_chosen(self):
        self.queue_of([{"title": "Ohm's law explained", "educational_value": 1.0},
                       {"title": "Fresh unrelated subject", "educational_value": 0.2}])
        with patch("core.topics.dedupe.find_duplicate",
                   side_effect=lambda kind, title, **kw: {"match": "Ohm's law", "layer": "title"}
                   if title.startswith("Ohm") else None):
            picked = self.pick("seo_editorial")
        self.assertEqual(picked["title"], "Fresh unrelated subject")
        saved = {t["title"]: t for t in json.loads(self.queue.read_text(encoding="utf-8"))}
        self.assertTrue(saved["Ohm's law explained"].get("skipped"))

    def test_done_and_unapproved_entries_are_never_ranked_in(self):
        self.queue_of([{"title": "Done", "done": True, "educational_value": 1.0},
                       {"title": "Rejected", "approved": False, "educational_value": 1.0},
                       {"title": "Eligible", "educational_value": 0.1}])
        self.assertEqual(self.pick("seo_editorial")["title"], "Eligible")


class EditorialScoreTests(unittest.TestCase):
    def test_no_signals_scores_zero(self):
        self.assertEqual(seo_signals.editorial_score({"title": "Bare"}), 0.0)

    def test_invalid_signal_is_rejected(self):
        with self.assertRaises(ValueError):
            seo_signals.editorial_score({"title": "Bad", "educational_value": 1.5})

    def test_booleans_are_not_signals(self):
        self.assertEqual(seo_signals.editorial_score({"title": "Bool", "educational_value": True}), 0.0)


if __name__ == "__main__":
    unittest.main()
