"""Regression tests for the daily runner's no-video outcomes."""
import unittest
import unittest.mock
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


class QueuedTopicDuplicateTests(unittest.TestCase):
    """A queued topic whose generated script repeats earlier work is skipped, not built."""

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        def mock(name, **kwargs):
            return stack.enter_context(patch("run_daily." + name, **kwargs))
        mock("sys.argv", new=["run_daily.py", "--format", "shorts"])
        mock("_has_script_model", return_value=True)
        mock("send")
        self.next_topic = mock("next_topic")
        self.generate = mock("generate_shorts_script")
        self.duplicate = mock("dedupe.find_duplicate")
        mock("dedupe.Ledger")
        self.build = mock("_build", return_value=(1, "video.mp4"))
        self.mark_done = mock("mark_done")
        self.update = mock("topic_queue.update_topic")
        mock("topic_queue.remaining", return_value=10)

    def _queued(self, *names):
        return [{"title": name, "topic": name, "category": "physics"} for name in names]

    def test_duplicate_queued_topic_is_skipped_and_next_one_builds(self):
        first, second = self._queued("Alpha", "Beta")
        self.next_topic.side_effect = [([first, second], first), ([first, second], second)]
        self.generate.side_effect = [{"title": "Alpha Repeat"}, {"title": "Beta Fresh"}]
        self.duplicate.side_effect = [{"match": "Alpha Repeat", "layer": "database"}, None]
        run_daily.main()
        self.build.assert_called_once()
        self.assertEqual(self.build.call_args.args[0]["title"], "Beta Fresh")
        self.update.assert_any_call("Alpha", skipped=True,
                                    skip_reason=unittest.mock.ANY)
        self.mark_done.assert_called_once()
        self.assertEqual(self.mark_done.call_args.args[1]["title"], "Beta")

    def test_queued_duplicates_are_bounded_to_three_scripts(self):
        topics = self._queued("A", "B", "C", "D")
        self.next_topic.side_effect = [(topics, topics[0]), (topics, topics[1]),
                                       (topics, topics[2]), (topics, topics[3])]
        self.generate.side_effect = [{"title": f"{n} repeat"} for n in "ABCD"]
        self.duplicate.return_value = {"match": "old", "layer": "database"}
        with self.assertRaisesRegex(ValueError, "3 queued topics produced duplicate scripts"):
            run_daily.main()
        self.assertEqual(self.generate.call_count, 3, "generation must stop at the bound")
        self.build.assert_not_called()
        self.mark_done.assert_not_called()

    def test_duplicate_with_no_eligible_topic_left_builds_nothing(self):
        only = self._queued("Alpha")[0]
        self.next_topic.side_effect = [([only], only), ([only], None)]
        self.generate.return_value = {"title": "Alpha Repeat"}
        self.duplicate.return_value = {"match": "Alpha Repeat", "layer": "database"}
        with self.assertRaisesRegex(ValueError, "no eligible topic remains"):
            run_daily.main()
        self.build.assert_not_called()
        self.mark_done.assert_not_called()

    def test_unique_queued_script_builds_without_retry(self):
        only = self._queued("Gamma")[0]
        self.next_topic.side_effect = [([only], only)]
        self.generate.return_value = {"title": "Gamma"}
        self.duplicate.return_value = None
        run_daily.main()
        self.build.assert_called_once()
        self.assertEqual(self.next_topic.call_count, 1)
        self.mark_done.assert_called_once()


if __name__ == "__main__":
    unittest.main()
