import json
import hashlib
from pathlib import Path

import pytest

from scripts.phase8_cases import news_case
from scripts.prepare_news_short_assets import prepare_candidate_script
from scripts.qa_news_short import _duration_range
from src.final_video_qa import EvidenceWriter, FAIL, PASS, gate_captions, gate_script_quality, thresholds


@pytest.mark.parametrize("target,limits", [(30,(22.5,37.5)),(60,(45,75))])
def test_news_requested_duration(tmp_path, target, limits):
    news_case(target, "hindi", tmp_path)
    draft = json.loads((tmp_path / "shorts_script_draft.json").read_text())
    packet = json.loads((tmp_path / "reviewed_story.json").read_text())
    candidate = prepare_candidate_script(draft, packet, [{} for _ in draft["scenes"]])
    record = dict(status="rendered_for_human_review", video_sha256="abc", publishable=False,
                  upload_performed=False, target_duration_seconds=candidate["target_duration_seconds"])
    p = tmp_path / "manifest.json"
    identity = dict(video_sha256="abc")
    assert _duration_range(p,identity) == (35,58)
    p.write_text(json.dumps(record))
    assert _duration_range(p,identity) == limits
    for bad in (dict(video_sha256="other"),dict(publishable=True),dict(target_duration_seconds=120)):
        p.write_text(json.dumps({**record,**bad}))
        with pytest.raises(ValueError):
            _duration_range(p, identity)
    p.write_text("{}")
    assert _duration_range(p,identity) == (35,58)


