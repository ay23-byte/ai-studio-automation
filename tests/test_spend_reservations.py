import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core import images, provider_runtime as pr


class SpendTests(unittest.TestCase):
    @patch.dict(os.environ, {"AI_VIDEO_ENABLED": "1", "REPLICATE_API_TOKEN": "dummy",
                            "REPLICATE_VIDEO_MODEL": "example/model"}, clear=True)
    @patch.object(images, "_REPLICATE_VIDEO_CLIPS_CREATED", 0)
    @patch("core.images.requests.post", side_effect=TimeoutError)
    def test_explicit_flags_and_limit_required(self, post):
        with tempfile.TemporaryDirectory() as temp:
            for flags in ({"AI_VIDEO_MAX_CLIPS": "1"}, {"FREE_ONLY_MODE": "0"},
                          {"AI_VIDEO_MAX_CLIPS": "1", "FREE_ONLY_MODE": "typo"}):
                with patch.dict(os.environ, flags):
                    self.assertFalse(images.generate_ai_video("test", Path(temp) / "test.mp4"))
            post.assert_not_called()

    @patch.dict(os.environ, {"AI_VIDEO_ENABLED": "1", "REPLICATE_API_TOKEN": "dummy",
                            "REPLICATE_VIDEO_MODEL": "example/model", "AI_VIDEO_MAX_CLIPS": "1",
                            "FREE_ONLY_MODE": "0"}, clear=True)
    @patch.object(images, "_REPLICATE_VIDEO_CLIPS_CREATED", 0)
    @patch("core.images.requests.post", side_effect=TimeoutError)
    def test_ambiguous_request_consumes_limit(self, post):
        with tempfile.TemporaryDirectory() as temp:
            for _ in range(2):
                self.assertFalse(images.generate_ai_video("test", Path(temp) / "test.mp4"))
        self.assertEqual(post.call_count, 1)

    def test_paid_budget_required_and_retries_reserved(self):
        spec = pr.ProviderSpec("metered", "speech", "1", "MIT", True, "paid_metered", "remote",
                               requires_authorization=True, estimated_cost_usd=0.5)
        for limit, attempts in ((None, 0), (float("nan"), 0), (0.5, 1)):
            with self.subTest(limit=limit):
                runtime = pr.ProviderRuntime(pr.ProviderRegistry([spec]),
                    env={"STUDIO_AUTHORIZE_METERED": "1"}, sleep=lambda _: None,
                    budget=pr.RunBudget(max_cost_usd=limit))
                op = Mock(side_effect=pr.TransientFailure("timeout"))
                with self.assertRaises(pr.BudgetExceeded):
                    runtime.call("metered", {}, op)
                self.assertEqual(op.call_count, attempts)
