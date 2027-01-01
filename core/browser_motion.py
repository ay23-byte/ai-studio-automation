"""Optional, fixed-template editorial graphics. The caller owns scene duration."""
import hashlib
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin, ffprobe_bin

ROOT = Path(__file__).resolve().parents[1] / "browser_motion"
ENGINES = ("motion-canvas", "hyperframes")


def browser_environment():
    """Use an explicit executable or an already installed HyperFrames shell."""
    env = os.environ.copy()
    if env.get("HYPERFRAMES_BROWSER_PATH"):
        return env
    folder = Path.home() / ".cache" / "hyperframes" / "chrome"
    name = "chrome-headless-shell.exe" if os.name == "nt" else "chrome-headless-shell"
    for path in sorted(folder.glob(f"chrome-headless-shell/*/*/{name}"), reverse=True):
        if path.is_file() and not path.is_symlink() and os.access(path, os.X_OK):
            env["HYPERFRAMES_BROWSER_PATH"] = str(path)
            break
    return env


def template_digest():
    digest = hashlib.sha256()
    binary = browser_environment().get("HYPERFRAMES_BROWSER_PATH", "")
    digest.update(binary.encode("utf8"))
    if binary and Path(binary).is_file():
        stat = Path(binary).stat()
        digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
    for path in (Path(__file__), ROOT / "render.mjs", ROOT / "layout.html", ROOT / "package-lock.json"):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def plan(shot):
    """Only route explicit, complete specs. Never infer numbers from narration."""
    kind = shot.get("visual_type")
    spec = shot.get("comparison_spec") if kind == "comparison" else shot
    if not isinstance(spec, dict):
        return
    title = str(spec.get("title") or "").strip()
    source = str(spec.get("source") or spec.get("citation") or shot.get("source_label") or "")
    if not title or len(title) > 38 or len(source) > 80:
        return
    rows = []
    if kind == "comparison":
        items = [spec.get("left"), spec.get("right")]
        for item in items:
            if not isinstance(item, dict) or item.get("note") or item.get("subtitle"):
                return
            value = item.get("value")
            if type(value) not in (float, int) or not 0 <= value <= 1e12 or not math.isfinite(value):
                return
            label = str(item.get("label") or "")
            text = f"{item.get('prefix') or ''}{value}{item.get('suffix') or ''}"
            if not label or len(label) > 23 or len(text) > 10:
                return
            rows.append(dict(label=label, text=text))
        largest = max(item["value"] for item in items)
        if not largest:
            return
        for row, item in zip(rows, items):
            row["width"] = 100 * item["value"] / largest
        kicker = str(spec.get("kicker") or "COMPARISON")
    elif kind == "timeline":
        events = shot.get("timeline_events")
        if not isinstance(events, list) or not 2 <= len(events) <= 3:
            return
        for event in events:
            if not isinstance(event, dict):
                return
            date = str(event.get("date") or "")
            text = str(event.get("event") or event.get("label") or "")
            if not date or not text or len(date) > 14 or len(text) > 26:
                return
            rows.append(dict(label=date, text=text))
        kicker = "CHRONOLOGY"
    elif kind == "diagram" and shot.get("diagram_type") == "acoustic_echo":
        kind, kicker = "echo", "ACOUSTICS"
    else:
        return
    if len(kicker) <= 40:
        return dict(kind=kind, title=title, rows=rows, source=source, kicker=kicker)


def render(shot, seconds, build_dir, scene_id, vertical):
    driver = os.getenv("STUDIO_MOTION_ENGINE", "native")
    if driver not in (*ENGINES, "auto") or not 0.5 <= seconds <= 30:
        return
    data = plan(shot)
    if not data:
        return
    if driver == "auto":
        driver = "hyperframes" if data["kind"] == "timeline" else "motion-canvas"
    width, height = (1080, 1920) if vertical else (1920, 1080)
    frames = round(seconds * 30)
    data.update(width=width, height=height, frames=frames)
    folder = Path(build_dir).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        project = root / "project"
        project.mkdir()
        (project / "scene.json").write_text(json.dumps(data), encoding="utf8")
        clip = root / "graphic.mp4"
        subprocess.run(["node", str(ROOT / "render.mjs"), str(project), driver, str(clip),
                        ffmpeg_bin()], check=True, timeout=90 + int(seconds * 10),
                       stdout=subprocess.DEVNULL, env=browser_environment())
        result = subprocess.check_output([ffprobe_bin(), "-v", "error", "-show_streams",
                                          "-of", "json", str(clip)], timeout=15)
        stream, = json.loads(result)["streams"]
        if (stream.get("codec_name") != "h264" or stream["width"] != width
                or stream["height"] != height or int(stream["nb_frames"]) != frames
                or stream["avg_frame_rate"] != "30/1"):
            raise ValueError("Motion clip disagrees with the planned geometry or timing")
        target = folder / f"{scene_id}.mp4"
        clip.replace(target)
        return target, driver
