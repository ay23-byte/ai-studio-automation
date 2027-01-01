"""The clip review must survive what the Gemini API actually does.

Measured on build run 47817243073: the review's single bare request died on
``503 ... gemini-3.8-flash``, so the whole rendered review errored and no daily Short could
ever be certified. The repository already answers this in ``core.gemini`` (model chain,
failure classification, backoff). These tests pin that the review uses it, with the same
prompt and the same required verdicts.
"""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import tempfile

from core import gemini as gemini_policy
from core import rendered_release_review as reviewer

PACKET = {"start_seconds": 0, "scenes": [{"scene_id": "scene-01"}], "research": {}}
GOOD = {"scenes": {"scene-01": {"semantic": {"status": "PASS", "observation": "ok"}}}}


class _Response:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload


def _payload(body: dict):
    return {"candidates": [{"finishReason": "STOP",
                            "content": {"parts": [{"text": json.dumps(body)}]}}]}


class TransportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.clip = Path(self._tmp.name) / "clip.mp4"
        self.clip.write_bytes(b"clip")
        patcher = patch.object(reviewer, "GEMINI_API_KEY", "test-key")
        patcher.start()
        self.addCleanup(patcher.stop)
        models = patch.object(reviewer, "GEMINI_MODEL", "primary-model")
        models.start()
        self.addCleanup(models.stop)
        fallbacks = patch.object(reviewer, "GEMINI_FALLBACK_MODELS", ["fallback-model"])
        fallbacks.start()
        self.addCleanup(fallbacks.stop)
        sleep = patch.object(reviewer.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def test_a_temporary_server_error_is_retried_before_succeeding(self):
        responses = [_Response(503, text="unavailable"), _Response(200, _payload(GOOD))]
        with patch.object(reviewer.requests, "post", side_effect=responses) as post:
            review = reviewer._review_clip(self.clip, PACKET)

        self.assertEqual(post.call_count, 2)
        self.assertEqual(review["_review_model"], "primary-model")
        self.assertEqual(review["scenes"], GOOD["scenes"])
        self.sleep.assert_called()

    def test_an_unknown_or_retired_model_falls_back_to_the_next_one(self):
        responses = [_Response(404, text="model not found"), _Response(200, _payload(GOOD))]
        with patch.object(reviewer.requests, "post", side_effect=responses) as post:
            review = reviewer._review_clip(self.clip, PACKET)

        self.assertEqual(post.call_count, 2)
        self.assertIn("fallback-model", post.call_args.args[0])
        self.assertEqual(review["_review_model"], "fallback-model")

    def test_a_bad_key_stops_immediately_instead_of_trying_every_model(self):
        with patch.object(reviewer.requests, "post",
                          return_value=_Response(400, text='{"error": "API key not valid"}')) as post:
            with self.assertRaises(ValueError) as caught:
                reviewer._review_clip(self.clip, PACKET)

        self.assertEqual(post.call_count, 1)
        self.assertIn("API key", str(caught.exception))

    def test_every_model_failing_is_reported_with_the_models_it_tried(self):
        with patch.object(reviewer.requests, "post", return_value=_Response(503, text="unavailable")):
            with self.assertRaises(ValueError) as caught:
                reviewer._review_clip(self.clip, PACKET)

        message = str(caught.exception)
        self.assertIn("primary-model", message)
        self.assertIn("fallback-model", message)

    def test_a_missing_credential_is_not_retried(self):
        with patch.object(reviewer, "GEMINI_API_KEY", ""), \
                patch.object(reviewer.requests, "post") as post:
            with self.assertRaises(ValueError):
                reviewer._review_clip(self.clip, PACKET)
        post.assert_not_called()

    def test_usage_is_recorded_with_the_model_that_answered(self):
        recorded = []
        with patch.object(reviewer.requests, "post", return_value=_Response(200, _payload(GOOD))), \
                patch.object(gemini_policy, "record_usage",
                             side_effect=lambda purpose, **kwargs: recorded.append((purpose, kwargs))):
            reviewer._review_clip(self.clip, PACKET)

        self.assertEqual(recorded[0][0], "rendered_review")
        self.assertEqual(recorded[0][1]["model"], "primary-model")
        self.assertEqual(recorded[0][1]["outcome"], "ok")


if __name__ == "__main__":
    unittest.main()
