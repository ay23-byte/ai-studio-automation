"""Cached documentary segments bind media, provenance, encoder settings and bytes."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import editor_longform as editor
from core.review_contract import sha256_file


class DocumentarySegmentCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.jpg"
        self.source.write_bytes(b"source-one")
        self.sidecar = Path(str(self.source) + ".source.json")
        self.sidecar.write_text('{"provider":"original"}')
        self.encoder = self.root / "fake-ffmpeg"
        self.encoder.write_bytes(b"encoder-a")
        self.encoder.chmod(0o755)
        self.work = self.root / "render_work"
        self.work.mkdir()
        self.encoder_patch = patch.object(editor, "ffmpeg_bin", return_value=str(self.encoder))
        self.encoder_patch.start()
        self.addCleanup(self.encoder_patch.stop)

    def _fake_segment(self, src, idx, dur, is_image, bd, shot=None):
        output = bd / f"lseg{idx}.mp4"
        output.write_bytes(b"encoded:" + Path(src).read_bytes() + repr(shot).encode())
        return output

    def _render(self, **kwargs):
        return editor._cached_seg(self.source, 0, 2.0, True, self.work,
                                  {"cinema_settings": {"movement": "locked"}}, reuse=True, **kwargs)

    def test_reuse_requires_source_and_cached_segment_hashes(self):
        with patch.object(editor, "_seg", side_effect=self._fake_segment) as segment:
            out = self._render()
            original_stat = self.source.stat()
            first = out.read_bytes()
            self.assertEqual(self._render().read_bytes(), first)
            self.assertEqual(segment.call_count, 1)
            # Same size and same timestamp defeated the previous size/mtime key.
            self.source.write_bytes(b"source-two")
            os.utime(self.source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
            self.assertNotEqual(self._render().read_bytes(), first)
            self.assertEqual(segment.call_count, 2)
            out.write_bytes(b"tampered cache")
            self._render()
            self.assertEqual(segment.call_count, 3)
            record = json.loads((self.work / "lseg0.key").read_text())
            self.assertEqual(record["schema"], 2)
            self.assertEqual(record["segment_sha256"], sha256_file(out))

    def test_legacy_key_sidecar_and_encoder_changes_cause_rerender(self):
        with patch.object(editor, "_seg", side_effect=self._fake_segment) as segment:
            self._render()
            (self.work / "lseg0.key").write_text("legacy-size-and-mtime-key")
            self._render()
            self.sidecar.write_text('{"provider":"changed"}')
            self._render()
            stat = self.encoder.stat()
            self.encoder.write_bytes(b"encoder-b")
            # A same-size encoder replacement with the same timestamp must
            # invalidate the cache too; filesystem metadata is not its digest.
            os.utime(self.encoder, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self._render()
            self.assertEqual(segment.call_count, 4)

    def test_input_changed_during_segment_render_is_not_cached(self):
        def mutate(src, idx, dur, is_image, bd, shot=None):
            out = self._fake_segment(src, idx, dur, is_image, bd, shot)
            self.sidecar.write_text('{"provider":"changed during render"}')
            return out

        with patch.object(editor, "_seg", side_effect=mutate), self.assertRaisesRegex(ValueError, "provenance"):
            self._render()
        self.assertFalse((self.work / "lseg0.key").exists())

    def test_encoder_changed_during_render_does_not_leave_a_cache_entry(self):
        def mutate(src, idx, dur, is_image, bd, shot=None):
            output = self._fake_segment(src, idx, dur, is_image, bd, shot)
            before = self.encoder.stat()
            self.encoder.write_bytes(b"encoder-b")
            os.utime(self.encoder, ns=(before.st_atime_ns, before.st_mtime_ns))
            return output

        with patch.object(editor, "_seg", side_effect=mutate), self.assertRaisesRegex(ValueError, "renderer"):
            self._render()
        self.assertFalse((self.work / "lseg0.key").exists())

    @unittest.skipUnless(hasattr(os, "symlink"), "symbolic links unavailable")
    def test_cached_segment_symlink_does_not_overwrite_its_target(self):
        target = self.root / "unrelated"
        target.write_bytes(b"keep me")
        (self.work / "lseg0.mp4").symlink_to(target)
        (self.work / "lseg0.key").symlink_to(target)
        with patch.object(editor, "_seg", side_effect=self._fake_segment) as segment:
            self._render()
        segment.assert_called_once()
        self.assertEqual(target.read_bytes(), b"keep me")
        self.assertFalse((self.work / "lseg0.mp4").is_symlink())
        self.assertFalse((self.work / "lseg0.key").is_symlink())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class DocumentaryRealSegmentCacheTests(unittest.TestCase):
    def test_real_ffmpeg_segment_is_reused_only_for_the_same_image(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.bmp"
            Image.new("RGB", (160, 90), (30, 90, 140)).save(source)
            work = root / "work"
            work.mkdir()
            original = source.stat()
            with patch.object(editor, "W", 160), patch.object(editor, "H", 90), \
                    patch.object(editor, "_seg", wraps=editor._seg) as segment:
                first = editor._cached_seg(source, 0, 0.4, True, work, {}, reuse=True)
                self.assertGreater(first.stat().st_size, 0)
                editor._cached_seg(source, 0, 0.4, True, work, {}, reuse=True)
                self.assertEqual(segment.call_count, 1)
                Image.new("RGB", (160, 90), (140, 90, 30)).save(source)
                self.assertEqual(source.stat().st_size, original.st_size)
                os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
                editor._cached_seg(source, 0, 0.4, True, work, {}, reuse=True)
                self.assertEqual(segment.call_count, 2)


if __name__ == "__main__":
    unittest.main()
