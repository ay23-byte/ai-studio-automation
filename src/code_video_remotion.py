"""Opt-in fixed-template Remotion renderer for validated V3 scenes."""
import json
import os
from pathlib import Path
import shutil
import tempfile

from core.code_video_v3 import validate
from src.code_video_isolation import run_bounded_command

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "motion_graphics"
KINDS = {"text", "bars", "timeline", "diagram"}
FPS = 24

def composition_props(scene, vertical=False):
    validate(scene)
    if scene["kind"] not in KINDS:
        raise ValueError("Unsupported Remotion scene kind")
    return {"scene": scene, "vertical": bool(vertical)}

def render_remotion(scene, output, *, vertical=False):
    props = composition_props(scene, vertical)
    cli = PROJECT / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
    node = shutil.which("node")
    if not node or not cli.is_file():
        raise RuntimeError("Install approved motion_graphics dependencies before rendering")
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "LANG", "TMPDIR", "TEMP", "TMP") if k in os.environ}
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        props_file = Path(directory) / "props.json"
        props_file.write_text(json.dumps(props, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        target = Path(directory) / "render.mp4"
        run_bounded_command([node, str(cli), "render", str(PROJECT / "index.jsx"), "StudioMotion", str(target), "--props=" + str(props_file), "--codec=h264", "--muted", "--concurrency=1"], timeout=min(900, max(120, int(scene["seconds"] * 15))), env=env, cwd=PROJECT)
        if not target.is_file() or target.stat().st_size < 1000:
            raise RuntimeError("Remotion produced no usable output")
        os.replace(target, output)
    return output
