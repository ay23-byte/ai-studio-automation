import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.code_video_word_integration import read_bundle, localize_words
from src.code_video_runner import build


def scene():
    return dict(kind="text", title="Physics", labels=["Energy"], values=[1], seconds=2)


class WordIntegrationTests(unittest.TestCase):
    def test_bundle_and_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio = root / "narration.mp3"
            audio.write_bytes(b"fixture audio")
            words = [{"start": .25, "end": .75, "text": "Energy"},
                     {"start": 2.2, "end": 3.1, "text": "ऊर्जा"}]
            (root / "word_timestamps.json").write_text(json.dumps(words), encoding="utf-8")
            (root / "timing_report.json").write_text(json.dumps({
                "schema": 1, "source": "edge_tts_word_boundary", "status": "PASS",
                "duration_seconds": 4, "word_count": 2,
                "audio_sha256": hashlib.sha256(audio.read_bytes()).hexdigest()}), encoding="utf-8")
            scenes = [scene(), scene()]
            cues, groups = localize_words(scenes, 4, words, [1, 1])
            self.assertEqual(groups[1][0]["start"], 0)
            self.assertEqual(groups[1][0]["end"], 21/24)
            with patch("src.code_video_runner.probe_streams", return_value={"has_audio": True, "duration_seconds": 4}), patch("src.code_video_runner.assemble") as assemble:
                build("Energy ऊर्जा", audio, "out.mp4", "cache", routed=True,
                      timed_scenes={"scenes": scenes, "timing_bundle": str(root), "scene_word_counts": [1, 1]})
                assemble.assert_called_once_with(scenes, audio, "out.mp4", "cache", vertical=False,
                                                 routed=True, cues=cues, scene_words=groups)
            audio.write_bytes(b"changed audio")
            with self.assertRaisesRegex(ValueError, "fingerprint"):
                read_bundle(root, audio, 4)

    def test_subframe_word_rejected(self):
        with self.assertRaisesRegex(ValueError, "full scene-local frame"):
            localize_words([scene()], 2, [{"start": .001, "end": .002, "text": "A"}], [1])
