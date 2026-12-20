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

    def _exercise_peak_recovery(self, outputs, *, duration=286.516):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            audio=root/"voice.wav"
            audio.write_bytes(b"immutable narration fixture")
            measured=dict(input_i=-20.0,input_tp=-2.0,input_lra=1.9,
                          input_thresh=-30.0,target_offset=0.0)
            def render(args):
                Path(args[-1]).write_bytes(b"rendered audio fixture")
            def inspect(*args, **kwargs):
                self.assertEqual(kwargs["true_peak_target"],-1.5)
                return next(results)
            results=iter(outputs)
            with patch("src.narration_mastering.probe_streams",return_value={"has_audio":True,"duration_seconds":duration}), \
                 patch("src.narration_mastering.inspect_narration",return_value={"status":"PASS"}), \
                 patch("src.narration_mastering._run",side_effect=render) as run, \
                 patch("src.narration_mastering._measure",return_value=measured) as measure, \
                 patch("src.narration_mastering.inspect_audio",side_effect=inspect) as qa:
                result=master(audio,root/"out")
            self.assertEqual(audio.read_bytes(),b"immutable narration fixture")
            self.assertEqual(json.loads((root/"out/mastering_report.json").read_text()),result)
            self.assertEqual((root/"out/master.wav").exists(),result["status"]=="TECHNICAL_PASS")
            self.assertEqual(qa.call_count,len(result["normalization_attempts"]))
            # Each encoded candidate is independently measured; every
            # normalization starts with the same premaster, not prior output.
            self.assertEqual(run.call_count,1+qa.call_count)
            for call in run.call_args_list[1:]:
                argv=call.args[0]
                self.assertEqual(Path(argv[argv.index("-i")+1]).name,"premaster.wav")
            processing=[call.args[2] for call in measure.call_args_list
                        if not call.kwargs]
            self.assertEqual(processing,[a["processing_true_peak_target"]
                                         for a in result["normalization_attempts"]])
            return result

    @staticmethod
    def _qa(peak, **changes):
        metrics=dict(integrated_lufs=-16.03,true_peak_dbfs=peak,loudness_range_lu=1.9,
                     clipped_samples=0,long_silence_count=0)
        metrics.update(changes)
        return {"status":"REVIEW","metrics":metrics}

    def test_measured_resampling_overshoot_recovers(self):
        # Actual failed PN-016 English five-minute metrics: -16.03 LUFS,
        # -1.32 dBTP, no clipping or long silences.
        result=self._exercise_peak_recovery([self._qa(-1.32),self._qa(-1.55)])
        self.assertEqual(result["status"],"TECHNICAL_PASS")
        self.assertEqual(result["true_peak_target"],-1.5)
        self.assertEqual(result["processing_true_peak_target"],-1.83)
        self.assertEqual([a["accepted"] for a in result["normalization_attempts"]],[False,True])

    def test_persistent_peak_overshoot_fails_closed(self):
        result=self._exercise_peak_recovery([self._qa(-1.32)]*3)
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(len(result["normalization_attempts"]),3)
        self.assertTrue(all(not a["accepted"] for a in result["normalization_attempts"]))

    def test_non_peak_failures_do_not_retry(self):
        for changes in ({"clipped_samples":1},{"long_silence_count":1},
                        {"integrated_lufs":-18.0},{"true_peak_dbfs":None}):
            with self.subTest(changes=changes):
                result=self._exercise_peak_recovery([self._qa(-1.32,**changes)])
                self.assertEqual(result["status"],"REVIEW")
                self.assertEqual(len(result["normalization_attempts"]),1)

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
