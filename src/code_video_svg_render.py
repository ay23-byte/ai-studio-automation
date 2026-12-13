"""Optional CairoSVG rasterization and video encoding."""
import os
from pathlib import Path
import subprocess
import tempfile
from core.code_video_v3 import validate
from core.ffmpeg_utils import ffmpeg_bin, probe_streams
from src.code_video_svg import frame_svg

def render_svg(scene, output, *, vertical=False):
    validate(scene)
    if scene["kind"] not in ("bars","timeline","line","chart","text","diagram"):
        raise ValueError("Unsupported SVG scene")
    return _encode_frames(scene, output, frame_svg, vertical=vertical)

def render_map(scene, output, *, vertical=False):
    from src.code_video_map import validate as validate_map, frame_svg as map_frame
    validate_map(scene)
    return _encode_frames(scene, output, map_frame, vertical=vertical)

def _encode_frames(scene, output, draw_frame, *, vertical=False):
    import cairosvg
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    count=round(scene["seconds"]*24)
    env={k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR") if k in os.environ}
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        work=Path(work)
        # Store PNG frames on disk to avoid unbounded pipe writes or RAM use.
        for i in range(count):
            svg=draw_frame(scene,i/max(1,count-1),vertical=vertical)
            cairosvg.svg2png(bytestring=svg.encode("utf-8"),write_to=str(work/f"frame-{i:05d}.png"),unsafe=False)
        target=work/"clip.mp4"
        encode_timeout = min(900, max(300, int(scene["seconds"] * 12)))
        subprocess.run([ffmpeg_bin(),"-nostdin","-v","error","-framerate","24",
            "-i",str(work/"frame-%05d.png"),"-an","-c:v","libx264","-pix_fmt","yuv420p",
            "-movflags","+faststart",str(target)],check=True,timeout=encode_timeout,env=env)
        info=probe_streams(target)
        if (not info["has_video"] or info["has_audio"] or info["video_codec"]!="h264"
            or (info["width"],info["height"])!=((1080,1920) if vertical else (1920,1080))
            or abs(info["duration_seconds"]-scene["seconds"])>.12):
            raise RuntimeError("SVG video failed media QA")
        os.replace(target,output)
    return output
