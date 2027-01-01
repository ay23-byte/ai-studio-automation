"""Fail-closed narration screening; tones below are fixtures, not human speech."""
import hashlib
import json
import math
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core import voice
from core.ffmpeg_utils import FFmpegUnavailable
from tests.footage_fixture import have_ffmpeg

RATE = 16000


def _write_wav(path, parts):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(np.concatenate(parts).astype("<i2").tobytes())


def _tone(seconds, amplitude=6000):
    time = np.arange(int(seconds * RATE)) / RATE
    return np.sin(2 * np.pi * 220 * time) * amplitude


def _silence(seconds):
    return np.zeros(int(seconds * RATE))


class NarrationCardinalityTests(unittest.TestCase):
    def test_missing_and_extra_durations_are_refused(self):
        for durations in ([], [3.0, 3.0]):
            with self.subTest(durations=durations), self.assertRaises(voice.NarrationIncompleteError):
                voice.check_narration_complete(["A complete sentence."], durations)

    def test_nonpositive_and_nonfinite_durations_are_refused_even_for_short_phrases(self):
        for duration in (0, -1, math.inf, -math.inf, math.nan, "not a duration"):
            with self.subTest(duration=duration), self.assertRaises(voice.NarrationIncompleteError):
                voice.check_narration_complete(["Yes."], [duration])

    def test_nonfinite_rate_configuration_does_not_disable_the_check(self):
        with patch.dict(os.environ, {"NARRATION_MAX_CHARS_PER_SECOND": "nan"}):
            with self.assertRaises(voice.NarrationIncompleteError):
                voice.check_narration_complete(["A long sentence " * 12], [1.0])

    def test_provider_returning_fewer_audio_chunks_cannot_be_joined(self):
        long_text = "A substantial sentence about an ordinary technical observation. " * 7
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict(os.environ, {"TTS_ENGINE": "edge", "NVIDIA_TTS_ENABLED": "0", "TTS_REQUIRE_ENGINE": ""}), \
             patch.object(voice, "_synth_all_edge", return_value=[Path(tmp) / "only-one.wav"]), \
             patch.object(voice, "_join") as join:
            with self.assertRaisesRegex(voice.NarrationIncompleteError, "exactly one"):
                voice._synthesise_raw(long_text, tmp, language="english")
            join.assert_not_called()
            self.assertFalse((Path(tmp) / "voice.wav").exists())


