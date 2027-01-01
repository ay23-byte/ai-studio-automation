import json
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import patch

from core.ffmpeg_utils import ffmpeg_bin
from src.narration_mastering import (DEFAULT_SIBILANCE_THRESHOLD_DB, MAX_DE_ESSENTIAL_CUT_DB,
                                     _chapter_ranges, _deess_threshold, _verify, de_ess, deess_filter,
                                     master, measure_sibilance)


def _ffmpeg_available():
    return bool(shutil.which("ffmpeg") or Path(ffmpeg_bin()).exists())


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


class MeasuredDeEssingTests(unittest.TestCase):
    """Mission 03 item 20: de-essing that is measured, conditional and reported.

    FFmpeg has no de-esser, so the cut is a parametric EQ applied only when the
    5-9 kHz band is actually loud relative to the speech band. The most important
    assertion here is the negative one: a smooth voice must come out untouched.
    An inverted comparison applied the maximum 7 dB cut to the smoothest signal,
    which would have dulled every narration in the studio while looking like a
    feature.
    """

    @classmethod
    def setUpClass(cls):
        cls.ffmpeg = _ffmpeg_available()
        if not cls.ffmpeg:
            return
        cls.tmp = Path(tempfile.mkdtemp())
        cls.samples = {}
        for label, gain in (("smooth", 0.05), ("normal", 0.15), ("harsh", 0.60), ("extreme", 2.0)):
            path = cls.tmp / f"{label}.wav"
            subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error",
                            "-f", "lavfi", "-i", "sine=frequency=150:sample_rate=48000:duration=3",
                            "-f", "lavfi", "-i", "anoisesrc=color=pink:sample_rate=48000:duration=3",
                            "-filter_complex",
                            f"[1:a]highpass=f=5000,lowpass=f=9000,volume={gain}[h];"
                            f"[0:a]volume=0.8[v];[v][h]amix=inputs=2:duration=first:normalize=0[out]",
                            "-map", "[out]", "-ac", "1", "-c:a", "pcm_s16le", str(path)], check=True)
            cls.samples[label] = path

    def setUp(self):
        if not self.ffmpeg:
            self.skipTest("FFmpeg is required to measure sibilance")

    def test_measurement_is_relative_and_finite(self):
        row = measure_sibilance(self.samples["harsh"])
        self.assertEqual(row["band_hz"], [5000, 9000])
        for key in ("sibilant_band_db", "speech_band_db", "relative_sibilance_db"):
            self.assertTrue(math.isfinite(row[key]), key)

    def test_more_hiss_measures_closer_to_zero(self):
        readings = {label: measure_sibilance(path)["relative_sibilance_db"]
                    for label, path in self.samples.items()}
        self.assertLess(readings["smooth"], readings["harsh"])
        self.assertLess(readings["harsh"], readings["extreme"])

    def test_smooth_voices_are_left_entirely_alone(self):
        for label in ("smooth", "normal"):
            row = measure_sibilance(self.samples[label])
            chain, cut = deess_filter(row["relative_sibilance_db"])
            with self.subTest(label=label):
                self.assertEqual(chain, "")
                self.assertEqual(cut, 0.0)

    def test_harsh_voices_are_treated_and_the_treatment_measurably_works(self):
        for label in ("harsh", "extreme"):
            before = measure_sibilance(self.samples[label])
            chain, cut = deess_filter(before["relative_sibilance_db"])
            with self.subTest(label=label):
                self.assertTrue(chain)
                self.assertGreater(cut, 0.0)
                out = self.tmp / f"{label}_deessed.wav"
                subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(self.samples[label]),
                                "-af", f"highpass=f=75,lowpass=f=14500,{chain}",
                                "-c:a", "pcm_s16le", str(out)], check=True)
                after = measure_sibilance(out)
                self.assertLess(after["relative_sibilance_db"], before["relative_sibilance_db"])

    def test_cut_scales_and_stays_capped(self):
        self.assertEqual(deess_filter(-40.0)[1], 0.0)
        mild, mild_cut = deess_filter(-14.0)
        severe, severe_cut = deess_filter(-2.0)
        self.assertGreater(severe_cut, mild_cut)
        self.assertLessEqual(severe_cut, MAX_DE_ESSENTIAL_CUT_DB)

    def test_threshold_is_configurable_and_forgiving_of_bad_values(self):
        import os as _os
        with mock.patch.dict(_os.environ, {"STUDIO_DEESS_THRESHOLD_DB": "-25"}):
            self.assertEqual(_deess_threshold(), -25.0)
            self.assertTrue(deess_filter(-20.0)[0])          # now above threshold
        with mock.patch.dict(_os.environ, {"STUDIO_DEESS_THRESHOLD_DB": "not-a-number"}):
            self.assertEqual(_deess_threshold(), DEFAULT_SIBILANCE_THRESHOLD_DB)
        with mock.patch.dict(_os.environ, {"STUDIO_DEESS_THRESHOLD_DB": ""}):
            self.assertEqual(_deess_threshold(), DEFAULT_SIBILANCE_THRESHOLD_DB)

    def test_silence_is_refused_rather_than_maximally_treated(self):
        # Both bands sit at the encoder noise floor, so their ratio measures 0.0 dB --
        # which is the *most* sibilant reading the scale allows. Without the signal
        # floor guard a silent file would take the maximum top-end cut.
        import os
        silent = self.tmp / "silence.wav"
        subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "anullsrc=r=48000:cl=mono", "-t", "1", str(silent)], check=True)
        with self.assertRaises(ValueError):
            measure_sibilance(silent)
        with mock.patch.dict(os.environ, {"STUDIO_DEESS": "1"}):
            chain, report = de_ess(silent)
        self.assertEqual(chain, "")
        self.assertFalse(report["de_essing"]["applied"])
        self.assertIn("could not be measured", report["de_essing"]["reason"])
