"""Optional Manim renderer for validated numerical function specifications."""
import math
import os
from pathlib import Path
import tempfile

from core.ffmpeg_utils import probe_streams

def validate_parameters(spec):
    if not isinstance(spec,dict) or set(spec)!={"function","amplitude","frequency","phase","seconds"}:
        raise ValueError("Invalid parameter schema")
    if spec["function"] not in ("sine","cosine","quadratic"):
        raise ValueError("Unsupported function")
    for key,lo,hi in (("amplitude",.1,2),("frequency",.1,4),("phase",-6.3,6.3),("seconds",2,30)):
        value=spec[key]
        if type(value) not in (int,float) or not math.isfinite(value) or not lo<=value<=hi:
            raise ValueError("Invalid "+key)
    return dict(spec)

def evaluate(spec,x):
    a,f,p=spec["amplitude"],spec["frequency"],spec["phase"]
    if spec["function"]=="quadratic":
        return a*((x-p/6.3)/4)**2
    return a*(math.sin if spec["function"]=="sine" else math.cos)(f*x+p)

def output_geometry(vertical: bool, *, capacity=None) -> tuple[int, int]:
    """Delivery size for this scene, honouring the resource-aware plan without changing aspect.

    Separated from rendering so the decision is testable without Manim or Blender installed -- the
    reason ``quality_plan`` reports a ``render_scale`` at all is for it to reach these engines.
    Passing ``capacity`` lets a caller reuse one plan across a whole episode; the default probes the
    host, which costs /proc reads and a PATH lookup, not a render.
    """
    from src.render_capacity import quality_plan, scaled_resolution
    plan = capacity if isinstance(capacity, dict) and "tier" in (capacity or {}) else quality_plan()
    return scaled_resolution(*(1080, 1920) if vertical else (1920, 1080), plan)


def render_parameters(spec,output,*,vertical=False,capacity=None):
    spec=validate_parameters(spec)
    import manim as m
    output=Path(output).resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    width,height=output_geometry(vertical,capacity=capacity)
    class FunctionScene(m.Scene):
        def construct(self):
            axes=m.Axes(x_range=[-4,4,1],y_range=[-4,4,1],
                        x_length=6 if vertical else 10,y_length=5,
                        tips=False)
            graph=axes.plot(lambda x:evaluate(spec,x),x_range=[-4,4],color=m.BLUE)
            title=m.Text(spec["function"].capitalize()+" function",font_size=32).next_to(axes,m.UP)
            self.add(axes,title)
            hold=min(2.0,spec["seconds"]*.2)
            self.play(m.Create(graph),run_time=spec["seconds"]-hold)
            self.wait(hold)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        with m.tempconfig({"media_dir":work,"output_file":"function","pixel_width":width,
                           "pixel_height":height,"frame_width":8 if vertical else 14.222222,
                           "frame_height":14.222222 if vertical else 8,"frame_rate":24,
                           "disable_caching":True,"write_to_movie":True,"preview":False,
                           "background_color":"#101827"}):
            scene=FunctionScene()
            scene.render()
            target=Path(scene.renderer.file_writer.movie_file_path)
            info=probe_streams(target)
            if (not info["has_video"] or info["has_audio"] or
                (info["width"],info["height"])!=(width,height) or
                abs(info["duration_seconds"]-spec["seconds"])>.15):
                raise RuntimeError("Manim output failed media QA")
            os.replace(target,output)
    return output
