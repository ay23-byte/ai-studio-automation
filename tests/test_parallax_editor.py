"""The depth move in both editors, and its cache fingerprint."""
import shutil
import tempfile
import unittest
from pathlib import Path

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _photo(path):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (1200, 800), (70, 90, 110))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 560, 1200, 800), fill=(45, 60, 45))       # ground
    draw.ellipse((500, 220, 700, 560), fill=(200, 160, 120))     # subject
    draw.rectangle((520, 180, 680, 240), fill=(30, 30, 40))      # cap
    image.save(path, quality=92)
    return path


PARALLAX_EDIT = [{"offset": 0.0, "duration": 2.0, "framing": "parallax"}]


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is required for the parallax render test")
class ParallaxEditorTests(unittest.TestCase):
    def test_longform_still_segment_uses_the_depth_move(self):
        from core import editor_longform
        with tempfile.TemporaryDirectory() as directory:
            photo = _photo(Path(directory) / "p.jpg")
            shot = {"cinema_settings": {"edit": PARALLAX_EDIT}}
            self.assertTrue(editor_longform._wants_parallax(shot))
            out = editor_longform._seg(photo, 0, 2.0, True, Path(directory), shot)
            self.assertTrue(Path(out).is_file() and Path(out).stat().st_size > 10000)

    def test_shorts_still_segment_uses_the_depth_move(self):
        from core import editor_shorts
        with tempfile.TemporaryDirectory() as directory:
            photo = _photo(Path(directory) / "p.jpg")
            out = editor_shorts._img_seg(photo, 0, 2.0, Path(directory), {"edit": PARALLAX_EDIT})
            self.assertTrue(Path(out).is_file() and Path(out).stat().st_size > 10000)

    def test_unmarked_still_does_not_use_it(self):
        from core import editor_longform
        self.assertFalse(editor_longform._wants_parallax({"cinema_settings": {"edit": [
            {"offset": 0.0, "duration": 2.0, "framing": "wide"}]}}))

    def test_segment_key_changes_with_the_parallax_framing(self):
        from core import editor_longform
        with tempfile.TemporaryDirectory() as directory:
            photo = _photo(Path(directory) / "p.jpg")
            identity = {"media_sha256": "x" * 64}
            wide = {"cinema_settings": {"edit": [{"offset": 0, "duration": 2, "framing": "wide"}]}}
            depth = {"cinema_settings": {"edit": PARALLAX_EDIT}}
            self.assertNotEqual(
                editor_longform._segment_key(photo, 0, 2.0, True, wide, identity),
                editor_longform._segment_key(photo, 0, 2.0, True, depth, identity))


if __name__ == "__main__":
    unittest.main()
