"""Adapt existing strict scientific animations to narration-timed clips."""
import math
import os
from pathlib import Path
import subprocess
import tempfile

from core.animation_integration import render_animation, select_animation_kind
from core.ffmpeg_utils import ffmpeg_bin, probe_streams

def render_scientific(narration, output, *, seconds, vertical=False, attempts=2):
    """Return None for unsupported concepts; fail explicitly for render errors."""
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 1 <= seconds <= 60:
        raise ValueError("Invalid scene duration")
    if type(attempts) is not int or not 1 <= attempts <= 3:
        raise ValueError("Invalid attempt budget")
    if not isinstance(narration,str) or not 1 <= len(narration) <= 2000:
        raise ValueError("Invalid narration")
    if not select_animation_kind(narration,"animation"):
        return None
    if os.getenv("PV2_ANIMATION_MODE","off").strip().lower() != "auto_strict":
        raise RuntimeError("Scientific animation requires PV2_ANIMATION_MODE=auto_strict")
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    env={k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR") if k in os.environ}
    last=None
    for _ in range(attempts):
        try:
            with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
                asset=render_animation(narration=narration,visual_type="animation",
                    visual_prompt="Conceptual scientific animation",output_dir=tmp,
                    scene_id="scientific",content_type="physics_short" if vertical else "documentary")
                if not asset or asset.get("automated_qa")!="PASS":
                    raise RuntimeError("Scientific source did not pass QA")
                source=Path(asset["path"])
                info=probe_streams(source)
                duration=info["duration_seconds"]
                if not info["has_video"] or not 3 <= duration <= 5:
                    raise RuntimeError("Invalid source clip")
                target=Path(tmp)/"normalized.mp4"
                # Retiming preserves the animation sequence rather than looping it.
                retime_timeout = min(600, max(180, int(seconds * 10)))
                subprocess.run([ffmpeg_bin(),"-nostdin","-v","error","-i",str(source),
                    "-map","0:v:0","-an","-vf",f"setpts={seconds/duration:.9f}*PTS,fps=24",
                    "-t",str(seconds),"-c:v","libx264","-pix_fmt","yuv420p",str(target)],
                    check=True,timeout=retime_timeout,env=env)
                result=probe_streams(target)
                if (not result["has_video"] or result["has_audio"]
                    or (result["width"],result["height"])!=((1080,1920) if vertical else (1920,1080))
                    or abs(result["duration_seconds"]-seconds)>.15):
                    raise RuntimeError("Normalized animation failed QA")
                os.replace(target,output)
                return {"path":output,"renderer":asset["renderer"],"duration_seconds":result["duration_seconds"]}
        except (RuntimeError,OSError,ValueError,subprocess.SubprocessError) as exc:
            last=exc
    raise RuntimeError("Scientific animation failed within retry budget") from last
