"""Offline real-FFmpeg controller smoke; no network, LLM, publishing or secrets."""
import json
import subprocess

import pytest
from core.ffmpeg_utils import ffmpeg_bin, tools_available, probe_streams
from src.studio_controller import run


def test_real_review_only_physics_short(tmp_path):
    pytest.importorskip("PIL")
    if not all(tools_available().values()):
        pytest.skip("FFmpeg/FFprobe unavailable")
    audio=tmp_path/"voice.wav"
    subprocess.run([ffmpeg_bin(),"-nostdin","-v","error","-f","lavfi",
                    "-i","sine=frequency=440:duration=2","-ac","1",str(audio)],
                   check=True,timeout=30)
    scenes=[{"kind":"wave","title":"Wave demonstration","labels":["illustrative"],
             "values":[1],"seconds":2},
            {"kind":"bars","title":"Illustrative plot","labels":["sample"],
             "values":[3],"seconds":2}]
    (tmp_path/"scenes.json").write_text(json.dumps(scenes),encoding="utf-8")
    (tmp_path/"transcript.txt").write_text("Wave demonstration with illustrative plot.",encoding="utf-8")
    (tmp_path/"job.json").write_text(json.dumps({
        "version":1,"mode":"auto","content_type":"physics_short",
        "inputs":{"audio":"voice.wav","scenes":"scenes.json","transcript":"transcript.txt"},
        "options":{}
    }),encoding="utf-8")
    report=run(tmp_path/"job.json")
    assert report["editorial"]=="REVIEW_REQUIRED"
    assert report["release_eligible"] is False
    info=probe_streams(tmp_path/"final.mp4")
    assert info["has_audio"] and info["has_video"]
    assert info["video_codec"]=="h264"
    assert (info["width"],info["height"])==(1080,1920)
    quality=json.loads((tmp_path/"final.studio_quality.json").read_text(encoding="utf-8"))
    assert quality["checks"]["technical"]=="PASS"
    assert quality["checks"]["captions"]=="REVIEW"
    assert json.loads((tmp_path/"captions.timing.json").read_text())["word_aligned"] is False
    assert quality["checks"]["factual"]=="REVIEW"
    assert quality["release_eligible"] is False
