import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core import chapter_recovery, recovery, studio_feedback, voice
from src.narration_phrase_qa import score


class Continuity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_real_news_examples(self):
        for lang in ("hindi", "hinglish"):
            self.assertEqual(score("अमरीका अमरीकी बाज़ार", "अमेरिका अमेरिकी बाजार", language=lang)["status"], "PASS")
            self.assertEqual(score("वर्ष दो हज़ार बयालीस तक", "वर्ष 2022 तक", language=lang)["status"], "REVIEW")
        self.assertEqual(voice.shipped_pronunciation_map("hindi")["अमरीका"], "अमेरिका")
        memory = self.root / "memory.json"
        memory.write_text(json.dumps({"hindi":{"2022":"2042"}}))
        with patch.dict(os.environ, STUDIO_PRONUNCIATIONS=str(memory)), self.assertRaises(ValueError):
            studio_feedback.memory("hindi")

    def test_pending_audio_survives_transport_failure(self):
        class ConnectionClosedBeforeAudio(RuntimeError):
            pass
        calls = []
        async def synth(text, speaker, rate, pitch, path):
            calls.append(text)
            if len(calls) == 2:
                raise ConnectionClosedBeforeAudio()
            path.write_bytes(b"a" * 120)
        with patch.dict(os.environ, STUDIO_EDGE_CACHE=str(self.root / "cache"),
                        STUDIO_STRICT_NARRATION_QA="1", EDGE_TTS_VOICE_PASSES="1"), \
             patch.object(voice, "_edge_module"), patch.object(voice, "_edge_voice_candidates", return_value=["v"]), \
             patch.object(voice, "_synth_edge", synth), patch.object(voice, "_to_wav", shutil.copyfile), \
             patch.object(voice, "_screen_narration_audio"), patch.object(voice, "_LAST_EDGE_VOICE"), \
             patch.object(voice, "_LAST_EDGE_FAILURES"):
            args = (["one", "two"], "hindi", "male", self.root)
            with self.assertRaises(RuntimeError) as exc:
                voice._synth_all_edge(*args)
            self.assertTrue(voice._transport_failure(exc.exception))
            self.assertFalse((self.root / "cache").exists())
            voice._synth_all_edge(*args)
            self.assertEqual(calls, ["one", "two", "two"])
            self.assertFalse((self.root / ".pending-edge").exists())
            self.assertTrue(recovery.classify_error("VoiceTransportError: Edge disconnected")[0])
            self.assertFalse(recovery.classify_error("VoiceProviderUnavailable: missing")[0])

    def test_retention_aggregate_directs_picture_only(self):
        data = [{"id":str(i), "retention":[1.] + [.8]*10} for i in range(3)]
        profile = studio_feedback.retention_profile(data)
        path = self.root / "retention.json"
        path.write_text(json.dumps({"shorts":profile}))
        with patch.dict(os.environ, STUDIO_RETENTION_PROFILE=str(path)):
            weak = studio_feedback.pacing("shorts")
        self.assertEqual(weak, [0])
        self.assertEqual(studio_feedback.direct([], "still", "test", 0, 0, 2, 40, weak)[0]["framing"], "push_in")
        self.assertEqual(studio_feedback.direct([], "graphic", "test", 0, 0, 2, 40, weak), [])
        self.assertFalse(studio_feedback.retention_profile(data[:2])["median_drop"])
        with self.assertRaises(ValueError):
            studio_feedback.retention_profile(data + data)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_two_real_chapters_resume_and_repair_corruption(self):
        valid = []
        for i, color in enumerate(["red","green","blue","yellow"]):
            path = self.root / f"{i}.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            f"color={color}:s=160x90:r=30:d=1.4", "-c:v", "libx264", str(path)],
                           timeout=25, check=True)
            valid.append((i, path, 1., {"_chapter_index":i//2}))
        def render():
            with patch.dict(os.environ, STUDIO_CHAPTER_CACHE=str(self.root / "chapters")):
                parts, durations, transitions = chapter_recovery.join(
                    valid, ["fade","wipeleft","fade"], .4, self.root)
            self.assertEqual(durations, [2.,2.])
            self.assertEqual(transitions, ["wipeleft"])
            rows = json.loads((self.root / "chapter_progress.json").read_text())["completed"]
            return parts, [r["reused"] for r in rows]
        parts, reused = render()
        self.assertEqual(reused, [False,False])
        self.assertEqual(render()[1], [True,True])
        parts[0].write_bytes(b"bad")
        self.assertEqual(render()[1], [False,True])

    def test_series_requires_real_evidence(self):
        from scripts.documentary_series import workflow, check_video
        from core.review_contract import sha256_file
        import yaml
        source = workflow("trial/test-series")
        matrix = yaml.safe_load(source)["jobs"]["build"]["strategy"]["matrix"]
        self.assertEqual(matrix, {"cycle":[1,2,3], "minutes":[10,20,30]})
        self.assertNotIn("needs.request", source)
        self.assertNotIn("alert_on_failure", source)
        self.assertIn("production_acceptance.py verdict", source)
        self.assertNotIn("contents: write", source)
        with self.assertRaises(ValueError):
            workflow("main")
        output = self.root / "output"
        output.mkdir()
        path = output / "example.mp4"
        path.write_bytes(b"fixture")
        build = self.root / "build/job_1"
        build.mkdir(parents=True)
        report = {"job_id":1, "outcome":"built", "output":{"file":path.name},
                  "delivery_review":{"video":{"status":"SAMPLED","video_sha256":sha256_file(path)}}}
        (output / "run_report.json").write_text(json.dumps(report))
        score = {"certified":True, "all_mandatory_gates_pass":True, "unmeasured_categories":[],
                 "total_earned":95}
        (build/"production_scorecard.json").write_text(json.dumps(score))
        check_video(self.root)
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            check_video(self.root)
