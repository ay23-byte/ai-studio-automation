"""Opt-in live multilingual TTS acceptance; never uploads or uses user data.

Run with STUDIO_LIVE_TTS_ACCEPTANCE=1 and installed Remotion/Edge TTS.
Provider word boundaries are checked against decoded audio energy, not an
independent lexical speech recognizer.
"""
import asyncio
import json
import math
import os
from pathlib import Path
import subprocess
import unittest
from array import array
from unittest.mock import patch

from core.ffmpeg_utils import probe_streams
from src.code_video_tts_events import capture
from src.code_video_runner import build
from src.code_video_word_integration import localize_words, read_bundle


@unittest.skipUnless(os.environ.get("STUDIO_LIVE_TTS_ACCEPTANCE") == "1",
                     "Explicit live speech acceptance opt-in required")
class LiveSpeechAcceptance(unittest.TestCase):
    def test_multilingual(self):
        root = Path(os.environ["STUDIO_REMOTION_ARTIFACT_DIR"]).resolve() / "live-speech"
        root.mkdir(parents=True, exist_ok=True)
        cases = [
            ("english", "en-IN-NeerjaNeural", "Energy moves through matter. Waves carry energy across space."),
            ("hindi", "hi-IN-MadhurNeural", "ऊर्जा पदार्थ में फैलती है। तरंगें ऊर्जा को आगे ले जाती हैं।"),
            ("hinglish", "hi-IN-MadhurNeural", "Energy तरंगों के साथ आगे बढ़ती है। Waves ऊर्जा लेकर जाती हैं।"),
        ]
        results = []
        for language, voice, text in cases:
            with self.subTest(language=language):
                bundle = root / language
                asyncio.run(capture(text, voice, bundle))
                audio = bundle / "narration.mp3"
                duration = probe_streams(audio)["duration_seconds"]
                words = read_bundle(bundle, audio, duration)
                self.assertGreaterEqual(len(words), 4)
                midpoint = len(words)//2
                scenes = [dict(kind="text", title="Energy | ऊर्जा", labels=["Science"], values=[1], seconds=2),
                          dict(kind="diagram", title="Waves | तरंगें", labels=["Physics"], values=[1], seconds=2)]
                counts = [midpoint, len(words)-midpoint]
                cues, groups = localize_words(scenes, duration, words, counts)
                video = bundle / "final.mp4"
                with patch.dict(os.environ, {"STUDIO_MOTION_BACKEND": "remotion"}):
                    build(text, audio, video, bundle / "cache", routed=True,
                          timed_scenes={"scenes": scenes, "timing_bundle": str(bundle), "scene_word_counts": counts})
                info = probe_streams(video)
                self.assertTrue(info["has_audio"] and info["has_video"])
                self.assertAlmostEqual(info["duration_seconds"], duration, delta=.12)
                streams = json.loads(subprocess.check_output(["ffprobe", "-v", "error",
                    "-show_streams", "-of", "json", str(video)], timeout=60))["streams"]
                v = next(s for s in streams if s["codec_type"] == "video")
                a = next(s for s in streams if s["codec_type"] == "audio")
                drift = abs(float(v["duration"])-float(a["duration"]))
                self.assertLessEqual(drift, .12)
                self.assertLessEqual(abs(int(v["nb_frames"])-round(duration*24)), 1)
                # Check measured energy within provider-reported speech windows.
                raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(video),
                     "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], timeout=60)
                pcm = array("h")
                pcm.frombytes(raw)
                energetic = 0
                for w in words:
                    window = pcm[round(w["start"]*16000):round(w["end"]*16000)]
                    if window and math.sqrt(sum(x*x for x in window)/len(window)) > 100:
                        energetic += 1
                coverage = energetic/len(words)
                self.assertGreaterEqual(coverage, .8)
                subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                    "-i", str(video), "-f", "null", "-"], check=True, timeout=120)
                results.append({"language": language, "voice": voice, "word_count": len(words),
                    "duration_seconds": duration, "stream_drift_seconds": drift,
                    "speech_window_energy_coverage": coverage, "full_decode": True,
                    "independent_lexical_alignment": "NOT_VERIFIED"})
        self.assertEqual(len(results), 3)
        (root / "live_acceptance.json").write_text(json.dumps({
            "status": "PASS", "cases": results, "pronunciation_review": "REQUIRED"
        }, ensure_ascii=False, indent=2), encoding="utf-8")
