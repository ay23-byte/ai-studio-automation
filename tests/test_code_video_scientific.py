from unittest.mock import patch
import pytest
from src import code_video_scientific as adapter

def test_unsupported_does_not_render(tmp_path):
    with patch.object(adapter,"render_animation") as render:
        assert adapter.render_scientific("A city street",tmp_path/"out.mp4",seconds=4) is None
        render.assert_not_called()

def test_disabled_fails_closed(tmp_path,monkeypatch):
    monkeypatch.setenv("PV2_ANIMATION_MODE","off")
    with pytest.raises(RuntimeError,match="auto_strict"):
        adapter.render_scientific("A sine wave",tmp_path/"out.mp4",seconds=4)

def test_retry_budget(tmp_path,monkeypatch):
    monkeypatch.setenv("PV2_ANIMATION_MODE","auto_strict")
    with patch.object(adapter,"render_animation",side_effect=RuntimeError("failure")) as render:
        with pytest.raises(RuntimeError,match="retry budget"):
            adapter.render_scientific("A sine wave",tmp_path/"out.mp4",seconds=4)
        assert render.call_count==2
        assert not (tmp_path/"out.mp4").exists()
