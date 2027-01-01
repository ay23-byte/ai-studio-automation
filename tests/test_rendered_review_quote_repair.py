"""A PASS verdict on facts must arrive with the sentence it rests on.

Release run 48001293017 refused build 47998421623 with five scenes marked
`facts: PASS` and `quotes: {}` for every one of them. The receipt was honest about what
happened — nothing could be checked because no sentence was copied back — but a reviewer
that claims a passage and does not produce it is one prompt away from producing it.

These tests pin the bounded second ask: it happens only when a PASS arrived without a quote
and readable source text exists, it asks for exactly those scenes, and it can never turn a
refusal into a pass by itself — the sentence it returns still has to appear word for word in
the source.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import rendered_release_review as reviewer

NOTE = "Reviewed the rendered clip, including the words spoken over it."


def _row(quotes=None, facts="PASS"):
    return {"semantic": {"status": "PASS", "observation": NOTE},
            "audio": {"status": "PASS", "observation": NOTE},
            "captions": {"status": "PASS", "observation": NOTE},
            "assets": {"status": "PASS", "observation": NOTE},
            "facts": {"status": facts, "observation": NOTE},
            "quotes": quotes or {}}


PACKET = {"start_seconds": 0, "scenes": [{"scene_id": "scene-01"}, {"scene_id": "scene-02"}],
          "research": {"sources": [{"source_id": "S1", "url": "https://example.org/one"}]},
          "source_text": {"S1": "The port opened its first railway terminal in 1975."}}


class QuoteRepairTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.video = Path(self._tmp.name) / "clip.mp4"
        self.video.write_bytes(b"review clip")

    def review(self, answers, packet=None):
        calls = []

        def post(parts, model):
            calls.append(parts[0]["text"])
            return dict(answers[min(len(calls), len(answers)) - 1])

        with (patch.object(reviewer, "GEMINI_API_KEY", "test-key"),
              patch.object(reviewer, "_post_review", side_effect=post)):
            result = reviewer._review_clip(self.video, dict(packet or PACKET))
        return result, calls

    def test_a_pass_without_a_quote_is_asked_once_more(self):
        first = {"scenes": {"scene-01": _row(), "scene-02": _row({"S1": "The port opened its first railway terminal in 1975."})}}
        second = {"scenes": {"scene-01": _row({"S1": "The port opened its first railway terminal in 1975."}),
                             "scene-02": _row({"S1": "The port opened its first railway terminal in 1975."})}}
        result, calls = self.review([first, second])

        self.assertEqual(len(calls), 2)
        self.assertIn("scene-01", calls[1])
        self.assertNotIn("scene-02", calls[1])
        self.assertEqual(result["scenes"]["scene-01"]["quotes"],
                         {"S1": "The port opened its first railway terminal in 1975."})
        self.assertEqual(result["_quote_repair"], ["scene-01"])

    def test_no_second_ask_when_every_pass_already_carries_its_sentence(self):
        rows = {"scene-01": _row({"S1": "The port opened its first railway terminal in 1975."}),
                "scene-02": _row({"S1": "The port opened its first railway terminal in 1975."})}
        result, calls = self.review([{"scenes": rows}])

        self.assertEqual(len(calls), 1)
        self.assertNotIn("_quote_repair", result)

    def test_no_second_ask_without_readable_source_text(self):
        packet = {**PACKET, "source_text": {}}
        result, calls = self.review([{"scenes": {"scene-01": _row(), "scene-02": _row()}}], packet=packet)

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["scenes"]["scene-01"]["quotes"], {})

    def test_a_repair_that_still_carries_no_quote_changes_nothing(self):
        first = {"scenes": {"scene-01": _row(), "scene-02": _row()}}
        second = {"scenes": {"scene-01": _row(), "scene-02": _row()}}
        result, calls = self.review([first, second])

        self.assertEqual(len(calls), 2)
        self.assertEqual(result["scenes"]["scene-01"]["quotes"], {})
        self.assertNotIn("_quote_repair", result)

    def test_a_repair_that_marks_the_scene_blocked_is_kept(self):
        # Asked for the sentence, the model withdrew the verdict instead. The stricter answer
        # wins: the scene now blocks facts, which is what it should have said the first time.
        first = {"scenes": {"scene-01": _row(), "scene-02": _row()}}
        second = {"scenes": {"scene-01": _row(facts="BLOCKED")}}
        result, calls = self.review([first, second])

        self.assertEqual(len(calls), 2)
        self.assertEqual(result["scenes"]["scene-01"]["facts"]["status"], "BLOCKED")
        self.assertEqual(result["_quote_repair"], ["scene-01"])

    def test_a_repair_row_that_is_neither_quoted_nor_blocked_changes_nothing(self):
        first = {"scenes": {"scene-01": _row(), "scene-02": _row()}}
        second = {"scenes": {"scene-01": _row()}}
        result, calls = self.review([first, second])

        self.assertEqual(len(calls), 2)
        self.assertEqual(result["scenes"]["scene-01"]["quotes"], {})
        self.assertNotIn("_quote_repair", result)

    def test_the_prompt_states_the_shape_and_the_consequence(self):
        _, calls = self.review([{"scenes": {"scene-01": _row({"S1": "x" * 40}),
                                            "scene-02": _row({"S1": "x" * 40})}}])
        prompt = calls[0]
        self.assertIn('"quotes"', prompt)
        self.assertIn("copied character for character", prompt)
        self.assertIn("must carry at least one such", prompt)


if __name__ == "__main__":
    unittest.main()
