"""Milestone 4: free narration adapters and pronunciation handling."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from src.production_v2.config import V2Config
from src.production_v2.models import NarrationSegment, Scene, Script, VisualSpec
from src.production_v2.narration import (EdgeFreeNarrator, EspeakNarrator,
                                         MockNarrator, apply_pronunciation,
                                         retime_scenes_from_segments,
                                         select_narrator)


def script() -> Script:
    return Script("physics_short", "T", "Q", "Hook", [
        Scene("s1", "GPU and voltage explained", VisualSpec("diagram", "diagram")),
        Scene("s2", "A second explanatory sentence", VisualSpec("diagram", "diagram")),
    ], "Takeaway")


class NarrationTests(unittest.TestCase):
    def test_pronunciation_map_applies_whole_words(self):
        self.assertEqual(apply_pronunciation("GPU and GPUX", {"GPU": "G P U"}),
                         "G P U and GPUX")

    def test_mock_narrator_produces_timed_wav_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            segments = MockNarrator().synthesize(script(), Path(tmp), V2Config.from_env({}))
            self.assertEqual(len(segments), 2)
            self.assertLess(segments[0].end, segments[1].end + 0.001)
            for segment in segments:
                path = Path(segment.audio_path)
                self.assertTrue(path.is_file())
                with wave.open(str(path), "rb") as handle:
                    self.assertEqual(handle.getnchannels(), 1)
            self.assertEqual(segments[0].voice, "mock_offline_tone")

    def test_provider_selection_is_free_and_labelled(self):
        narrator, warnings = select_narrator(V2Config.from_env({"PV2_PROVIDER": "mock"}))
        self.assertEqual(narrator.backend, "mock_offline_tone")
        self.assertTrue(any("not publication" in w for w in warnings))


class RetimeTests(unittest.TestCase):
    """8.2: visuals follow actual narration timing, not script estimates."""

    @staticmethod
    def _segments(s1_end: float, s2_end: float) -> list[NarrationSegment]:
        return [
            NarrationSegment(id="s1", text="one", start=0.0, end=s1_end,
                             audio_path="a.wav", voice="v"),
            NarrationSegment(id="s2", text="two", start=s1_end,
                             end=s2_end, audio_path="b.wav", voice="v"),
        ]

    def test_slow_speech_grows_the_scene_and_reanchors_segments(self):
        script = Script("physics_short", "T", "Q", "Hook", [
            Scene("s1", "first", VisualSpec("d", duration=6.0)),
            Scene("s2", "second", VisualSpec("d", duration=6.0)),
        ], "Takeaway")
        segments = self._segments(9.0, 12.0)  # speech: 9 s then 3 s
        total = retime_scenes_from_segments(script, segments)
        s1, s2 = script.scenes
        self.assertAlmostEqual(s1.visual.duration, 9.2)   # 9 s speech + 0.2 breath
        self.assertAlmostEqual(s1.start, 0.0)
        self.assertAlmostEqual(s1.end, 9.2)
        self.assertAlmostEqual(s2.start, 9.2)
        self.assertAlmostEqual(segments[0].end, 9.0)      # speech end inside slot
        self.assertAlmostEqual(segments[1].start, 9.2)    # audio follows video
        self.assertAlmostEqual(segments[1].end, 12.2)
        self.assertAlmostEqual(total, 15.2)

    def test_short_speech_keeps_planned_breathing_room(self):
        script = Script("physics_short", "T", "Q", "Hook", [
            Scene("s1", "first", VisualSpec("d", duration=6.0)),
            Scene("s2", "second", VisualSpec("d", duration=6.0)),
        ], "Takeaway")
        segments = self._segments(2.0, 5.0)  # speech: 2 s then 3 s
        total = retime_scenes_from_segments(script, segments)
        self.assertAlmostEqual(script.scenes[0].visual.duration, 6.0)
        self.assertAlmostEqual(script.scenes[1].start, 6.0)
        self.assertAlmostEqual(segments[0].end, 2.0)
        self.assertAlmostEqual(segments[1].start, 6.0)
        self.assertAlmostEqual(segments[1].end, 9.0)
        self.assertAlmostEqual(total, 12.0)


class VoiceSelectionTests(unittest.TestCase):
    """8.1: language-aware voice selection for real backends."""

    def test_devanagari_narration_selects_the_hindi_voice(self):
        from src.production_v2.narration import voice_for
        config = V2Config.from_env({})
        self.assertEqual(voice_for("यह एक परीक्षण वाक्य है", config),
                         config.hindi_voice)
        self.assertEqual(voice_for("An English sentence", config),
                         config.tts_voice)

    def test_hindi_runs_use_the_hindi_voice_even_without_devanagari(self):
        from src.production_v2.narration import voice_for
        config = V2Config.from_env({"PV2_LANGUAGE": "hindi"})
        self.assertEqual(voice_for("Mixed Latin fallback", config),
                         config.hindi_voice)

    @unittest.skipUnless(shutil.which("espeak-ng") or shutil.which("espeak"),
                         "espeak not installed")
    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_espeak_reads_devanagari_with_fallback_when_hi_voice_missing(self):
        devanagari_script = Script("physics_short", "T", "Q", "Hook", [
            Scene("s1", "यह एक हिंदी नैरेटिव परीक्षण वाक्य है",
                  VisualSpec("diagram", "diagram")),
        ], "Takeaway")
        with tempfile.TemporaryDirectory() as tmp:
            segments = EspeakNarrator().synthesize(devanagari_script, Path(tmp),
                                                   V2Config.from_env({}))
            self.assertEqual(len(segments), 1)
            with wave.open(segments[0].audio_path, "rb") as handle:
                self.assertEqual(handle.getframerate(), 16_000)
                self.assertGreater(handle.getnframes(), 16_000)


class RealBackendTests(unittest.TestCase):
    """8.1: real backends decode to the mixer timeline with actual durations."""

    @staticmethod
    def _has_ffmpeg() -> bool:
        return shutil.which("ffmpeg") is not None

    def test_espeak_output_is_normalized_to_mixer_rate(self):
        if not (shutil.which("espeak-ng") or shutil.which("espeak")):
            self.skipTest("espeak-ng not installed")
        if not self._has_ffmpeg():
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as tmp:
            segments = EspeakNarrator().synthesize(script(), Path(tmp),
                                                   V2Config.from_env({}))
            self.assertEqual(len(segments), 2)
            for segment in segments:
                path = Path(segment.audio_path)
                self.assertTrue(path.is_file(), path)
                with wave.open(str(path), "rb") as handle:
                    self.assertEqual(handle.getframerate(), 16_000)
                    self.assertEqual(handle.getnchannels(), 1)
                    actual = handle.getnframes() / float(handle.getframerate())
                self.assertAlmostEqual(segment.end - segment.start, actual, places=2)

    def test_edge_mp3_is_decoded_and_timed_by_actual_speech(self):
        if not self._has_ffmpeg():
            self.skipTest("ffmpeg not installed")

        class _FakeCommunicate:
            def __init__(self, text, voice):
                self.text = text

            async def save(self, path):
                subprocess.run(
                    [shutil.which("ffmpeg"), "-y", "-hide_banner",
                     "-loglevel", "error", "-f", "lavfi",
                     "-i", "sine=frequency=440:duration=2.5",
                     "-codec:a", "libmp3lame", str(path)],
                    check=True, capture_output=True)

        import importlib.machinery
        fake_module = type(sys)("edge_tts")
        fake_module.Communicate = _FakeCommunicate
        fake_module.__spec__ = importlib.machinery.ModuleSpec("edge_tts", loader=None)
        with tempfile.TemporaryDirectory() as tmp:
            original = sys.modules.get("edge_tts")
            sys.modules["edge_tts"] = fake_module
            try:
                segments = EdgeFreeNarrator().synthesize(
                    script(), Path(tmp), V2Config.from_env({}))
            finally:
                if original is None:
                    sys.modules.pop("edge_tts", None)
                else:
                    sys.modules["edge_tts"] = original
            self.assertEqual(len(segments), 2)
            for segment in segments:
                path = Path(segment.audio_path)
                self.assertEqual(path.suffix, ".wav")   # mixer needs WAV
                with wave.open(str(path), "rb") as handle:
                    self.assertEqual(handle.getframerate(), 16_000)
                # Actual decoded speech (2.5 s), never the planned 6.0 s scene.
                self.assertAlmostEqual(segment.end - segment.start, 2.5, delta=0.2)
                self.assertNotAlmostEqual(segment.end - segment.start, 6.0, delta=0.2)


if __name__ == "__main__":
    unittest.main()
