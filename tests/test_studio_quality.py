import json
from unittest.mock import patch

import pytest
from src import studio_quality as quality


def test_caption_timing_and_text(tmp_path):
    path=tmp_path/"subs.srt"
    path.write_text("1\n00:00:00,000 --> 00:00:00,900\nHello world\n",encoding="utf-8")
    assert quality.check_captions(path,1)["status"]=="PASS"
    assert quality.check_captions(path,.5)["status"]=="FAIL"


def test_reject_malformed_captions(tmp_path):
    path=tmp_path/"subs.srt"
    path.write_text("not an SRT file",encoding="utf-8")
    assert quality.check_captions(path,2)["status"]=="FAIL"


def test_quality_report_never_approves_upload(tmp_path):
    clip=tmp_path/"final.mp4"
    clip.write_bytes(b"synthetic sample")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("PASS",["fixture inspected"],[])), \
         patch("core.audio_quality.inspect_audio",return_value={"status":"PASS"}):
        report=quality.inspect(clip,"physics_short",report_file=tmp_path/"report.json")
    assert report["checks"]["technical"]=="PASS"
    assert report["status"]=="REVIEW_REQUIRED"
    assert report["release_eligible"] is False
    assert report["checks"]["factual"]=="REVIEW"
    assert json.loads((tmp_path/"report.json").read_text())["video_sha256"]==quality._hash(clip)


def test_quality_fails_when_decoding_fails(tmp_path):
    clip=tmp_path/"broken.mp4"
    clip.write_bytes(b"broken media")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("FAIL",["decode refused"],["decode refused"])):
        report=quality.inspect(clip,"documentary")
    assert report["status"]=="FAIL"
    assert report["release_eligible"] is False
    assert "decode refused" in report["issues"]

def test_bad_audio_meter_blocks_review(tmp_path):
    clip=tmp_path/"bad-audio.mp4"
    clip.write_bytes(b"fake")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("PASS",["probe fixture"],[])), \
         patch("core.audio_quality.inspect_audio",
               return_value={"status":"FAIL","issues":["Clipping detected"]}):
        report=quality.inspect(clip,"news_short")
    assert report["checks"]["audio"]=="FAIL"
    assert report["status"]=="FAIL"
    assert "Clipping detected" in report["issues"]

def test_audio_meter_timeout_blocks_review(tmp_path):
    import subprocess
    clip=tmp_path/"timeout.mp4"
    clip.write_bytes(b"fake")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("PASS",["probe fixture"],[])), \
         patch("core.audio_quality.inspect_audio",
               side_effect=subprocess.TimeoutExpired("ffmpeg",1)):
        report=quality.inspect(clip,"physics_short")
    assert report["checks"]["audio"]=="FAIL"
    assert report["release_eligible"] is False


def test_studio_blocks_severely_underexposed_video(tmp_path):
    clip=tmp_path/"unusable.mp4"
    clip.write_bytes(b"fixture")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("PASS",["decoded"],[])), \
         patch("core.audio_quality.inspect_audio",return_value={"status":"PASS"}), \
         patch("core.visual_consistency.media_picture_problem",
               return_value="Visual is severely underexposed."):
        report=quality.inspect(clip,"documentary")
    assert report["checks"]["visual"]=="FAIL"
    assert report["status"]=="FAIL"
    assert report["visual_screening"]["status"]=="FAIL"
    assert "underexposed" in report["issues"][0]
    assert report["release_eligible"] is False


def test_sampled_picture_does_not_prove_visual_relevance(tmp_path):
    clip=tmp_path/"review.mp4"
    clip.write_bytes(b"fixture")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("PASS",["decoded"],[])), \
         patch("core.audio_quality.inspect_audio",return_value={"status":"PASS"}), \
         patch("core.visual_consistency.media_picture_problem",return_value=None):
        report=quality.inspect(clip,"physics_short")
    assert report["checks"]["visual"]=="REVIEW"
    assert report["visual_screening"]["status"]=="REVIEW"
    assert report["release_eligible"] is False


def test_visual_scanner_failure_fails_closed(tmp_path):
    import subprocess
    clip=tmp_path/"scanning.mp4"
    clip.write_bytes(b"fixture")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("PASS",["decoded"],[])), \
         patch("core.audio_quality.inspect_audio",return_value={"status":"PASS"}), \
         patch("core.visual_consistency.media_picture_problem",
               side_effect=subprocess.TimeoutExpired("ffmpeg",1)):
        report=quality.inspect(clip,"news_short")
    assert report["checks"]["visual"]=="FAIL"
    assert report["release_eligible"] is False


def test_structurally_valid_estimated_captions_still_require_listening(tmp_path):
    video=tmp_path/"review.mp4"
    video.write_bytes(b"fixture")
    caption=tmp_path/"captions.srt"
    caption.write_text("1\\n00:00:00,000 --> 00:00:00,800\\nHello world\\n",
                       encoding="utf-8")
    with patch.object(quality.packaging,"technical_findings",
                      return_value=("PASS",["decoded"],[])), \
         patch("core.audio_quality.inspect_audio",return_value={"status":"PASS"}), \
         patch("core.visual_consistency.media_picture_problem",return_value=None), \
         patch.object(quality.contract,"probe_video",
                      return_value={"duration_seconds":1.0}):
        report=quality.inspect(video,"physics_short",captions=caption)
    assert report["captions"]["status"]=="PASS"
    assert report["checks"]["captions"]=="REVIEW"
    assert report["captions"]["timing_alignment"]=="UNVERIFIED"
    assert report["release_eligible"] is False
