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
        def wait(self,timeout=None):
            Path(self.args[4]).write_bytes(b"X"*1500)
            return 0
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
        def wait(self,timeout=None): return 8
    with patch.object(isolated.subprocess,"Popen",FakePopen):
        with pytest.raises(RuntimeError,match="code 8") as caught:
            isolated.run_native(scene(),tmp_path/"clip.mp4")
    assert "secret/provider-token" not in str(caught.value)
    assert not (tmp_path/"clip.scene.json").exists()

def test_timeout_kills_process_tree(tmp_path):
    class FakePopen:
        pid=999999
        returncode=None
        def __init__(self,*args,**kwargs): self.calls=0
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def wait(self,timeout=None):
            self.calls+=1
            if self.calls==1:
                raise subprocess.TimeoutExpired("renderer",timeout)
            return -9
        def poll(self): return None
        def kill(self): self.returncode=-9
    with patch.object(isolated.subprocess,"Popen",FakePopen), \
         patch.object(isolated.os,"killpg") as group:
        with pytest.raises(RuntimeError,match="time budget"):
            isolated.run_native(scene(),tmp_path/"clip.mp4",timeout=1)
    if isolated.os.name=="posix":
        group.assert_called_once()
    assert not (tmp_path/"clip.scene.json").exists()


def test_dangling_scene_symlink_cannot_create_external_input(tmp_path):
    target=tmp_path/"missing-target.json"
    link=tmp_path/"clip.scene.json"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks unavailable")
    with patch.object(isolated.subprocess,"Popen") as process:
        with pytest.raises(FileExistsError):
            isolated.run_native(scene(),tmp_path/"clip.mp4")
        process.assert_not_called()
    assert link.is_symlink()
    assert not target.exists()


@pytest.mark.skipif(isolated.os.name != "posix", reason="POSIX process group regression")
def test_real_renderer_timeout_stops_descendant(tmp_path):
    import sys
    import time
    marker = tmp_path / "descendant-survived"
    ready = tmp_path / "descendant-started"
    child = (
        "import pathlib,sys,time; "
        "pathlib.Path(sys.argv[1]).touch(); time.sleep(4); "
        "pathlib.Path(sys.argv[2]).touch()"
    )
    parent = (
        "import subprocess,sys,time; "
        "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2],sys.argv[3]]); "
        "time.sleep(30)"
    )
    start = time.monotonic()
    with pytest.raises(RuntimeError, match="time budget"):
        isolated.run_bounded_command(
            [sys.executable, "-c", parent, child, str(ready), str(marker)],
            timeout=2, env={}, cwd=tmp_path)
    assert time.monotonic() - start < 10
    assert ready.exists(), "Descendant must actually have started"
    time.sleep(4)
    assert not marker.exists(), "Timed-out renderer left a running descendant"


@pytest.mark.skipif(isolated.os.name != "posix", reason="POSIX rlimit regression")
def test_file_size_limit_stops_unbounded_write(tmp_path):
    """Adversarial (P5): a runaway child cannot fill the disk."""
    import sys
    target = tmp_path / "blob.bin"
    child = (
        "import sys; data=b'x'*65536; f=open(sys.argv[1],'wb'); "
        "[(f.write(data), f.flush()) for _ in range(256)]"
    )
    with pytest.raises(RuntimeError):
        isolated.run_bounded_command(
            [sys.executable, "-c", child, str(target)],
            timeout=30, env={}, cwd=tmp_path, max_file_bytes=1 << 20)
    assert target.stat().st_size <= (1 << 20) + 65536


@pytest.mark.skipif(isolated.os.name != "posix", reason="POSIX rlimit regression")
def test_memory_limit_stops_allocation_bomb(tmp_path):
    """Adversarial (P5): a runaway allocation is capped, not host-OOM."""
    import sys
    child = (
        "b=bytearray(); "
        "exec(\"while len(b) < (1<<30):\\n    b.extend(b'x'*65536)\")"
    )
    with pytest.raises(RuntimeError):
        isolated.run_bounded_command(
            [sys.executable, "-c", child],
            timeout=30, env={}, cwd=tmp_path, memory_bytes=256 << 20)


def test_router_manim_env_stripped_and_fixed_entry(tmp_path, monkeypatch):
    """Adversarial (P5): orchestrator Manim path forwards no secrets and
    invokes only the fixed router module with a validated numeric spec."""
    import json as json_module
    monkeypatch.setenv("GITHUB_TOKEN", "secret-do-not-forward")
    monkeypatch.delenv("STUDIO_MOTION_BACKEND", raising=False)
    captured = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)

    from src.code_video_router import render_routed
    scene = {"kind": "wave", "title": "Wave",
             "labels": ["amplitude", "frequency", "phase"],
             "values": [1.0, 1.0, 0.0], "seconds": 4}
    with patch.object(isolated, "run_bounded_command", fake_run):
        render_routed(scene, tmp_path / "clip.mp4")
    assert "GITHUB_TOKEN" not in captured["env"]
    assert captured["args"][1:4] == ["-m", "src.code_video_router", "manim"]
    spec = json_module.loads(captured["args"][4])
    assert set(spec) == {"function", "amplitude", "frequency", "phase", "seconds"}
    assert "code" not in spec


def test_blender_spec_rejects_code_injection():
    from src.code_video_blender import validate_parameters
    good = {"radius": 3, "cycles": 1, "inclination": 10, "seconds": 4}
    assert validate_parameters(good) == good
    with pytest.raises(ValueError):
        validate_parameters(dict(good, code="import os; os.system('x')"))
