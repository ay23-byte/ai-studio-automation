"""Route supported scene kinds to fixed, parameterized renderers."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from core.code_video_v3 import validate

def select(scene):
    validate(scene)
    seconds=scene["seconds"]
    if scene["kind"]=="wave" and 2<=seconds<=30:
        return "manim",{"function":"sine","amplitude":1,"frequency":1,"phase":0,"seconds":seconds}
    if scene["kind"]=="orbit" and 2<=seconds<=30:
        return "blender",{"radius":3,"cycles":1,"inclination":20,"seconds":seconds}
    if scene["kind"] in ("bars","timeline"):
        return "svg",scene
    return "native",scene

def render_routed(scene,output,*,vertical=False):
    backend,spec=select(scene)
    if backend=="native":
        from src.code_video_isolation import run_native
        return run_native(scene,output,vertical=vertical)
    if backend=="svg":
        from src.code_video_svg_render import render_svg
        return render_svg(spec,output,vertical=vertical)
    # Blender factory reset and Manim global config must not affect the caller.
    env={k:os.environ[k] for k in ("PATH","HOME","USERPROFILE","SYSTEMROOT","WINDIR","LANG","TMPDIR","TEMP","FFMPEG_BINARY","FFPROBE_BINARY") if k in os.environ}
    args=[sys.executable,"-m","src.code_video_router",backend,json.dumps(spec),str(Path(output).resolve())]
    if vertical:
        args.append("--vertical")
    from src.code_video_isolation import run_bounded_command
    run_bounded_command(args,timeout=900,env=env,cwd=Path(__file__).resolve().parents[1])
    return Path(output)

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
