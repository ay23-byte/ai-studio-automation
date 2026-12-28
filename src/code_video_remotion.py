"""Opt-in fixed-template Remotion renderer for validated V3 scenes."""
import json
import math
import os
from pathlib import Path
import shutil
import tempfile

from core.code_video_v3 import validate
from src.code_video_isolation import isolation_timeout, run_bounded_command

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "motion_graphics"
KINDS = {"text", "bars", "timeline", "diagram"}
FPS = 24

def composition_props(scene, vertical=False, *, words=None, style_bible=None, sync_events=None):
    validate(scene)
    if scene["kind"] not in KINDS:
        raise ValueError("Unsupported Remotion scene kind")
    props = {"scene": scene, "vertical": bool(vertical)}
    if style_bible is not None:
        if not isinstance(style_bible, dict):
            raise ValueError("style_bible must be a dict")
        hex_pal = style_bible.get("palette_hex")
        if isinstance(hex_pal, dict):
            props["styleBible"] = {
                "themeId": str(style_bible.get("theme_id") or "default"),
                "headlineFamily": str(style_bible.get("headline_family") or "sans"),
                "palette": {k: str(v) for k, v in hex_pal.items() if isinstance(v, str) and v.startswith("#")},
            }
    if words is not None:
        if not isinstance(words, list) or not 1 <= len(words) <= 600:
            raise ValueError("Expected bounded scene-local word timings")
        previous = 0
        frames = round(scene["seconds"] * FPS)
        timed = []
        for word in words:
            if not isinstance(word, dict) or set(word) != {"start", "end", "text"}:
                raise ValueError("Invalid word timing record")
            start, end, label = word["start"], word["end"], word["text"]
            if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
                raise ValueError("Invalid word timestamp")
            if not previous <= start < end <= scene["seconds"] + 1e-6:
                raise ValueError("Word timing outside scene or overlapping")
            if not isinstance(label, str) or not label.strip() or len(label) > 80:
                raise ValueError("Invalid word label")
            first = min(frames - 1, round(start * FPS))
            last = min(frames, max(first + 1, round(end * FPS)))
            timed.append({"startFrame": first, "endFrame": last, "text": label})
            previous = end
        props["words"] = timed
    if sync_events is not None:
        if "words" not in props:
            raise ValueError("Sync events require scene-local word timings")
        from src.narration_visual_events import validate_events
        # Declarative, bounded narration->element bindings: the renderer
        # reveals each element at the frame its explaining word starts,
        # instead of a fixed decorative stagger.
        props["syncEvents"] = [
            {"label": row["label"], "wordIndex": row["word_index"]}
            for row in validate_events(sync_events)]
    return props

def render_remotion(scene, output, *, vertical=False, words=None, sync_events=None):
    props = composition_props(scene, vertical, words=words, sync_events=sync_events)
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
        run_bounded_command([node, str(cli), "render", str(PROJECT / "index.jsx"), "StudioMotion", str(target), "--props=" + str(props_file), "--codec=h264", "--muted", "--concurrency=1"], timeout=isolation_timeout(min(900, max(120, int(scene["seconds"] * 15)))), env=env, cwd=PROJECT)
        if not target.is_file() or target.stat().st_size < 1000:
            raise RuntimeError("Remotion produced no usable output")
        os.replace(target, output)
    return output
