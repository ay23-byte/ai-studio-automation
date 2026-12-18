"""Explicit live TTS + real Remotion + local independent QA acceptance.

No synthetic substitution, no publishing, no automatic model downloads.
Each case retains its outcome even when another case fails.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from core.ffmpeg_utils import probe_streams
from src.code_video_tts_events import capture
from src.code_video_word_integration import read_bundle
from src.code_video_sync_repair import run


@unittest.skipUnless(os.environ.get("STUDIO_LIVE_SYNC_QA_ACCEPTANCE") == "1",
                     "Explicit live independent QA acceptance required")
class LiveSyncQAAcceptance(unittest.TestCase):
    def test_real_multilingual_qa_matrix(self):
        root = Path(os.environ["STUDIO_REMOTION_ARTIFACT_DIR"]).resolve() / "live-sync-qa"
        root.mkdir(parents=True, exist_ok=False)
        model = Path(os.environ["STUDIO_LOCAL_WHISPER_MODEL"]).resolve()
        self.assertTrue(model.is_dir(), "Local Whisper model is required")
        cases = [
            ("english", "en-IN-NeerjaNeural", "Light travels through space. Waves carry energy."),
            ("hindi", "hi-IN-MadhurNeural", "प्रकाश अंतरिक्ष में चलता है। तरंगें ऊर्जा ले जाती हैं।"),
            ("hinglish", "hi-IN-MadhurNeural", "Light अंतरिक्ष में चलता है। Waves ऊर्जा ले जाती हैं।"),
        ]
        results = []
        for language, voice, script in cases:
            row = {"language": language, "voice": voice, "status": "REVIEW"}
            results.append(row)
            try:
                bundle = root / language
                asyncio.run(capture(script, voice, bundle))
                audio = bundle / "narration.mp3"
                duration = probe_streams(audio)["duration_seconds"]
                words = read_bundle(bundle, audio, duration)
                if len(words) < 4:
                    raise ValueError("Insufficient observed words")
                mid = len(words)//2
                scenes = [dict(kind="text", title="Light", labels=["Propagation"], values=[1], seconds=2),
                          dict(kind="diagram", title="Waves", labels=["Energy transfer"], values=[1], seconds=2)]
                output = bundle / "final.mp4"
                with patch.dict(os.environ, {"STUDIO_MOTION_BACKEND": "remotion"}):
                    qa = run(script, audio, {"scenes": scenes, "timing_bundle": str(bundle),
                             "scene_word_counts": [mid, len(words)-mid]}, output,
                             bundle / "cache", model, language)
                row["qa"] = qa
                if qa["status"] != "PASS":
                    continue
                info = probe_streams(output)
                if not info["has_video"] or not info["has_audio"] or abs(info["duration_seconds"]-duration) > .12:
                    raise ValueError("Accepted candidate media mismatch")
                with output.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if qa["attempts"][-1]["sha256"] != digest:
                    raise ValueError("Accepted candidate digest mismatch")
                row.update(status="PASS", duration_seconds=duration, video_sha256=digest)
            except Exception as exc:
                row["error_type"] = type(exc).__name__
        summary = {"status": "PASS" if all(r["status"]=="PASS" for r in results) else "REVIEW",
                   "scope": "live_speech_and_sampled_visual_word_presence",
                   "production_certified": False, "cases": results}
        (root / "acceptance.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        self.assertEqual(summary["status"], "PASS", "See live-sync-qa/acceptance.json")
