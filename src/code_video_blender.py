"""Optional Blender backend for original conceptual orbital illustrations."""
import math
import os
from pathlib import Path
import tempfile
from core.ffmpeg_utils import probe_streams

def validate_parameters(spec):
    if not isinstance(spec,dict) or set(spec)!={"radius","cycles","inclination","seconds"}:
        raise ValueError("Invalid orbit schema")
    for key,lo,hi in (("radius",2,4),("cycles",.25,3),("inclination",0,60),("seconds",2,30)):
        v=spec[key]
        if type(v) not in (int,float) or not math.isfinite(v) or not lo<=v<=hi:
            raise ValueError("Invalid "+key)
    return dict(spec)

def position(spec,t):
    angle=2*math.pi*spec["cycles"]*t
    tilt=math.radians(spec["inclination"])
    r=spec["radius"]
    return (r*math.cos(angle),r*math.sin(angle)*math.cos(tilt),r*math.sin(angle)*math.sin(tilt))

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
    import bpy
    from mathutils import Vector
    output=Path(output).resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    # Dedicated Blender process only: factory reset clears its scene.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    width,height=output_geometry(vertical,capacity=capacity)
    scene.render.resolution_x=width
    scene.render.resolution_y=height
    scene.render.resolution_percentage=100
    scene.render.fps=24
    scene.frame_start=1
    scene.frame_end=round(spec["seconds"]*24)
    def sphere(radius,color):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=radius)
        obj=bpy.context.object
        material=bpy.data.materials.new("Illustration")
        material.diffuse_color=(*color,1)
        obj.data.materials.append(material)
        return obj
    sphere(1,(.15,.4,.9))
    satellite=sphere(.25,(1,.55,.12))
    for frame in range(1,scene.frame_end+1):
        satellite.location=position(spec,(frame-1)/max(1,scene.frame_end-1))
        satellite.keyframe_insert(data_path="location",frame=frame)
    bpy.ops.object.camera_add(location=(9,-12,10))
    camera=bpy.context.object
    camera.rotation_euler=(-camera.location).to_track_quat("-Z","Y").to_euler()
    camera.data.type="ORTHO"
    camera.data.ortho_scale=18 if vertical else 12
    scene.camera=camera
    bpy.ops.object.light_add(type="AREA",location=(4,-5,8))
    light=bpy.context.object
    light.rotation_euler=(-light.location).to_track_quat("-Z","Y").to_euler()
    light.data.energy=1800
    light.data.shape="DISK"
    light.data.size=8
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        scene.render.image_settings.file_format="FFMPEG"
        scene.render.ffmpeg.format="MPEG4"
        scene.render.ffmpeg.codec="H264"
        scene.render.filepath=str(Path(tmp)/"orbit")
        bpy.ops.render.render(animation=True)
        clips=list(Path(tmp).glob("*.mp4"))
        if len(clips)!=1:
            raise RuntimeError("Expected exactly one Blender clip")
        info=probe_streams(clips[0])
        if not info["has_video"] or info["has_audio"] or (info["width"],info["height"])!=(width,height) or abs(info["duration_seconds"]-spec["seconds"])>.15:
            raise RuntimeError("Blender clip failed media QA")
        os.replace(clips[0],output)
    return output
