import os
from pathlib import Path
import subprocess
import tempfile
from unittest import TestCase
from unittest.mock import patch

from core import avatar_clip_generation as generator
from core.talking_avatar import find_section_clip


class PresenterIsolationTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shared = self.root / "assets" / "presenter_clips"
        self.shared.mkdir(parents=True)
        self.imported = self.shared / "presenter_section_01.mp4"
        self.imported.write_bytes(b"licensed import")

    def test_failed_attempts_preserve_imports_and_use_separate_slices(self):
        slices = []

        def interrupt(command, **kwargs):
            slices.append(Path(command[-1]))
            raise subprocess.TimeoutExpired("ffmpeg", 1)

        with patch.object(generator, "ROOT", self.root), patch.object(
            generator.subprocess, "run", side_effect=interrupt
        ), patch.object(generator, "ffmpeg_bin", return_value="ffmpeg"):
            for _ in range(2):
                with self.assertRaises(subprocess.TimeoutExpired):
                    generator.generate_chapter_avatar_clips(
                        self.root / "voice.wav", [{"_start": 0, "_dur": 60}],
                        "female", self.root / "build")
        self.assertTrue(self.imported.exists())
        self.assertEqual(self.imported.read_bytes(), b"licensed import")
        self.assertEqual(len(set(slices)), 2)
        self.assertTrue(all(p.is_relative_to(self.root / "build") for p in slices))

    def test_specific_attempt_never_falls_back_to_import(self):
        attempt = self.root / "current"
        attempt.mkdir()
        with patch.dict(os.environ, AVATAR_CLIPS_DIR=str(self.shared)):
            self.assertIsNone(find_section_clip(1, directory=attempt))
            current = attempt / self.imported.name
            current.write_bytes(b"generated clip")
            self.assertEqual(find_section_clip(1, directory=attempt), current)
            self.assertEqual(find_section_clip(1), self.imported)
