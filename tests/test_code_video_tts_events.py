import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from src.code_video_tts_events import capture


class FakeCommunicate:
    def __init__(self, text, voice, *, boundary):
        if boundary != "WordBoundary":
            raise AssertionError("Expected word boundary mode")

    async def stream(self):
        yield {"type": "audio", "data": b"audio-part-one"}
        yield {"type": "WordBoundary", "offset": 1000000,
               "duration": 4000000, "text": "विज्ञान"}
        yield {"type": "audio", "data": b"audio-part-two"}
        yield {"type": "WordBoundary", "offset": 10000000,
               "duration": 3000000, "text": "Physics"}


class NoWords(FakeCommunicate):
    async def stream(self):
        yield {"type": "audio", "data": b"audio"}


def probe(path):
    return {"has_audio": True, "duration_seconds": 2.0}


class TTSCaptureTests(unittest.TestCase):
    def test_same_stream_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "narration"
            result = asyncio.run(capture("विज्ञान Physics", "test-voice", dest,
                                         communicate=FakeCommunicate, probe=probe))
            self.assertEqual(result, dest)
            words = json.loads((dest / "word_timestamps.json").read_text(encoding="utf-8"))
            self.assertEqual(words, [{"start": .1, "end": .5, "text": "विज्ञान"},
                                     {"start": 1.0, "end": 1.3, "text": "Physics"}])
            audio = (dest / "narration.mp3").read_bytes()
            self.assertEqual(audio, b"audio-part-oneaudio-part-two")
            report = json.loads((dest / "timing_report.json").read_text())
            self.assertEqual(report["audio_sha256"], hashlib.sha256(audio).hexdigest())
            self.assertEqual(report["word_count"], 2)
            with self.assertRaises(FileExistsError):
                asyncio.run(capture("text", "test-voice", dest,
                                    communicate=FakeCommunicate, probe=probe))

    def test_no_timing_never_publishes_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "narration"
            with self.assertRaises(ValueError):
                asyncio.run(capture("text", "test-voice", dest,
                                    communicate=NoWords, probe=probe))
            self.assertFalse(dest.exists())

    def test_out_of_range_events_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "narration"
            with self.assertRaises(ValueError):
                asyncio.run(capture("text", "test-voice", dest,
                                    communicate=FakeCommunicate,
                                    probe=lambda p: {"has_audio": True, "duration_seconds": 1.1}))
            self.assertFalse(dest.exists())
