"""Offline renderer provisioning smoke; no production credentials."""
from pathlib import Path
import subprocess
import sys

out = Path("renderer-smoke").resolve()
out.mkdir(exist_ok=True)

def run(*args, timeout=600):
    subprocess.run(args, check=True, timeout=timeout)

def verify(path):
    if not path.is_file() or not path.stat().st_size:
        raise RuntimeError(f"Missing render: {path}")
    run("ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-")

scene = out / "smoke_scene.py"
scene.write_text("""from manim import *
class Smoke(Scene):
    def construct(self):
        self.play(Create(Circle()), run_time=1)
""", encoding="utf-8")
run(sys.executable, "-m", "manim", "-ql", "--media_dir", str(out / "manim"), str(scene), "Smoke")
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
scene.cycles.samples = 16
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
scene.render.image_settings.file_format = 'PNG'
scene.render.filepath = str(Path(__file__).parent / 'frame_')
bpy.ops.render.render(animation=True)
""", encoding="utf-8")
run("blender", "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(script))
run("ffmpeg", "-y", "-framerate", "8", "-start_number", "1", "-i", str(out / "frame_%04d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out / "blender.mp4"))
verify(out / "blender.mp4")
import cairosvg
cairosvg.svg2png(bytestring=b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><circle cx="32" cy="32" r="20" fill="red"/></svg>', write_to=str(out / "cairo.png"))
verify(out / "cairo.png")
print("Manim, Blender and Cairo real-render smoke passed.")
