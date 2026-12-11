"""Isolated native render invocation and failure handling."""
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from src import code_video_isolation as isolated


def scene():
    return {"kind":"wave","title":"Wave","labels":["A"],"values":[2],"seconds":1}


def test_isolation_strips_secrets_and_cleans_scene(tmp_path,monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN","secret-do-not-forward")
    calls=[]
    class FakePopen:
        returncode=0
        def __init__(self,args,**kwargs):
            self.args=args
            calls.append((args,kwargs))
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def communicate(self,timeout=None):
            Path(self.args[4]).write_bytes(b"X"*1500)
            return b"",b""
    with patch.object(isolated.subprocess,"Popen",FakePopen):
        result=isolated.run_native(scene(),tmp_path/"clip.mp4",vertical=True)
    assert result.is_file()
    assert "--vertical" in calls[0][0]
    assert "GITHUB_TOKEN" not in calls[0][1]["env"]
    assert not (tmp_path/"clip.scene.json").exists()


def test_invalid_scene_refused_without_execution(tmp_path):
    bad=scene()
    bad["seconds"]=float("inf")
    with patch.object(isolated.subprocess,"Popen") as process:
        with pytest.raises(ValueError):
            isolated.run_native(bad,tmp_path/"clip.mp4")
        process.assert_not_called()


def test_existing_scene_spec_not_overwritten(tmp_path):
    existing=tmp_path/"clip.scene.json"
    existing.write_text("do not overwrite",encoding="utf-8")
    with pytest.raises(FileExistsError):
        isolated.run_native(scene(),tmp_path/"clip.mp4")
    assert existing.read_text(encoding="utf-8")=="do not overwrite"


def test_child_failure_is_reported_without_secret_stderr(tmp_path):
    class FakePopen:
        returncode=8
        def __init__(self,*args,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def communicate(self,timeout=None): return b"",b"secret/provider-token"
    with patch.object(isolated.subprocess,"Popen",FakePopen):
        with pytest.raises(RuntimeError,match="code 8") as caught:
            isolated.run_native(scene(),tmp_path/"clip.mp4")
    assert "secret/provider-token" not in str(caught.value)
    assert not (tmp_path/"clip.scene.json").exists()
