"""Recovery must reuse the selected news story and refuse changed evidence."""
from importlib.util import find_spec
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import config, db, news_auto, recovery


class NewsResumeTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name in ("BUILD_DIR", "OUTPUT_DIR", "STATE_DIR", "LOG_DIR"):
            self.enterContext(patch.object(config, name, root / name))
        self.enterContext(patch.object(db, "DB_PATH", root / "studio.sqlite"))
        db.init_db()
        self.story = dict(headline="Rain moves east", reason="verified", region="world",
                          youtube_trend_score=0, gate={"status": "PASS"}, source_refs=["s1", "s2"],
                          sources=[{"publisher": "A"}, {"publisher": "B"}])
        self.script = dict(title="Rain report", language="english", format="news_short",
                           scenes=[{"say": "Rain is moving east."}])
        with patch.object(news_auto, "select_story", return_value=(self.story, [])), \
                patch.object(news_auto, "build_script", return_value=self.script), \
                patch.object(news_auto, "quantity_evidence", return_value=[]), \
                patch("core.pipeline.build_shorts", side_effect=TimeoutError("encoder timeout")):
            with self.assertRaises(TimeoutError):
                news_auto.run(language="english", candidates=[])
        self.row = dict(db.list_videos()[0])
        self.directory = config.BUILD_DIR / f"job_{self.row['id']}"

    def test_saved_news_reaches_render_without_another_provider_call(self) -> None:
        if find_spec("filelock") is None:
            # Collection-only CI has requests and Pillow. Prove the real resume
            # refuses a missing lock, then exercise recovery with a local OS lock.
            from core.upload_guard import review_package_lock
            with patch("core.pipeline.build_shorts") as blocked:
                with self.assertRaisesRegex(ModuleNotFoundError, "filelock"):
                    recovery.resume(self.row)
                blocked.assert_not_called()
            self.enterContext(patch("core.upload_guard.job_lock",
                                    side_effect=lambda root, job: review_package_lock(root / f"job_{job}")))
        with patch.object(news_auto, "build_script", side_effect=AssertionError), \
                patch("core.pipeline.build_shorts", return_value="resumed.mp4") as render:
            self.assertEqual(recovery.resume(self.row), "resumed.mp4")
            self.assertEqual(render.call_args.args[0], self.script)
        region = json.loads((config.STATE_DIR / "daily_news" / "region_mix.json").read_text())
        self.assertEqual(region["entries"][-1]["region"], "world")
        checkpoint = json.loads((self.directory / "checkpoint.json").read_text())
        for name in ("research", "script"):
            self.assertEqual(checkpoint["stages"][name]["status"], "done")

    def test_missing_or_modified_evidence_refuses_resume(self) -> None:
        for name in ("verification.json", "news_selection.json"):
            path = self.directory / name
            original = path.read_bytes()
            path.write_text('{"status": "PASS"}')
            self.assertFalse(recovery.rebuild_guard(self.row)[0])
            path.write_bytes(original)
        for changes in ({"language": "hinglish"}, {"source_ref": "changed"},
                        {"script_json": '{"title": "replacement"}'}):
            self.assertFalse(recovery.can_resume({**self.row, **changes})[0])
        (self.directory / "checkpoint.json").unlink()
        self.assertFalse(recovery.rebuild_guard(self.row)[0])
