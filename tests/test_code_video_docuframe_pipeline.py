from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from src import code_video_docuframe_pipeline as p

def test_research_gate(monkeypatch,tmp_path):
    config=Mock()
    monkeypatch.setattr(p,"validate_dossier",lambda *a,**k:SimpleNamespace(accepted=False,issues=["missing sources"]))
    prepare=Mock()
    monkeypatch.setattr(p.adapter,"prepare",prepare)
    with pytest.raises(ValueError,match="Research rejected"):
        p.build_preview(SimpleNamespace(demo_mode=False,content_type="documentary"),tmp_path/"film",config=config)
    prepare.assert_not_called()

def test_preview_order(monkeypatch,tmp_path):
    config=Mock()
    accepted=SimpleNamespace(accepted=True,issues=[])
    monkeypatch.setattr(p,"validate_dossier",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"validate_script",lambda *a,**k:accepted)
    monkeypatch.setattr(p,"build_script",Mock())
    monkeypatch.setattr(p,"convert",lambda *a,**k:{"facts.json":{},"script.json":{},"film.json":{}})
    adapter=Mock()
    adapter.prepare.return_value=tmp_path/"film"
    monkeypatch.setattr(p,"adapter",adapter)
    assert p.build_preview(SimpleNamespace(demo_mode=False,content_type="documentary"),tmp_path/"film",config=config)==tmp_path/"film"
    assert [c[0] for c in adapter.mock_calls]==["prepare","preview"]
