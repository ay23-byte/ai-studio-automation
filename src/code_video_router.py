"""Route supported scene kinds to fixed, parameterized renderers."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
from core.code_video_v3 import validate

def select(scene):
    validate(scene)
    seconds=scene["seconds"]
    # Only explicit semantic labels may become physical parameters.
    # Generic titles/values must not silently become an invented orbit or wave.
    if scene["kind"]=="wave" and scene["labels"]==["amplitude","frequency","phase"]:
        from src.code_video_manim import validate_parameters
        a,f,p=scene["values"]
        spec={"function":"sine","amplitude":a,"frequency":f,"phase":p,"seconds":seconds}
        return "manim",validate_parameters(spec)
    if scene["kind"]=="orbit" and scene["labels"]==["radius","cycles","inclination"]:
        from src.code_video_blender import validate_parameters
        radius,cycles,tilt=scene["values"]
        spec={"radius":radius,"cycles":cycles,"inclination":tilt,"seconds":seconds}
        return "blender",validate_parameters(spec)
    if scene["kind"] in ("bars","timeline","line","chart","diagram","text"):
        return "svg",scene
    return "native",scene

def remotion_available():
    """Check local prerequisites without downloading anything."""
    from src.code_video_remotion import PROJECT
    return bool(shutil.which("node") and
                (PROJECT / "node_modules" / "@remotion" / "cli" / "remotion-cli.js").is_file())

def motion_policy():
    """Resolve one stable policy for routing and cache identity."""
    mode = os.environ.get("STUDIO_MOTION_BACKEND", "svg")
    if mode == "auto":
        return ("auto", remotion_available())
    if mode == "remotion":
        return ("remotion", True)
    return ("svg", False)

def select_motion(scene, *, policy=None):
    """Select by validated scene semantics, not guessed physical parameters."""
    backend, spec = select(scene)
    mode, available = motion_policy() if policy is None else policy
    if (backend == "svg" and available and mode in ("auto", "remotion")
            and scene["kind"] in ("text", "bars", "timeline", "diagram")):
        return "remotion", scene
    return backend, spec

def render_routed(scene,output,*,vertical=False,policy=None):
    backend,spec=select_motion(scene,policy=policy)
    if backend=="native":
        from src.code_video_isolation import run_native
        return run_native(scene,output,vertical=vertical)
    if backend=="remotion":
        from src.code_video_remotion import render_remotion
        return render_remotion(scene,output,vertical=vertical)
    if backend=="svg":
        from src.code_video_svg_render import render_svg
        return render_svg(spec,output,vertical=vertical)
    # Blender factory reset and Manim global config must not affect the caller.
    env={k:os.environ[k] for k in ("PATH","HOME","USERPROFILE","SYSTEMROOT","WINDIR","LANG","TMPDIR","TEMP","FFMPEG_BINARY","FFPROBE_BINARY") if k in os.environ}
    args=[sys.executable,"-m","src.code_video_router",backend,json.dumps(spec),str(Path(output).resolve())]
    if vertical:
        args.append("--vertical")
    from src.code_video_isolation import run_bounded_command
    scene_seconds = spec.get("seconds", scene.get("seconds", 60)) if isinstance(spec, dict) else scene.get("seconds", 60)
    timeout = min(900, max(120, int(scene_seconds * 15)))
    run_bounded_command(args,timeout=timeout,env=env,cwd=Path(__file__).resolve().parents[1])
    return Path(output)

def validate_declarative_spec(spec):
    """Validate a §12/§13 declarative animation spec against the 36-capability registry."""
    from core.animation_registry import validate_animation_spec
    return validate_animation_spec(spec)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("backend",choices=["manim","blender"])
    p.add_argument("spec")
    p.add_argument("output",type=Path)
    p.add_argument("--vertical",action="store_true")
    a=p.parse_args()
    if a.backend=="manim":
        from src.code_video_manim import render_parameters
    else:
        from src.code_video_blender import render_parameters
    render_parameters(json.loads(a.spec),a.output,vertical=a.vertical)

if __name__=="__main__":
    main()
