import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.narration_mastering import _chapter_ranges, _verify, master


class MasteringTests(unittest.TestCase):
    def test_measurement_gate(self):
        metrics=dict(integrated_lufs=-16,true_peak_dbfs=-1.5,clipped_samples=0,long_silence_count=0)
        self.assertTrue(_verify(metrics,-16,-1.5))
        for key,value in (("integrated_lufs",math.nan),("true_peak_dbfs",-.5),
                          ("clipped_samples",1),("long_silence_count",1)):
            self.assertFalse(_verify(dict(metrics,**{key:value}),-16,-1.5))

    def test_chapter_coverage(self):
        self.assertEqual(len(_chapter_ranges(None,300)),1)
        with self.assertRaises(ValueError):
            _chapter_ranges([dict(chapter="A",start=1,end=300)],300)

    def test_failed_input_screen_never_emits_master(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            audio=root/"voice.wav"
            audio.write_bytes(b"fixture")
            with patch("src.narration_mastering.probe_streams",return_value={"has_audio":True,"duration_seconds":10}), patch("src.narration_mastering.inspect_narration",return_value={"status":"FAIL","noise_floor_db":-math.inf}):
                result=master(audio,root/"out")
            self.assertEqual(result["status"],"REVIEW")
            self.assertFalse((root/"out/master.wav").exists())
            self.assertTrue((root/"out/mastering_report.json").exists())
            persisted=json.loads((root/"out/mastering_report.json").read_text())
            self.assertIsNone(persisted["input_noise_screen"]["noise_floor_db"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
    def test_real_ffmpeg_mastering(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            audio=root/"voice.wav"
            # Modulated synthetic tone: technical test only, not speech quality evidence.
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",
                "aevalsrc=0.12*sin(2*PI*440*t)*(0.7+0.3*sin(2*PI*2*t)):s=48000:d=12",
                "-c:a","pcm_s16le",str(audio)],check=True,timeout=30)
            # Noise-floor screening is calibrated for speech, not this synthetic tone.
            with patch("src.narration_mastering.inspect_narration",return_value={"status":"REVIEW","fixture_only":True}):
                report=master(audio,root/"out",chapters=[dict(chapter="A",start=0,end=6),dict(chapter="B",start=6,end=12)])
            self.assertEqual(report["status"],"TECHNICAL_PASS",report)
            self.assertTrue((root/"out/master.wav").is_file())
            self.assertLessEqual(report["chapter_loudness_spread_lu"],3)
            self.assertFalse(report["production_certified"])
