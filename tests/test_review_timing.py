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
