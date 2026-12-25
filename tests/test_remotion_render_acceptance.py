"""Opt-in real Remotion rendering acceptance, no provider calls or publishing."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from src.code_video_remotion import render_remotion
from core.ffmpeg_utils import probe_streams


@unittest.skipUnless(os.environ.get("STUDIO_REMOTION_ACCEPTANCE") == "1",
                     "Requires installed Remotion and browser dependencies")
class RemotionAcceptance(unittest.TestCase):
    def test_real_render_matrix(self):
        root = Path(os.environ["STUDIO_REMOTION_ARTIFACT_DIR"]).resolve()
        root.mkdir(parents=True, exist_ok=True)
        report = []
        # Keep the existing two-case top-level report contract; each case now
        # renders the original template and one additional cinematic template.
        for kind, vertical in (("text", False), ("bars", True)):
            with self.subTest(kind=kind, vertical=vertical):
                scene = dict(kind=kind, title="विज्ञान | Physics",
                             labels=["Energy", "तरंग"], values=[2, 4], seconds=2)
                output = root / (kind + ".mp4")
                render_remotion(scene, output, vertical=vertical)
                info = probe_streams(output)
                self.assertTrue(info["has_video"])
                self.assertFalse(info["has_audio"])
                self.assertEqual(info["video_codec"], "h264")
                self.assertEqual((info["width"], info["height"]),
                                 (1080, 1920) if vertical else (1920, 1080))
                self.assertAlmostEqual(info["duration_seconds"], 2, delta=.12)
                subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                                "-i", str(output), "-f", "null", "-"],
                               check=True, timeout=120)
                frames = []
                for index, timestamp in enumerate((0.25, 1.75)):
                    frame = root / f"{kind}-{index}.png"
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss",
                                    str(timestamp), "-i", str(output),
                                    "-frames:v", "1", str(frame)], check=True, timeout=60)
                    frames.append(frame.read_bytes())
                self.assertNotEqual(*frames, "Animation must change visible frames")
                extra_kind = "timeline" if kind == "text" else "diagram"
                extra_output = root / (extra_kind + ".mp4")
                render_remotion(dict(scene, kind=extra_kind), extra_output, vertical=vertical,
                                words=[{"start": .25, "end": .75, "text": "Energy"},
                                       {"start": 1.0, "end": 1.75, "text": "तरंग"}])
                extra = probe_streams(extra_output)
                self.assertTrue(extra["has_video"])
                self.assertFalse(extra["has_audio"])
                self.assertEqual(extra["video_codec"], "h264")
                self.assertEqual((extra["width"], extra["height"]),
                                 (1080, 1920) if vertical else (1920, 1080))
                self.assertAlmostEqual(extra["duration_seconds"], 2, delta=.12)
                subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                                "-i", str(extra_output), "-f", "null", "-"],
                               check=True, timeout=120)
                extra_frames = []
                for index, timestamp in enumerate((0.25, 1.75)):
                    frame = root / f"{extra_kind}-{index}.png"
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss",
                                    str(timestamp), "-i", str(extra_output),
                                    "-frames:v", "1", str(frame)], check=True, timeout=60)
                    extra_frames.append(frame.read_bytes())
                self.assertNotEqual(*extra_frames)
                report.append({"kind": kind, "vertical": vertical, "media": info,
                               "decoded": True, "frames_differ": True,
                               "additional_template": {"kind": extra_kind, "media": extra,
                                                       "decoded": True, "frames_differ": True}})
        (root / "acceptance.json").write_text(
            json.dumps({"status": "PASS", "cases": report}, indent=2), encoding="utf-8")


    def test_audio_bound_sequence_and_cache(self):
        """Real media with deterministic synthetic audio, not live speech evidence."""
        import hashlib
        import math
        import struct
        import wave
        from unittest.mock import patch
        from src.code_video_runner import build

        root = Path(os.environ["STUDIO_REMOTION_ARTIFACT_DIR"]).resolve() / "sequence"
        root.mkdir(parents=True, exist_ok=True)
        audio = root / "fixture.wav"
        words = [{"start": .5, "end": 1.0, "text": "Energy"},
                 {"start": 2.0, "end": 2.5, "text": "ऊर्जा"},
                 {"start": 3.0, "end": 3.5, "text": "wave"}]
        # Independent audio markers at the declared word windows. This is a
        # synthetic timing fixture, deliberately not represented as real TTS.
        rate = 16000
        samples = bytearray()
        for n in range(4 * rate):
            t = n / rate
            active = any(w["start"] <= t < w["end"] for w in words)
            value = int(8000 * math.sin(2 * math.pi * 440 * t)) if active else 0
            samples.extend(struct.pack("<h", value))
        with wave.open(str(audio), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(rate)
            stream.writeframes(samples)
        duration = probe_streams(audio)["duration_seconds"]
        self.assertEqual(duration, 4.0)
        (root / "word_timestamps.json").write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
        (root / "timing_report.json").write_text(json.dumps({
            "schema": 1, "source": "edge_tts_word_boundary", "status": "PASS",
            "fixture_only": True, "duration_seconds": duration, "word_count": len(words),
            "audio_sha256": hashlib.sha256(audio.read_bytes()).hexdigest()
        }), encoding="utf-8")
        scenes = [dict(kind="text", title="Energy", labels=["Physics"], values=[1], seconds=2),
                  dict(kind="diagram", title="ऊर्जा", labels=["Wave"], values=[1], seconds=2)]
        timed = {"scenes": scenes, "timing_bundle": str(root), "scene_word_counts": [1, 2]}
        # Explains-not-decorates contract: scene 1's label is spoken by its
        # narration ("ऊर्जा wave"), so the runner must declare a sync event
        # binding the label to the narrating word; scene 0's label ("Physics")
        # is never spoken and declares none (honest).
        from src.narration_visual_events import declared_label_events
        self.assertEqual(declared_label_events(scenes[0], "ऊर्जा wave"), [])
        self.assertEqual(declared_label_events(scenes[1], "ऊर्जा wave"),
                         [{"label": "Wave", "word_index": 1}])
        output, repeat, cache = root / "sequence.mp4", root / "repeat.mp4", root / "cache"
        with patch.dict(os.environ, {"STUDIO_MOTION_BACKEND": "remotion"}):
            build("Energy ऊर्जा wave", audio, output, cache, routed=True, timed_scenes=timed)
            self.assertEqual(len(list(cache.glob("*.mp4"))), 2)
            self.assertEqual(len(list(cache.glob("*.mp4.receipt.json"))), 2)
            # Cache reuse must actually avoid calling the renderer.
            with patch("src.code_video_remotion.render_remotion",
                       side_effect=AssertionError("Unexpected rerender on cache hit")):
                build("Energy ऊर्जा wave", audio, repeat, cache, routed=True, timed_scenes=timed)
        info = probe_streams(output)
        self.assertTrue(info["has_audio"] and info["has_video"])
        self.assertEqual(info["video_codec"], "h264")
        self.assertAlmostEqual(info["duration_seconds"], duration, delta=.12)
        streams = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)
        ], timeout=60))["streams"]
        video = next(s for s in streams if s["codec_type"] == "video")
        sound = next(s for s in streams if s["codec_type"] == "audio")
        self.assertEqual(int(video["nb_frames"]), 96)
        drift = abs(float(video["duration"]) - float(sound["duration"]))
        self.assertLessEqual(drift, .12)
        # Decode the audio and independently verify that tone markers survived
        # the final mux at the intended times (including silence between words).
        raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(output),
                                       "-map", "0:a:0", "-ac", "1", "-ar", str(rate),
                                       "-f", "s16le", "-"], timeout=60)
        pcm = struct.unpack("<" + "h" * (len(raw)//2), raw)
        def rms(start, end):
            window = pcm[round(start*rate):round(end*rate)]
            return math.sqrt(sum(v*v for v in window)/len(window))
        for start in (.6, 2.1, 3.1):
            self.assertGreater(rms(start, start+.15), 1000)
        for start in (.1, 1.3, 2.7):
            self.assertLess(rms(start, start+.1), 300)
        for item in (output, repeat):
            subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-nostdin",
                            "-i", str(item), "-f", "null", "-"], check=True, timeout=120)
        (root / "sequence_acceptance.json").write_text(json.dumps({
            "status": "PASS", "fixture": "synthetic_audio_markers_not_live_speech",
            "duration_seconds": duration, "video_frames": int(video["nb_frames"]),
            "stream_duration_drift_seconds": drift, "cache_reuse": True,
            "audio_markers_verified": True, "full_decode": True,
            "narration_sync_events_declared": True,
            "sync_event_scene1": [{"label": "Wave", "word_index": 1}]
        }, indent=2), encoding="utf-8")
