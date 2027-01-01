from datetime import timedelta
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from core import config, db, news_auto, recovery
from tests.test_automation_flow import CORROBORATED


class RecheckDailyEvidence(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name in ("BUILD_DIR", "OUTPUT_DIR", "STATE_DIR", "LOG_DIR"):
            self.enterContext(patch.object(config, name, root / name))
        self.enterContext(patch.object(db, "DB_PATH", root / "studio.sqlite"))
        db.init_db()
        with patch("core.script_engine._ask_gemini", side_effect=TimeoutError), \
             patch.dict("os.environ", NEWS_TEMPLATE_FALLBACK="1"), \
             patch("core.pipeline.build_shorts", side_effect=TimeoutError("encoder timeout")), \
             self.assertRaises(TimeoutError):
            news_auto.run("english", candidates=CORROBORATED)
        self.row = db.list_videos()[0]

    def test_expired_news_blocked_before_narration(self):
        with patch.object(news_auto, "_now", return_value=news_auto._now() + timedelta(days=5)), \
             patch("core.shorts_claims.write_claim_report", side_effect=AssertionError) as claims, \
             self.assertRaisesRegex(ValueError, "re-verify"):
            recovery.resume(self.row)
        claims.assert_not_called()

    def test_current_story_reaches_claim_checks(self):
        with patch("core.shorts_claims.write_claim_report", side_effect=TimeoutError("reached claims")), \
             self.assertRaisesRegex(TimeoutError, "reached claims"):
            recovery.resume(self.row)


class NewsEncoderRecovery(TestCase):
    """Real FFmpeg, isolated DB, synthetic tone and pictures. No release."""

    def test_retry_reuses_identical_audio_and_exports_portrait_video(self):
        import hashlib
        import json
        import subprocess
        from tests import test_e2e_shorts_render as fixtures
        from core.ffmpeg_utils import ffprobe_bin

        fixture = fixtures.ShortsEndToEndTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        with patch("core.script_engine._ask_gemini", side_effect=TimeoutError), \
             patch.dict("os.environ", NEWS_TEMPLATE_FALLBACK="1"), \
             patch("core.editor_shorts.render", side_effect=RuntimeError("simulated encoder crash")) as render:
            with self.assertRaisesRegex(RuntimeError, "simulated encoder crash"):
                news_auto.run("english", upload=False, candidates=CORROBORATED,
                              output_dir=fixture.output / "daily")
            render.assert_called_once()
        row = dict(db.list_videos()[0])
        audio = fixture.build / f"job_{row['id']}" / "voice.wav"
        before = hashlib.sha256(audio.read_bytes()).hexdigest()
        self.assertEqual(fixture.synth.call_count, 1)
        with patch("core.script_engine._ask_gemini", side_effect=AssertionError) as writer, \
             patch("core.pipeline.synthesise", side_effect=AssertionError) as synth:
            video = Path(recovery.resume(row))
            writer.assert_not_called()
            synth.assert_not_called()
        self.assertEqual(hashlib.sha256(audio.read_bytes()).hexdigest(), before)
        self.assertEqual(db.get_video(row["id"])["status"], "done")
        result = subprocess.check_output([
            ffprobe_bin(), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate", "-of", "json", str(video)
        ], text=True, timeout=30)
        stream = json.loads(result)["streams"][0]
        self.assertEqual((stream["width"], stream["height"], stream["r_frame_rate"]),
                         (1080, 1920, "30/1"))
