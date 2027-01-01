from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from src import code_video_docuframe_pipeline as p

def test_research_gate(monkeypatch,tmp_path):
    config=Mock(spec_set=p.V2Config)
    monkeypatch.setattr(p,"validate_dossier",lambda *a,**k:SimpleNamespace(accepted=False,issues=["missing sources"]))
    prepare=Mock()
    monkeypatch.setattr(p.adapter,"prepare",prepare)
    with pytest.raises(ValueError,match="Research rejected"):
        p.build_preview(SimpleNamespace(demo_mode=False,content_type="documentary"),tmp_path/"film",config=config)
    config.assert_safe.assert_called_once_with()
    prepare.assert_not_called()

def test_preview_order(monkeypatch,tmp_path):
    config=Mock(spec_set=p.V2Config)
    accepted=SimpleNamespace(accepted=True,issues=[])
    monkeypatch.setattr(p,"validate_dossier",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"validate_script",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"build_script",Mock())
    monkeypatch.setattr(p,"convert",lambda *a,**k:{"facts.json":{},"script.json":{},"film.json":{}})
    adapter=Mock()
    adapter.prepare.return_value=tmp_path/"film"
    monkeypatch.setattr(p,"adapter",adapter)
    assert p.build_preview(SimpleNamespace(demo_mode=False,content_type="documentary"),tmp_path/"film",config=config)==tmp_path/"film"
    config.assert_safe.assert_called_once_with()
    assert [c[0] for c in adapter.mock_calls]==["prepare","preview"]

def test_preview_resumes_only_exact_approved_inputs(monkeypatch,tmp_path):
    import json
    config=Mock(spec_set=p.V2Config)
    accepted=SimpleNamespace(accepted=True,issues=[])
    monkeypatch.setattr(p,"validate_dossier",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"validate_script",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"build_script",Mock())
    expected={"facts.json":{"facts":[1]},"script.json":{"takes":[1]},"film.json":{"beats":[1]}}
    monkeypatch.setattr(p,"convert",lambda *a,**k:expected)
    adapter=Mock()
    monkeypatch.setattr(p,"adapter",adapter)
    project=tmp_path/"film"
    project.mkdir()
    for name,data in expected.items():
        (project/name).write_text(json.dumps(data),encoding="utf-8")
    dossier=SimpleNamespace(demo_mode=False,content_type="documentary")
    assert p.build_preview(dossier,project,config=config)==project
    adapter.prepare.assert_not_called()
    adapter.preview.assert_called_once_with(project)
    (project/"facts.json").write_text('{"facts":[2]}',encoding="utf-8")
    with pytest.raises(ValueError,match="differs from approved"):
        p.build_preview(dossier,project,config=config)
    adapter.prepare.assert_not_called()


def test_preview_rejects_partial_existing_project(monkeypatch,tmp_path):
    config=Mock(spec_set=p.V2Config)
    accepted=SimpleNamespace(accepted=True,issues=[])
    monkeypatch.setattr(p,"validate_dossier",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"validate_script",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"build_script",Mock())
    monkeypatch.setattr(p,"convert",lambda *a,**k:{"facts.json":{},"script.json":{},"film.json":{}})
    project=tmp_path/"film"
    project.mkdir()
    adapter=Mock()
    monkeypatch.setattr(p,"adapter",adapter)
    with pytest.raises(ValueError,match="Incomplete existing"):
        p.build_preview(SimpleNamespace(demo_mode=False,content_type="documentary"),project,config=config)
    adapter.preview.assert_not_called()
