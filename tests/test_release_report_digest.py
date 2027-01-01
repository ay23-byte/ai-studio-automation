"""QA for one file cannot authorize another file with the same name."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from core import release_gate


class DigestTests(unittest.TestCase):
    def test_replacement_fails_even_with_same_size_and_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "clip.mp4"
            video.write_bytes(b"x" * 55000)
            report = {"status": "PASS", "video_path": str(video),
                      "video_sha256": hashlib.sha256(video.read_bytes()).hexdigest()}
            (root / "quality_report.json").write_text(json.dumps(report))
            row = {"id": 1, "format": "shorts", "video_path": str(video), "status": "done"}
            for expected in ("PASS", "FAIL"):
                checks = release_gate.evaluate(row, root)["checks"]
                self.assertIn(("qa_video_sha256", expected), [(c["check"], c["status"]) for c in checks])
                video.write_bytes(b"y" * 55000)
