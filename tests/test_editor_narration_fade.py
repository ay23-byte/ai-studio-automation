"""Production editors must not fade their mixes while narration is still playing."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import editor_longform, editor_shorts


class EditorNarrationFadeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("visual.jpg", "voice.wav", "music.wav", "subtitles.ass", "segment.mp4"):
            (self.root / name).write_bytes(b"fixture")
        self.common = [
            patch("core.audio_quality.inspect_narration", return_value={"status": "PASS"}),
            patch("core.audio_production.write_audio_production_report"),
        ]
        for item in self.common:
            item.start()
            self.addCleanup(item.stop)

    def graph(self, runner):
        runner.assert_called_once()
        command = runner.call_args.args[0]
        return command[command.index("-filter_complex") + 1]

    def test_shorts_fade_starts_at_the_end_of_the_voice_file(self):
        media = [{"path": str(self.root / "visual.jpg"), "type": "image"}]
        with patch.object(editor_shorts, "_img_seg", return_value=self.root / "segment.mp4"), \
                patch.object(editor_shorts, "_run") as runner:
            editor_shorts._render(media, [4.0], [], self.root / "voice.wav", self.root / "subtitles.ass",
                                  4.0, self.root / "output.mp4", self.root, self.root / "music.wav", 0.1, 0)
        self.assertIn("afade=t=out:st=4.000000:d=0.600000", self.graph(runner))

    def test_documentary_fade_starts_at_the_end_of_the_voice_file(self):
        scenes = [{"_media": {"path": str(self.root / "visual.jpg"), "type": "image"},
                   "_dur": 4.0, "title": "Fixture"}]
        with patch.object(editor_longform, "_cached_seg", return_value=self.root / "segment.mp4"), \
                patch.object(editor_longform, "_run") as runner, \
                patch("core.documentary_audio_engine.chapter_music_cue_plan", return_value=[]):
            editor_longform._render(scenes, self.root / "voice.wav", self.root / "subtitles.ass", 4.0,
                                    self.root / "output.mp4", self.root, self.root / "music.wav", 0.1, None)
        self.assertIn("afade=t=out:st=4.000000:d=1.500000", self.graph(runner))


if __name__ == "__main__":
    unittest.main()
