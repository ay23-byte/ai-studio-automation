"""Offline renderer provisioning smoke; no production credentials."""
from pathlib import Path
import json
import subprocess
import sys
import traceback

# This file is executed by path (`python scripts/ci/renderer_smoke.py`), which puts
# scripts/ci -- not the repository root -- at the head of sys.path. The content gate lives in
# the repo, so without this the very first import inside verify() raises ModuleNotFoundError and
# the workflow dies in the render step with nothing but "exit code 1".
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _escape(value):
    return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")[:400]


def _annotate_unhandled(exc_type, exc, tb):
    """Report the real failure as a check annotation, then exit non-zero.

    The step log and artifacts of a failed run sit on blob storage and are unreachable for a
    consumer restricted to the GitHub API, which made an earlier Mission 03 failure undiagnosable
    from its exit code alone. Annotations are readable through the check-run API, so a broken
    renderer now says which renderer and why.
    """
    traceback.print_exception(exc_type, exc, tb)
    print(f"::error title=renderer smoke::{_escape(f'{exc_type.__name__}: {exc}')}", flush=True)
    sys.exit(1)


sys.excepthook = _annotate_unhandled

out = Path("renderer-smoke").resolve()
out.mkdir(exist_ok=True)

# Decide the workload from the host instead of hardcoding samples and quality, and keep the
# decision in the artifact so a reviewer can see why a runner rendered what it did.
from src.render_capacity import quality_plan

plan = quality_plan(probe_encoder=False)
(out / "capacity.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
print(f"capacity: tier={plan['tier']} manim={plan['manim_quality_flag']} "
      f"samples={plan['blender_cycles_samples']} preset={plan['x264_preset']}", flush=True)

def run(*args, timeout=600):
    subprocess.run(args, check=True, timeout=timeout)

def verify(path, *, expect_motion=True, expected_seconds=None, label=None):
    """Prove a render exists, decodes, and actually contains moving picture.

    Existence and decodability were the whole bar before, which is not a bar at all: an empty
    Blender collection, an off-screen Manim scene and a single still frame all satisfy it. The
    content gate measures black frames, frozen spans, flash frames, accumulated motion and
    duration from real pixels, and its report is kept as artifact evidence.
    """
    if not path.is_file() or not path.stat().st_size:
        raise RuntimeError(f"Missing render: {path}")
    run("ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-")
    from src.visual_content_qa import inspect_render
    report = inspect_render(path, expect_motion=expect_motion, expected_seconds=expected_seconds)
    name = label or path.stem
    (out / f"content_qa_{name}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    # One notice line per render, so the measured numbers are retrievable through the
    # check-run annotations API. A silent green run proves only that nothing raised; the
    # acceptance criterion for this mission is execution evidence, and evidence has to be
    # readable by whoever reviews it. Failures stay ::error::, which is what made the
    # calibration of this gate possible in the first place.
    print(f"::notice title=rendered content QA::{_escape(name + ' ' + report['status'] + ' region=' + format(report['changed_region_fraction'], '.4f') + ' net=' + format(report['net_change_fraction'], '.4f') + ' frozen=' + format(report['longest_frozen_seconds'], '.2f') + 's flashes=' + str(report['flash_frame_count']) + ' black=' + str(report['black_frame_count']) + ' size=' + str(report['width']) + 'x' + str(report['height']))}", flush=True)
    print(f"{name}: {report['status']} changed_region="
          f"{report['changed_region_fraction']:.4f} longest_frozen="
          f"{report['longest_frozen_seconds']:.2f}s flashes={report['flash_frame_count']}",
          flush=True)
    if report["status"] == "FAIL":
        raise RuntimeError(f"{name}: rendered-content QA failed: " + "; ".join(report["failures"])[:400])
    return report

scene = out / "smoke_scene.py"
scene.write_text("""from manim import *
import numpy as np


class Smoke(Scene):
    \"\"\"Multi-capability scene: progressive draw, data visualization, text reveal, transform.

    The previous fixture was a single Create(Circle()) at 0.87% accumulated frame change, which
    proved Manim started but hardly proved it could produce motion graphics. Equation rendering
    (Tex) is deliberately absent: it needs a LaTeX toolchain the runner does not carry, and
    silently omitting it would make the smoke claim more than it verifies.
    \"\"\"

    def construct(self):
        circle = Circle(color=BLUE)
        self.play(Create(circle), run_time=1)
        axes = Axes(x_range=[0, 2 * PI], y_range=[-1.2, 1.2], axis_config={"color": WHITE})
        graph = axes.plot(lambda x: np.sin(x), color=YELLOW)
        label = axes.input_to_graph_point(PI / 2, graph)
        dot = Dot(label, color=RED)
        self.play(Create(axes), Create(graph), run_time=1.5)
        self.play(FadeIn(dot), run_time=0.5)
        title = Text("MOTION", font_size=64)
        self.play(Write(title), run_time=1)
        box = Square(color=GREEN)
        self.play(Transform(title, box), run_time=1)
        self.play(FadeOut(Group(circle, axes, graph, dot, title)), run_time=0.5)
""", encoding="utf-8")
run(sys.executable, "-m", "manim", plan["manim_quality_flag"], "--media_dir", str(out / "manim"), str(scene), "Smoke")
videos = list((out / "manim").rglob("Smoke.mp4"))
if len(videos) != 1:
    raise RuntimeError("Expected one Manim render")
verify(videos[0])
script = out / "blender_scene.py"
script.write_text("""import bpy
from pathlib import Path
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = {samples}
# Ubuntu's Blender package is built without OpenImageDenoise.
# This fixture tests real CPU rendering, not optional denoising.
scene.cycles.use_denoising = False
for layer in scene.view_layers:
    layer.cycles.use_denoising = False
scene.render.resolution_x = 320
scene.render.resolution_y = 180
scene.render.resolution_percentage = 100
scene.frame_start = 1
scene.frame_end = 8
scene.render.fps = 8
cube = bpy.data.objects['Cube']
cube.rotation_euler.z = 0
cube.keyframe_insert(data_path='rotation_euler', frame=1)
cube.rotation_euler.z = 1
cube.keyframe_insert(data_path='rotation_euler', frame=8)
# Move the camera as well as the subject: a static-camera render would not exercise the
# path this mission calls "cinematic 3D camera movements".
camera = bpy.data.objects.get('Camera')
if camera is not None:
    camera.location = (-4.0, -4.0, 2.6)
    camera.keyframe_insert(data_path='location', frame=1)
    camera.location = (-2.4, -5.2, 1.4)
    camera.keyframe_insert(data_path='location', frame=scene.frame_end)
    track = camera.constraints.new(type='TRACK_TO')
    track.target = cube
    track.track_axis = 'TRACK_NEGATIVE_Z'
    track.up_axis = 'UP_Y'
scene.render.image_settings.file_format = 'PNG'
scene.render.filepath = str(Path(__file__).parent / 'frame_')
bpy.ops.render.render(animation=True)
""".format(samples=plan["blender_cycles_samples"]), encoding="utf-8")
run("blender", "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(script))
run("ffmpeg", "-y", "-framerate", "8", "-start_number", "1", "-i", str(out / "frame_%04d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out / "blender.mp4"))
verify(out / "blender.mp4")
import cairosvg
cairosvg.svg2png(bytestring=b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><circle cx="32" cy="32" r="20" fill="red"/></svg>', write_to=str(out / "cairo.png"))
verify(out / "cairo.png", expect_motion=False, label="cairo_still_asset")
print("Manim, Blender and Cairo real-render smoke passed.")
