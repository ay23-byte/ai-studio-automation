"""Free voice auditions must not overwrite prior takes or affect other jobs."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import create_pipeline_voice_audition as audition


class AuditionIsolationTests(TestCase):
    def test_provider_failure_preserves_prior_evidence_and_settings(self) -> None:
        with TemporaryDirectory() as tmp, patch.dict(os.environ, TTS_ENGINE="previous"):
            root = Path(tmp)
            old = root / "daily_news" / audition.CANDIDATES[0]["id"] / "original.wav"
            old.parent.mkdir(parents=True)
            old.write_bytes(b"prior")
            with patch.object(audition, "synthesise", side_effect=RuntimeError("private detail")):
                result = audition.render_candidate("daily_news", "fixture", audition.CANDIDATES[0], root)
            self.assertTrue(old.is_file())
            self.assertEqual(os.environ["TTS_ENGINE"], "previous")
            self.assertEqual(result["error"], "RuntimeError")
