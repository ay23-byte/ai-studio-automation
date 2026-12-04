import unittest
from pathlib import Path

from scripts.qa_news_short import exit_code_for_status


class NewsShortQaExitPolicyTests(unittest.TestCase):
    def test_blocking_failure_fails_workflow(self):
        self.assertEqual(exit_code_for_status("FAIL"), 1)

    def test_review_is_a_human_review_handoff_not_a_ci_failure(self):
        self.assertEqual(exit_code_for_status("REVIEW"), 0)

    def test_pass_succeeds(self):
        self.assertEqual(exit_code_for_status("PASS"), 0)

    def test_unknown_status_fails_closed(self):
        # The report itself retains the explicit human-review requirement.
        self.assertEqual(exit_code_for_status("NOT_RUN"), 1)

    def test_review_workflow_does_not_append_the_test_command_to_qa_arguments(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/daily-news-short-render.yml").read_text()
        self.assertIn("--manifest output/daily_news/rendered/production_manifest.json\n"
                      "          test -s output/daily_news/rendered/qa/technical.json", workflow)


if __name__ == "__main__":
    unittest.main()
