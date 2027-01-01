import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from core import images


class DurableVideoBudget(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, {
            "AI_VIDEO_ENABLED": "1", "REPLICATE_API_TOKEN": "fake-token",
            "REPLICATE_VIDEO_MODEL": "example/model", "FREE_ONLY_MODE": "0",
            "AI_VIDEO_MAX_CLIPS": "2",
        }, clear=True))
        self.enterContext(patch.object(images, "_REPLICATE_VIDEO_CLIPS_CREATED", 0))
        self.post = self.enterContext(patch("core.images.requests.post", side_effect=TimeoutError))

    def attempt(self, text, folder):
        # A new worker starts with a fresh process counter.
        images._REPLICATE_VIDEO_CLIPS_CREATED = 0
        self.assertFalse(images.generate_ai_video(text, self.root / folder / "shot.mp4", budget_dir=self.root))

    def test_restarts_do_not_refund_or_duplicate_ambiguous_requests(self):
        self.attempt("first", "a")
        self.attempt("first", "b")
        self.assertEqual(self.post.call_count, 1)
        self.attempt("second", "c")
        os.environ["AI_VIDEO_MAX_CLIPS"] = "5"
        self.attempt("third", "d")
        self.assertEqual(self.post.call_count, 2)

    def test_missing_or_corrupt_ledger_blocks_new_submissions(self):
        self.attempt("first", "a")
        ledger = self.root / ".video-budget" / "requests.sqlite3"
        self.assertNotIn(b"fake-token", ledger.read_bytes())
        self.assertNotIn(b"first", ledger.read_bytes())
        ledger.write_bytes(b"corrupt")
        self.attempt("second", "b")
        ledger.unlink()
        self.attempt("third", "c")
        self.assertEqual(self.post.call_count, 1)

    def test_failed_submission_keeps_previous_output(self):
        previous = self.root / "old" / "shot.mp4"
        previous.parent.mkdir()
        previous.write_bytes(b"existing")
        self.attempt("first", "old")
        self.assertEqual(previous.read_bytes(), b"existing")