class NarrationEvidenceBindingTests(unittest.TestCase):
    """A valid-looking WAV cannot carry a report for different requested text."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _run_stage(self, *, reported_text="Requested words.", screen=None, report_language="english"):
        from core import pipeline

        class Checkpoint:
            def run(self, _stage, fn, **_kwargs):
                return fn()

        def fake_provider(text, build_dir, language, gender):
            audio = Path(build_dir) / "voice.wav"
            audio.write_bytes(b"diagnostic fixture; this is not speech")
            report = {
                "audio_sha256": voice._file_sha256(audio),
                "text_sha256": hashlib.sha256(reported_text.encode()).hexdigest(),
                "language": report_language,
                "assembled_duration_seconds": 1.0,
                "signal_screen": screen if screen is not None else {
                    "version": 1, "phrase_count": 1,
                    "minimum_phrase_non_silent_seconds": 0.7,
                    "assembled_non_silent_seconds": 0.7,
                },
            }
            (Path(build_dir) / "narration_synthesis_report.json").write_text(json.dumps(report))
            return audio, [(0.0, 1.0, text)]

        with patch.dict(os.environ, {"TTS_ENGINE": "edge", "NVIDIA_TTS_ENABLED": "0"}), \
                patch.object(pipeline, "synthesise", side_effect=fake_provider):
            return pipeline._voice_stage(Checkpoint(), "Requested words.", self.root, "english", "male")

    def test_matching_report_is_accepted_as_evidence_not_as_proof_of_speech(self):
        audio, timings = self._run_stage()
        self.assertTrue(audio.is_file())
        self.assertEqual(timings[0][2], "Requested words.")

    def test_report_for_different_text_is_refused_before_timing_checkpoint(self):
        with self.assertRaises(voice.NarrationIncompleteError):
            self._run_stage(reported_text="Different words.")
        self.assertFalse((self.root / "voice_timings.json").exists())

    def test_incomplete_or_inconsistent_signal_screen_is_refused(self):
        for screen in (
            {"version": 1},
            {"version": 1, "phrase_count": 0,
             "minimum_phrase_non_silent_seconds": 0.7, "assembled_non_silent_seconds": 0.7},
            {"version": 1, "phrase_count": 2,
             "minimum_phrase_non_silent_seconds": 0.7, "assembled_non_silent_seconds": 0.7},
            {"version": 1, "phrase_count": 1,
             "minimum_phrase_non_silent_seconds": float("nan"), "assembled_non_silent_seconds": 0.7},
        ):
            with self.subTest(screen=screen), self.assertRaises(voice.NarrationIncompleteError):
                self._run_stage(screen=screen)
            self.assertFalse((self.root / "voice_timings.json").exists())

    def test_report_for_different_language_is_refused(self):
        with self.assertRaises(voice.NarrationIncompleteError):
            self._run_stage(report_language="hindi")
        self.assertFalse((self.root / "voice_timings.json").exists())


@unittest.skipUnless(have_ffmpeg(), "FFmpeg and FFprobe are required for the real decode tests")
class RealNarrationSignalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.wav = self.root / "phrase.wav"

    def test_tone_and_intentional_internal_pause_have_signal_but_are_not_proof_of_speech(self):
        _write_wav(self.wav, [_tone(1.0), _silence(0.3), _tone(1.0)])
        result = voice._screen_narration_audio(self.wav, label="Test phrase", characters=50)
        self.assertAlmostEqual(result["decoded_seconds"], 2.3, delta=0.02)
        self.assertAlmostEqual(result["non_silent_seconds"], 2.0, delta=0.1)
        self.assertGreater(result["peak_dbfs"], -55)

    def test_silent_and_almost_silent_responses_are_refused(self):
        cases = [
            [_silence(3.0)],
            [_tone(0.1), _silence(2.9)],  # an audible click cannot stand in for 100 characters
            [_tone(3.0, amplitude=20)],  # below the -55 dBFS silence threshold
        ]
        for parts in cases:
            with self.subTest(parts=len(parts)):
                _write_wav(self.wav, parts)
                with self.assertRaises(voice.NarrationIncompleteError):
                    voice._screen_narration_audio(self.wav, label="Test phrase", characters=100)

    def test_missing_invalid_and_interrupted_wav_are_refused(self):
        with self.assertRaises(voice.NarrationIncompleteError):
            voice._screen_narration_audio(self.wav, label="Test phrase")
        self.wav.write_bytes(b"RIFF" + b"X" * 1024)
        with self.assertRaises(voice.NarrationIncompleteError):
            voice._screen_narration_audio(self.wav, label="Test phrase")
        _write_wav(self.wav, [_tone(3.0)])
        data = self.wav.read_bytes()
        self.wav.write_bytes(data[:len(data) // 2])
        with self.assertRaises(voice.NarrationIncompleteError):
            voice._screen_narration_audio(self.wav, label="Test phrase")

    def test_missing_screening_tool_fails_closed(self):
        _write_wav(self.wav, [_tone(1.0)])
        with patch.dict(os.environ, {"FFMPEG_BINARY": str(self.root / "no-ffmpeg")}):
            with self.assertRaises(FFmpegUnavailable):
                voice._screen_narration_audio(self.wav, label="Test phrase")

    def _provider(self, sentences, language, gender, build_dir):
        paths = []
        for index, _sentence in enumerate(sentences):
            path = Path(build_dir) / f"source-{index}.wav"
            _write_wav(path, [_tone(3.0)])
            paths.append(path)
        return paths

    def test_real_ffmpeg_join_is_screened_and_reported(self):
        text = "A small laboratory example with an audible test signal."
        with patch.dict(os.environ, {"TTS_ENGINE": "edge", "NVIDIA_TTS_ENABLED": "0",
                                     "TTS_REQUIRE_ENGINE": "", "NARRATION_MAX_CHARS_PER_SECOND": "26"}), \
             patch.object(voice, "_synth_all_edge", side_effect=self._provider):
            output, timings = voice._synthesise_raw(text, self.root, language="english")
        report = json.loads((self.root / "narration_synthesis_report.json").read_text())
        import hashlib
        self.assertEqual(report["audio_sha256"], voice._file_sha256(output))
        self.assertEqual(report["text_sha256"], hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertEqual(report["signal_screen"]["phrase_count"], 1)
        self.assertEqual(len(timings), 1)
        self.assertAlmostEqual(report["assembled_duration_seconds"], 3.0, delta=0.15)
        self.assertIn("does not recognise words", report["signal_screen"]["notice"])
        self.assertEqual(report["human_voice_review"], "pending")

    def test_bad_join_keeps_preexisting_output_and_does_not_write_a_success_report(self):
        previous = self.root / "voice.wav"
        previous.write_bytes(b"existing output; not a new success")

        def bad_join(wavs, pauses, out, speed=1.0):
            _write_wav(out, [_silence(3.0)])

        with patch.dict(os.environ, {"TTS_ENGINE": "edge", "NVIDIA_TTS_ENABLED": "0", "TTS_REQUIRE_ENGINE": ""}), \
             patch.object(voice, "_synth_all_edge", side_effect=self._provider), \
             patch.object(voice, "_join", side_effect=bad_join):
            with self.assertRaises(voice.NarrationIncompleteError):
                voice._synthesise_raw("A small laboratory example with an audible test signal.", self.root,
                                      language="english")
        self.assertEqual(previous.read_bytes(), b"existing output; not a new success")
        self.assertFalse((self.root / "narration_synthesis_report.json").exists())
        self.assertFalse(list(self.root.glob(".voice-*.wav")))

    def test_short_join_is_refused_even_if_it_is_audible(self):
        def short_join(wavs, pauses, out, speed=1.0):
            _write_wav(out, [_tone(0.5)])

        with patch.dict(os.environ, {"TTS_ENGINE": "edge", "NVIDIA_TTS_ENABLED": "0", "TTS_REQUIRE_ENGINE": ""}), \
             patch.object(voice, "_synth_all_edge", side_effect=self._provider), \
             patch.object(voice, "_join", side_effect=short_join):
            with self.assertRaisesRegex(voice.NarrationIncompleteError, "duration"):
                voice._synthesise_raw("A small laboratory example with an audible test signal.", self.root,
                                      language="english")
        self.assertFalse((self.root / "voice.wav").exists())

    def test_silent_chatterbox_output_never_becomes_a_cached_phrase(self):
        def silent_synth(text, language, path):
            _write_wav(path, [_silence(2.5)])

        with patch.dict(os.environ, {"CHATTERBOX_CACHE_DIR": str(self.root / "cache")}), \
             patch.object(voice, "_synth_chatterbox", side_effect=silent_synth):
            with self.assertRaises(voice.NarrationIncompleteError):
                voice._synth_all_chatterbox(["A short sentence to be spoken."], "english", self.root)
        self.assertFalse(list((self.root / "cache").glob("*.json")))
        self.assertFalse(list((self.root / "cache").glob("*.wav")))


if __name__ == "__main__":
    unittest.main()
