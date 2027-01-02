"""Offline regressions for the real format routing, extraction and evidence path."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core import production_speech, voice
from core.news_programme_voice import scene_ranges, render_programme
from core.news_short_evidence import verify_news_narrations
from core.narration_integrity import narration_identity
from core.transformer_motion import plan
from scripts.phase8_cases import SHORTS_SCRIPTS


class ProgrammeVoice(unittest.TestCase):
    def test_legacy_news_cli_and_profile_restoration(self):
        with patch.dict(os.environ, {"STUDIO_PRODUCTION_NARRATION": "verified-v1",
                                     "TTS_ENGINE": "edge"}, clear=True):
            for lang in ("english", "hindi", "hinglish"):
                with production_speech.format_settings("daily_news", lang):
                    engine = "chatterbox" if lang == "english" else "edge"
                    self.assertEqual(os.environ["TTS_ENGINE"], engine)
                    self.assertEqual(os.environ["TTS_REQUIRE_ENGINE"], engine)
                    self.assertEqual(os.environ["TTS_DELIVERY_PROFILE"], "daily_news")
                self.assertNotIn("TTS_REQUIRE_ENGINE", os.environ)
            os.environ["TTS_REQUIRE_ENGINE"] = "chatterbox"
            with production_speech.format_settings("daily_news", "hindi"):
                with self.assertRaisesRegex(ValueError, "qualified"):
                    with production_speech.production_session("hindi", "male", None):
                        self.fail("conflicting engine entered production")

    def test_direct_edge_formats_and_authored_override(self):
        with patch.dict(os.environ, {"TTS_ENGINE":"edge"}, clear=True):
            for profile, rate in (("general_shorts", "+10%"), ("longform_documentary", "+4%")):
                with production_speech.format_settings(profile, "hindi"):
                    self.assertEqual(voice._prosody(1, 3, "एक तरंग।")[0], rate)
            os.environ["TTS_RATE"] = "+1%"
            with production_speech.format_settings("general_shorts", "hindi"):
                self.assertEqual(voice._prosody(1, 3, "एक तरंग।")[0], "+1%")

    def test_three_language_motion(self):
        for (length, language), source in SHORTS_SCRIPTS.items():
            script = dict(source, category="physics")
            views = [plan(script, scene) for scene in script["scenes"]]
            self.assertEqual([v for v in views if v],
                             ["windings" if length == 30 else "primary", "flux", "induction", "ratio"])
            self.assertIsNone(plan(script, {"say":"दो अलग कुंडली कोर पर नहीं हैं।"}))
            self.assertIsNone(plan(script, {"say":"A coil without a magnetic field or alternating current."}))

    def test_only_scene_onsets_are_eased(self):
        with patch.object(subprocess, "run") as run:
            voice._join(["a", "b", "c"], [0.05, 0.25, 0], "master", scene_gaps=[0, 0.25, 0.25])
        args = run.call_args.args[0]
        graph = args[args.index("-filter_complex") + 1].split(";")
        self.assertNotIn("afade", graph[0] + graph[1])
        self.assertIn("afade=t=in", graph[2])
        self.assertIn("apad=pad_dur=0.250", graph[1])

    def test_invalid_scene_maps(self):
        for timings in ([(0,1,"A B")], [(0,1,"A"),(1,2,"B")],
                        [(0,1,"A"),(1.25,2,"C")], [(0,1,"A"),(1.25,2,"B"),(2,3,"C")]):
            with self.assertRaises(ValueError):
                scene_ranges(["A","B"],timings,2)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_master_to_short_scenes_and_tamper_detection(self):
        scenes = [{"say": t} for t in ("पहली खबर।", "दूसरी खबर।", "अंतिम खबर।")]
        def tones(lines, language, gender, root):
            paths = []
            for i in range(len(lines)):
                wav = Path(root)/f"s{i}.wav"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                f"sine=frequency={300+i*80}:duration=2.2", str(wav)], check=True)
                paths.append(wav)
            return paths
        def fixture(*args, **kwargs):
            audio, times = voice._synthesise_raw(*args, **kwargs)
            p = audio.parent / "narration_synthesis_report.json"
            r = json.loads(p.read_text())
            r.update(speaker_reference_sha256="fixture", actual_engine="test-tone")
            p.write_text(json.dumps(r))
            return audio, times
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"TTS_ENGINE":"edge", "PATH":os.environ["PATH"]},clear=True), \
                patch.object(voice, "_synth_all_edge", side_effect=tones), \
                production_speech.format_settings("daily_news","hindi"):
            root = Path(tmp) / "build"
            master = render_programme(scenes, root, "hindi", "male", fixture, "")
            report = json.loads((master.parent / "narration_synthesis_report.json").read_text())
            self.assertGreater(report["assembled_duration_seconds"], 6)
            self.assertEqual([r["rate"] for r in report["edge_first_pass_requests"]], ["+9%", "+8%", "+6%"])
            records = []
            for i, scene in enumerate(scenes):
                folder = root / f"voice_{i:02d}"
                identity, r = narration_identity(folder/"voice.wav", folder/"narration_synthesis_report.json", scene["say"])
                self.assertLess(r["assembled_duration_seconds"], 6)
                self.assertNotIn("strict_narration_qa",r)
                records.append(dict(identity, scene=i+1))
            verify_news_narrations(scenes, {"narration_scenes":records}, tmp)
            master.write_bytes(b"replaced")
            with self.assertRaises(ValueError):
                verify_news_narrations(scenes, {"narration_scenes":records}, tmp)