@pytest.mark.parametrize("style", ["News","Cap"])
def test_ass_captions_exclude_graphics_and_verify_identity(tmp_path, style):
    p = tmp_path / "captions.ass"
    p.write_text("Dialogue: 0,0:00:00.00,0:00:08.00,Mark,,0,0,0,,Logo\n"
                 f"Dialogue: 0,0:00:00.00,0:00:03.00,{style},,0,0,0,,First, second।")
    claims = {"caption_sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    def check():
        return gate_captions(Path("v.mp4"), {"duration_seconds":3}, p, thresholds(), EvidenceWriter(None), claims)
    assert [r.verdict for r in check()] == [PASS]
    p.write_text(p.read_text().replace("03.00","04.00"))
    assert check()[0].verdict == FAIL
    claims.clear()
    assert check()[0].verdict == FAIL


def test_danda_finishes_a_sentence():
    def unfinished(text):
        rows = gate_script_quality({"scenes":[{"narration":text}]}, thresholds(), EvidenceWriter(None))
        return any("mid-sentence" in row.message for row in rows)
    assert not unfinished("यह एक परीक्षण है।")
    assert unfinished("यह एक परीक्षण")


def test_collect_records_the_bound_mix_instead_of_a_larger_silent_timeline(tmp_path):
    from scripts.production_acceptance import collect_case_evidence
    build = tmp_path / "rendered"
    package = build / "shared_review_package"
    package.mkdir(parents=True)
    (build / "media_visuals.mp4").write_bytes(b"silent" * 100)
    video = package / "video.mp4"
    video.write_bytes(b"delivered")
    (package / "production_manifest.json").write_text(json.dumps({
        "video": {"file":"video.mp4", "sha256":hashlib.sha256(video.read_bytes()).hexdigest()}}))
    def collect():
        return collect_case_evidence("NW-30-HI",tmp_path/"evidence",[build],measured_seconds=28.23,git_sha="a"*40)
    assert collect()["copied"]["rendered_video"] == "video.mp4"
    assert (tmp_path/"evidence/video.mp4").read_bytes() == video.read_bytes()
    video.write_bytes(b"changed")
    with pytest.raises(ValueError,match="differs"):
        collect()


def test_news_camera_move_is_timed_and_alternates():
    from core.news_short_production import _portrait_framing
    assert "sin(" not in _portrait_framing(3, 1)
    assert "t/7.650000000" in _portrait_framing(7.65, 1)
    assert "(-74)" in _portrait_framing(7.65, 2)


def test_lightning_treatment_respects_the_cut(monkeypatch):
    from core.news_short_production import _news_flash_filter
    from src import visual_content_qa
    samples = [20,20,90,90,20,20,95,95,20]
    monkeypatch.setattr(visual_content_qa, "_luma_series", lambda *a, **k: samples)
    effect = _news_flash_filter("v.mp4", [{"start_frame":0,"frame_count":6},
                                         {"start_frame":6,"frame_count":3}])
    assert "between(n,2,3)" in effect
    assert "between(n,6," not in effect
    samples[:] = [20,20,20,95,95,95]
    assert not _news_flash_filter("v.mp4", [{"start_frame":0,"frame_count":6}])


def test_mix_envelope_tracks_actual_scene_times():
    from core.news_short_production import _news_voice_edges
    effect = _news_voice_edges([7.34,7.22,6.02,6.24])
    for edge in (7.34,7.59,14.81,15.06,21.08,21.33,27.57):
        assert f"{edge:.6f}" in effect


def test_news_corrects_one_frame_exposure_dip_only_inside_a_shot(monkeypatch):
    from core.news_short_production import _news_flash_filter
    from src import visual_content_qa
    samples = [40, 25, 37, 25, 40, 32, 24, 20, 20]
    monkeypatch.setattr(visual_content_qa, "_luma_series", lambda *a, **k: samples)
    effect = _news_flash_filter("v.mp4", [{"start_frame": 0, "frame_count": 4},
                                         {"start_frame": 4, "frame_count": 5}])
    assert "eq(n,1)" in effect
    assert "val+12" in effect
    assert effect.count("enable=") == 1


def test_news_does_not_darken_a_bright_scene_to_black(monkeypatch):
    from core.news_short_production import _news_flash_filter
    from src import visual_content_qa
    samples = [120, 160, 120, 20, 55, 20]
    monkeypatch.setattr(visual_content_qa, "_luma_series", lambda *a, **k: samples)
    effect = _news_flash_filter("v.mp4", [{"start_frame": 0, "frame_count": 6}])
    assert "*0.750" in effect
    assert "between(n,4,4)" in effect


def test_reject_frozen_stock_before_review(tmp_path, monkeypatch):
    from scripts.prepare_news_short_assets import _fetch_moving_candidate
    from core import source_sanitizer, news_short_production
    monkeypatch.setattr(source_sanitizer, "sanitize_clip", lambda p, *a, **k: p)
    path = tmp_path / "candidate.mp4"
    sidecar = path.with_suffix(".mp4.source.json")

    def fetch(keywords, target, used, scene_prompt):
        assert not target.exists() and not sidecar.exists()
        clip = "moving" if "still" in used else "still"
        used.add(clip)
        target.write_text(clip)
        sidecar.write_text(clip)
        return True

    def check(candidate, work, index):
        if candidate.read_text() == "still":
            raise RuntimeError("no usable moving window")

    monkeypatch.setattr(news_short_production, "_moving_news_source", check)
    assert _fetch_moving_candidate(fetch, [], path, set(), "storm", 2)
    assert path.read_text() == sidecar.read_text() == "moving"


def test_news_master_keeps_aac_packet_clock_continuous(tmp_path):
    import shutil
    import subprocess
    import pytest
    from core.news_short_production import _news_sample_clock, news_audio_master_filter
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg is required")
    out = tmp_path / "master.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "sine=sample_rate=44100:duration=8.23", "-af",
                    news_audio_master_filter() + "," + _news_sample_clock(8.23),
                    "-c:a", "aac", str(out)], check=True)
    pts = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                   "packet=pts", "-of", "csv=p=0", str(out)], text=True)
    samples = [int(line.split(",")[0]) for line in pts.splitlines() if line.strip()]
    assert len(samples) >= 385
    assert all(b - a == 1024 for a, b in zip(samples, samples[1:]))
