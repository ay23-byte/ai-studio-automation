"""Original Shorts bridge stays review-only and rejects altered packages."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src import studio_controller as controller
from src import studio_original_shorts as original


def request():
    return {"version":1,"mode":"auto","content_type":"general_short",
            "inputs":{"reviewed_script":"reviewed.json"},
            "options":{"language":"english","voice_gender":"female"}}


def set_up(tmp_path):
    (tmp_path/"reviewed.json").write_text(json.dumps({"title":"Study Short",
        "scenes":[{"say":"An introductory original physics demonstration.",
                   "image":"illustrative wave concept"}]}),encoding="utf-8")
    (tmp_path/"job.json").write_text(json.dumps(request()),encoding="utf-8")
    return tmp_path/"job.json"


def test_unified_controller_selects_original_short(tmp_path):
    path=set_up(tmp_path)
    assert controller.load_job(path)[2]=="original_shorts"
    with patch.object(original,"build_review",
                      return_value={"editorial":"REVIEW_REQUIRED","release_eligible":False}) as built:
        result=controller.run(path)
    assert result["editorial"]=="REVIEW_REQUIRED"
    assert built.call_args.kwargs["content_type"]=="general_short"
    assert built.call_args.kwargs["language"]=="english"


def test_original_short_cannot_claim_news_or_science_review(tmp_path):
    path=set_up(tmp_path)
    for kind in ("news_short","physics_short","documentary"):
        payload=request()
        payload["content_type"]=kind
        path.write_text(json.dumps(payload),encoding="utf-8")
        with pytest.raises(ValueError,match="general_short"):
            controller.load_job(path)


def test_missing_reviewed_script_or_unsupported_voice_fails(tmp_path):
    path=set_up(tmp_path)
    # Unsupported voice gender is refused at the controller gate.
    payload=request()
    payload["options"]["voice_gender"]="unknown"
    path.write_text(json.dumps(payload),encoding="utf-8")
    with pytest.raises(ValueError,match="voice"):
        controller.load_job(path)
    payload["options"]["voice_gender"]="male"
    path.write_text(json.dumps(payload),encoding="utf-8")
    (tmp_path/"reviewed.json").unlink()
    with pytest.raises(ValueError,match="Missing or oversized"):
        controller.load_job(path)


def test_hinglish_is_a_supported_original_shorts_voice(tmp_path):
    # Phase 8 extended the original Shorts voice contract: the voice layer
    # already delivers Hinglish (fixed Indic edge voice), so the controller,
    # the mode registry and build_review must accept it end to end.
    from src.studio_modes import PRODUCTION_MODES
    assert "hinglish" in PRODUCTION_MODES["general_educational_short"].languages
    path=set_up(tmp_path)
    payload=request()
    payload["options"]["language"]="hinglish"
    path.write_text(json.dumps(payload),encoding="utf-8")
    loaded=controller.load_job(path)  # must not raise
    assert loaded[2]=="original_shorts"
    with pytest.raises(ValueError,match="voice"):
        original.build_review(tmp_path/"reviewed.json",tmp_path,
                              content_type="general_short",language="hinglish",
                              voice_gender="unknown")
    # And a well-formed Hinglish request passes the gate into the renderer,
    # which receives --language hinglish with no upload command anywhere.
    mp4=tmp_path/"original_shorts_review"/"shorts_9"/"video.mp4"
    def simulated(args,**kwargs):
        assert "--language" in args and args[args.index("--language")+1]=="hinglish"
        assert "--upload" not in args
        mp4.parent.mkdir(parents=True,exist_ok=True)
        mp4.write_bytes(b"video-bytes")
    with patch("src.code_video_isolation.run_bounded_command",side_effect=simulated), \
         patch.object(original,"_report",return_value={
             "editorial":"REVIEW_REQUIRED","release_eligible":False}):
        result=original.build_review(tmp_path/"reviewed.json",tmp_path,
                                     content_type="general_short",language="hinglish",
                                     voice_gender="female")
    assert result["release_eligible"] is False


def test_no_upload_command_and_one_review_bundle(tmp_path):
    path=set_up(tmp_path)
    mp4=tmp_path/"original_shorts_review"/"shorts_9"/"video.mp4"
    shared=mp4.parent/"shared_review_package"
    def simulated(args,**kwargs):
        assert args[:3]==[original.sys.executable,"-m","scripts.render_standard_short_review"]
        assert "--upload" not in args
        assert kwargs["timeout"]<=900
        assert "YOUTUBE_CLIENT_SECRET" not in kwargs["env"]
        mp4.parent.mkdir(parents=True,exist_ok=True)
        mp4.write_bytes(b"video-bytes")
    with patch("src.code_video_isolation.run_bounded_command",side_effect=simulated), \
         patch.object(original,"_report",return_value={
             "editorial":"REVIEW_REQUIRED","release_eligible":False
         }) as report:
        result=original.build_review(tmp_path/"reviewed.json",tmp_path,
                       content_type="general_short",language="english",voice_gender="male")
    assert result["release_eligible"] is False
    report.assert_called_once_with(tmp_path,"general_short",mp4,shared)


def test_modified_render_or_failed_package_blocks_resume(tmp_path):
    set_up(tmp_path)
    mp4=tmp_path/"original_shorts_review"/"shorts_9"/"video.mp4"
    package=mp4.parent/"shared_review_package"
    package.mkdir(parents=True)
    mp4.write_bytes(b"original")
    for name in ("production_manifest.json","review_decisions_template.json"):
        (package/name).write_text("{}",encoding="utf-8")
    (package/"package_summary.json").write_text(
        '{"status":"FAIL"}',encoding="utf-8")
    record={"path":str(mp4),"video_sha256":original._hash(mp4),
            "shared_package":str(package),"release_eligible":False}
    with pytest.raises(RuntimeError,match="failed"):
        original.verify_review(tmp_path,"general_short",record)
    (package/"package_summary.json").write_text(
        '{"status":"REVIEW_REQUIRED"}',encoding="utf-8")
    mp4.write_bytes(b"modified")
    with pytest.raises(RuntimeError,match="changed"):
        original.verify_review(tmp_path,"general_short",record)


def test_rejects_path_escape(tmp_path):
    set_up(tmp_path)
    external=tmp_path.parent/(tmp_path.name+"-external.mp4")
    external.write_bytes(b"external")
    with pytest.raises(ValueError,match="escapes"):
        original._rooted(tmp_path,external)
