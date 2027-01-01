"""Controller contract, routing, checkpoint and release-boundary regression tests."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from src import studio_controller as studio


def job(mode="code_video", inputs=None, options=None, content_type="physics_short"):
    return {"version": 1, "mode": mode, "content_type": content_type,
            "inputs": inputs if inputs is not None else {"audio": "voice.wav", "scenes": "scenes.json"},
            "options": options if options is not None else {}}


def create(tmp_path, spec):
    (tmp_path / "job.json").write_text(json.dumps(spec), encoding="utf-8")
    return tmp_path / "job.json"


def test_validated_auto_dispatch(tmp_path):
    (tmp_path / "voice.wav").write_bytes(b"test")
    (tmp_path / "scenes.json").write_text("[]", encoding="utf-8")
    root, spec, mode, digest = studio.load_job(create(tmp_path, job(mode="auto")))
    assert root == tmp_path
    assert mode == "code_video"
    assert len(digest) == 64


def test_reject_external_input_symlink(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside.txt")
    outside.write_text("external", encoding="utf-8")
    (tmp_path / "voice.wav").symlink_to(outside)
    (tmp_path / "scenes.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes workspace"):
        studio.load_job(create(tmp_path, job()))


def test_reject_ambiguous_modes(tmp_path):
    create(tmp_path, job(mode="auto", inputs={"audio":"voice.wav","dossier":"dossier.json"}))
    with pytest.raises(ValueError, match="Ambiguous"):
        studio.load_job(tmp_path / "job.json")


def test_reject_extra_options(tmp_path):
    (tmp_path / "voice.wav").write_bytes(b"test")
    (tmp_path / "scenes.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="renderer flags"):
        studio.load_job(create(tmp_path, job(options={"upload":True})))


def test_checkpoints_and_resume(tmp_path):
    (tmp_path / "voice.wav").write_bytes(b"test")
    (tmp_path / "scenes.json").write_text("[]", encoding="utf-8")
    spec_path = create(tmp_path, job())
    output = {"path":str(tmp_path/"final.mp4"),"editorial":"REVIEW_REQUIRED"}
    with patch.object(studio, "_dispatch", return_value=output) as dispatched:
        assert studio.run(spec_path) == output
        dispatched.assert_called_once()
    saved = json.loads((tmp_path/"studio_state.json").read_text(encoding="utf-8"))
    assert saved["status"] == "REVIEW_REQUIRED"
    from filelock import FileLock
    # An unlocked marker can remain after a clean or crashed process. It
    # must not act like a permanent exclusive flag.
    with FileLock(str(tmp_path/".studio-run.lock"), timeout=0):
        pass
    (tmp_path/"final.mp4").write_bytes(b"media")
    with patch.object(studio,"_media_gate",return_value={"editorial":"REVIEW_REQUIRED"}) as gate, \
         patch.object(studio,"_dispatch") as dispatched:
        assert studio.run(spec_path)["editorial"]=="REVIEW_REQUIRED"
        gate.assert_called_once()
        dispatched.assert_not_called()


def test_failed_checkpoint_and_cleanup(tmp_path):
    (tmp_path / "voice.wav").write_bytes(b"test")
    (tmp_path / "scenes.json").write_text("[]", encoding="utf-8")
    spec_path=create(tmp_path,job())
    with patch.object(studio,"_dispatch",side_effect=RuntimeError("secret content")):
        with pytest.raises(RuntimeError):
            studio.run(spec_path)
    state=json.loads((tmp_path/"studio_state.json").read_text(encoding="utf-8"))
    assert state["status"]=="FAILED" and state["error_type"]=="RuntimeError"
    assert "secret" not in str(state)
    from filelock import FileLock
    # An unlocked marker can remain after a clean or crashed process. It
    # must not act like a permanent exclusive flag.
    with FileLock(str(tmp_path/".studio-run.lock"), timeout=0):
        pass


def test_docuframe_requires_explicit_approval(tmp_path):
    spec_path=create(tmp_path,job(mode="docuframe",content_type="documentary",
                                  inputs={"stage":"finish"}))
    with pytest.raises(ValueError,match="approve-stills"):
        studio.run(spec_path)
    state=json.loads((tmp_path/"studio_state.finish.json").read_text(encoding="utf-8"))
    assert state["status"]=="FAILED"


def test_v2_refuses_upload_enabled(tmp_path):
    (tmp_path/"dossier.json").write_text('{"content_type":"documentary"}',encoding="utf-8")
    create(tmp_path,job(mode="production_v2",content_type="documentary",
                        inputs={"dossier":"dossier.json"}))
    from src.production_v2.config import V2Config
    with patch.object(V2Config, "from_env", return_value=V2Config(upload_enabled=True)):
        with pytest.raises(ValueError,match="PV2_UPLOAD"):
            studio._dispatch(tmp_path,job(mode="production_v2",content_type="documentary",
                             inputs={"dossier":"dossier.json"}),"production_v2")


def test_media_gate_rejects_missing_audio(tmp_path):
    info={"has_video":True,"has_audio":False,"video_codec":"h264",
          "width":1080,"height":1920,"duration_seconds":30,"size_bytes":500000}
    with patch.object(studio,"probe_streams",return_value=info):
        with pytest.raises(RuntimeError,match="technical review"):
            studio._media_gate(tmp_path/"bad.mp4","physics_short")

def test_changed_audio_invalidates_checkpoint(tmp_path):
    (tmp_path / "voice.wav").write_bytes(b"first")
    (tmp_path / "scenes.json").write_text("[]",encoding="utf-8")
    path=create(tmp_path,job())
    with patch.object(studio,"_dispatch",return_value={"editorial":"REVIEW_REQUIRED"}):
        studio.run(path)
    (tmp_path / "voice.wav").write_bytes(b"changed")
    with pytest.raises(ValueError,match="different job specification"):
        studio.run(path)


def test_docuframe_stages_use_independent_checkpoints(tmp_path):
    research=create(tmp_path,job(mode="docuframe",content_type="documentary",
                                 inputs={"stage":"research","topic":"Historical review"}))
    with patch.object(studio,"_dispatch",return_value={"editorial":"REVIEW_REQUIRED","research_packet":"packet.json"}):
        studio.run(research)
    (tmp_path/"review.json").write_text("{}",encoding="utf-8")
    preview=create(tmp_path,job(mode="docuframe",content_type="documentary",
                                inputs={"stage":"preview","review":"review.json"}))
    with patch.object(studio,"_dispatch",return_value={"editorial":"STILLS_REVIEW_REQUIRED","preview_project":"film"}):
        studio.run(preview)
    assert (tmp_path/"studio_state.research.json").is_file()
    assert (tmp_path/"studio_state.preview.json").is_file()

def test_v2_quality_fail_blocks_controller(tmp_path):
    (tmp_path/"dossier.json").write_text('{"content_type":"documentary"}',encoding="utf-8")
    spec=job(mode="production_v2",content_type="documentary",
             inputs={"dossier":"dossier.json"})
    from src.production_v2.config import V2Config
    with patch.object(V2Config,"from_env",return_value=V2Config()), \
         patch("src.production_v2.pipeline.run_pipeline",return_value={
             "video_ready":True,"quality":{"upload_eligibility":"FAIL"}}):
        with pytest.raises(RuntimeError,match="quality gates"):
            studio._dispatch(tmp_path,spec,"production_v2")


def test_input_modified_during_render_fails_closed(tmp_path):
    (tmp_path/"voice.wav").write_bytes(b"first")
    (tmp_path/"scenes.json").write_text("[]",encoding="utf-8")
    path=create(tmp_path,job())
    def modify(*args, **kwargs):
        (tmp_path/"voice.wav").write_bytes(b"second")
        return {"editorial":"REVIEW_REQUIRED"}
    with patch.object(studio,"_dispatch",side_effect=modify):
        with pytest.raises(RuntimeError,match="changed during rendering"):
            studio.run(path)
    state=json.loads((tmp_path/"studio_state.json").read_text(encoding="utf-8"))
    assert state["status"]=="FAILED"

def test_localized_docuframe_preview_requires_bound_review(tmp_path):
    (tmp_path/"review.json").write_text("{}",encoding="utf-8")
    (tmp_path/"translation.json").write_text('{"approved":true}',encoding="utf-8")
    requested=job(mode="docuframe",content_type="documentary",
                  inputs={"stage":"preview","review":"review.json",
                          "language":"hi","localization":"translation.json"})
    spec_path=create(tmp_path,requested)
    assert studio.load_job(spec_path)[2]=="docuframe"
    with patch("src.code_video_docuframe_run.preview",return_value=tmp_path/"film") as engine:
        result=studio.run(spec_path)
    assert result["editorial"]=="STILLS_REVIEW_REQUIRED"
    assert engine.call_args.kwargs["language"]=="hi"
    assert engine.call_args.kwargs["localization"]=={"approved":True}
    (tmp_path/"translation.json").write_text('{"approved":false}',encoding="utf-8")
    with pytest.raises(ValueError,match="different job"):
        studio.run(spec_path)


def test_missing_docuframe_translation_is_rejected(tmp_path):
    (tmp_path/"review.json").write_text("{}",encoding="utf-8")
    spec=job(mode="docuframe",content_type="documentary",
             inputs={"stage":"preview","review":"review.json",
                     "language":"hinglish","localization":"missing.json"})
    with pytest.raises(ValueError,match="Localization review missing"):
        studio.load_job(create(tmp_path,spec))

def test_controller_routes_manual_documentary_leads(tmp_path):
    leads=[{"publisher":f"P{i}","title":"Wave physics",
            "url":f"https://example.org/{i}"} for i in range(3)]
    (tmp_path/"leads.json").write_text(json.dumps(leads),encoding="utf-8")
    request=job(mode="docuframe",content_type="documentary",
                inputs={"stage":"research","topic":"Wave physics","leads":"leads.json"})
    path=create(tmp_path,request)
    with patch("src.code_video_docuframe_run.start",return_value=tmp_path/"docuframe_job"/"research_packet.json") as start:
        result=studio.run(path)
    assert result["editorial"]=="REVIEW_REQUIRED"
    assert start.call_args.kwargs["leads"]==leads


def test_controller_routes_opt_in_research_discovery(tmp_path):
    spec=job(mode="docuframe",content_type="documentary",
             inputs={"stage":"research","topic":"Wave propagation",
                     "discover":True})
    path=create(tmp_path,spec)
    assert studio.load_job(path)[2]=="docuframe"
    with patch("src.code_video_docuframe_run.start",
               return_value=tmp_path/"docuframe_job"/"research_packet.json") as engine:
        result=studio.run(path)
    assert result["editorial"]=="REVIEW_REQUIRED"
    assert engine.call_args.kwargs=={"discover":True}


@pytest.mark.parametrize("invalid",[
    {"stage":"research","topic":"Waves","discover":False},
    {"stage":"research","topic":"Waves","discover":"yes"},
    {"stage":"research","topic":"Waves","discover":True,"leads":"leads.json"}
])
def test_controller_rejects_unsafe_discovery_modes(tmp_path,invalid):
    if "leads" in invalid:
        (tmp_path/"leads.json").write_text("[]",encoding="utf-8")
    with pytest.raises(ValueError):
        studio.load_job(create(tmp_path,job(mode="docuframe",
                   content_type="documentary",inputs=invalid)))


def test_stale_lock_marker_recovers_without_bypassing_digest(tmp_path):
    from filelock import FileLock
    (tmp_path/"voice.wav").write_bytes(b"first")
    (tmp_path/"scenes.json").write_text("[]", encoding="utf-8")
    path=create(tmp_path,job())
    (tmp_path/".studio-run.lock").write_text("previous process exited",encoding="utf-8")
    with patch.object(studio,"_dispatch",
                      return_value={"editorial":"REVIEW_REQUIRED","release_eligible":False}):
        result=studio.run(path)
    assert result["editorial"]=="REVIEW_REQUIRED"
    with FileLock(str(tmp_path/".studio-run.lock"),timeout=0):
        pass


def test_concurrent_project_lock_remains_exclusive(tmp_path):
    from filelock import FileLock
    (tmp_path/"voice.wav").write_bytes(b"first")
    (tmp_path/"scenes.json").write_text("[]", encoding="utf-8")
    path=create(tmp_path,job())
    with FileLock(str(tmp_path/".studio-run.lock"),timeout=0):
        with patch.object(studio,"_dispatch") as render:
            with pytest.raises(RuntimeError,match="another running build"):
                studio.run(path)
            render.assert_not_called()
    with patch.object(studio,"_dispatch",
                      return_value={"editorial":"REVIEW_REQUIRED","release_eligible":False}):
        assert studio.run(path)["editorial"]=="REVIEW_REQUIRED"


def test_killed_lock_owner_allows_real_process_recovery(tmp_path):
    """Real child holds OS lock, gets killed, then a new controller run succeeds."""
    import subprocess
    import sys
    import time
    (tmp_path/"voice.wav").write_bytes(b"first")
    (tmp_path/"scenes.json").write_text("[]",encoding="utf-8")
    path=create(tmp_path,job())
    ready=tmp_path/"ready.flag"
    marker=tmp_path/".studio-run.lock"
    code=(
        "import pathlib,sys,time; "
        "from filelock import FileLock; "
        "lock=FileLock(sys.argv[1],timeout=0); "
        "lock.acquire(); pathlib.Path(sys.argv[2]).write_text('locked'); "
        "time.sleep(30)"
    )
    process=subprocess.Popen([sys.executable,"-c",code,str(marker),str(ready)],
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+5
        while not ready.exists() and process.poll() is None and time.monotonic()<deadline:
            time.sleep(0.05)
        assert ready.exists(), "Real child never acquired the OS-backed lock"
        with patch.object(studio,"_dispatch") as renderer:
            with pytest.raises(RuntimeError,match="another running build"):
                studio.run(path)
            renderer.assert_not_called()
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
    assert marker.exists()
    with patch.object(studio,"_dispatch",return_value={
        "editorial":"REVIEW_REQUIRED","release_eligible":False
    }):
        assert studio.run(path)["editorial"]=="REVIEW_REQUIRED"

def test_failed_run_records_structured_failure_diagnostics(tmp_path):
    (tmp_path/"voice.wav").write_bytes(b"first")
    (tmp_path/"scenes.json").write_text("[]", encoding="utf-8")
    path=create(tmp_path,job())
    with patch.object(studio,"_dispatch", side_effect=RuntimeError("render exploded")):
        with pytest.raises(RuntimeError, match="render exploded"):
            studio.run(path)
    state=json.loads((tmp_path/"studio_state.json").read_text(encoding="utf-8"))
    assert state["status"] == "FAILED"
    assert state["error_type"] == "RuntimeError"
    failure = state["failure"]
    # Mission §4.6 required fields
    assert failure["stage"] == "code_video"
    assert failure["component"] == "code_video"
    assert failure["error_category"] == "runtime"
    assert failure["retry_count"] == 0
    assert failure["recoverable"] is True
    assert "last_checkpoint_state" in failure
    assert isinstance(failure["suggested_action"], str) and failure["suggested_action"]
    assert failure["message"] == "RuntimeError"  # raw text redacted (may contain secrets)
