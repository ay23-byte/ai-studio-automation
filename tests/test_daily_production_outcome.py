"""Regression tests for the daily runner's no-video outcomes."""
import unittest
from unittest.mock import patch
from contextlib import ExitStack
import run_daily


class DailyProductionOutcomeTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        def mock(name, **kwargs):
            return stack.enter_context(patch("run_daily." + name, **kwargs))
        mock("sys.argv", new=["run_daily.py", "--format", "shorts"])
        mock("next_topic", return_value=([], None))
        self.provider = mock("_has_script_model", return_value=True)
        mock("send")
        self.pick = mock("topic_queue.pick_fresh_topic")
        self.generate = mock("generate_shorts_script", return_value={"title": "Generated"})
        self.duplicate = mock("dedupe.find_duplicate")
        self.ledger = mock("dedupe.Ledger")
        self.build = mock("_build", return_value=(1, "video.mp4"))

    def test_duplicate_then_fresh_topic_builds(self):
        self.pick.side_effect = [{"topic": "First"}, {"topic": "Second"}]
        self.duplicate.side_effect = [{"match": "Existing"}, None]
        run_daily.main()
        self.assertEqual(self.pick.call_count, 2)
        self.build.assert_called_once()
        self.ledger.return_value.record.assert_called_once()

    def test_duplicate_attempts_are_bounded(self):
        self.pick.return_value = {"topic": "First"}
        self.duplicate.return_value = {"match": "Existing"}
        with self.assertRaisesRegex(ValueError, "Three generated scripts"):
            run_daily.main()
        self.assertEqual(self.pick.call_count, 3)
        self.build.assert_not_called()

    def test_no_eligible_topic_fails_explicitly(self):
        self.pick.return_value = None
        with self.assertRaisesRegex(ValueError, "No eligible fresh topic"):
            run_daily.main()
        self.build.assert_not_called()

    def test_no_provider_fails_explicitly(self):
        self.provider.return_value = False
        with self.assertRaisesRegex(ValueError, "no configured script provider"):
            run_daily.main()
        self.build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
