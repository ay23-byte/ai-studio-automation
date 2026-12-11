import json
from unittest.mock import Mock
import pytest
from src import code_video_docuframe_run as run

def test_start(tmp_path,monkeypatch):
    packet={"topic":"Waves","status":"REVIEW_REQUIRED","sources":[{"passages":["Evidence"]}]}
    monkeypatch.setattr(run.research,"collect",lambda topic:packet)
    root=tmp_path/"job"
    assert run.read(run.start(root,"Waves"))==packet
    template=run.read(root/"editorial_review.template.json")
    assert template["approved"] is False
    assert template["packet_sha256"]==run.dossier.digest(packet)
    with pytest.raises(FileExistsError):
        run.start(root,"Waves")

def test_preview_rejected_before_render(tmp_path,monkeypatch):
    run.save(tmp_path/"research_packet.json",{})
    review=tmp_path/"review.json"
    run.save(review,{})
    render=Mock()
    monkeypatch.setattr(run.pipeline,"build_preview",render)
    with pytest.raises(ValueError):
        run.preview(tmp_path,review)
    render.assert_not_called()

def test_finish_requires_checkpoint(tmp_path):
    with pytest.raises(ValueError,match="checkpoint"):
        run.finish(tmp_path,approved=True)

def test_finish_preserves_approval(tmp_path,monkeypatch):
    run.save(tmp_path/"research_dossier.json",{})
    finish=Mock(return_value=[])
    monkeypatch.setattr(run.adapter,"finish",finish)
    run.finish(tmp_path)
    finish.assert_called_once_with(tmp_path/"film",approved=False)

def test_failed_research_does_not_reserve_workspace(tmp_path,monkeypatch):
    def refused(topic):
        raise ValueError("No source evidence")
    monkeypatch.setattr(run.research,"collect",refused)
    workspace=tmp_path/"later-retry"
    with pytest.raises(ValueError,match="No source evidence"):
        run.start(workspace,"Unknown history topic")
    assert not workspace.exists()


def test_discovery_runs_before_reserving_workspace(tmp_path,monkeypatch):
    workspace=tmp_path/"discoverable"
    def reject(topic,**kwargs):
        assert kwargs=={"discover":True}
        raise ValueError("Not enough source evidence")
    monkeypatch.setattr(run.research,"collect",reject)
    with pytest.raises(ValueError,match="Not enough"):
        run.start(workspace,"Wave propagation",discover=True)
    assert not workspace.exists()


def test_manual_leads_and_discovery_cannot_be_combined(tmp_path):
    with pytest.raises(ValueError,match="cannot be combined"):
        run.start(tmp_path/"blocked","Topic",leads=[],discover=True)
    assert not (tmp_path/"blocked").exists()
