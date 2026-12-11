"""Original SVG motion graphics from bounded V3 data, never raw model SVG."""
import math
from xml.sax.saxutils import escape
from core.code_video_v3 import validate

def frame_svg(scene, progress, *, vertical=False):
    validate(scene)
    if scene["kind"] not in ("bars","timeline"):
        raise ValueError("Unsupported SVG graphic")
    if type(progress) not in (int,float) or not math.isfinite(progress) or not 0<=progress<=1:
        raise ValueError("Invalid progress")
    w,h=(1080,1920) if vertical else (1920,1080)
    labels=scene["labels"]
    values=scene["values"]
    if not labels or len(labels)!=len(values):
        raise ValueError("Labels and values must match")
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
           f'<rect width="{w}" height="{h}" fill="#101b2d"/>']
    def text(x,y,value,size=32):
        parts.append(f'<text x="{x}" y="{y}" font-family="sans-serif" font-size="{size}" fill="#ffffff">{escape(str(value))}</text>')
    text(w*.08,h*.12,scene["title"],40)
    step=h*.68/len(labels)
    maximum=max(max(values),1)
    for i,(label,value) in enumerate(zip(labels,values)):
        y=h*.22+i*step
        text(w*.08,y,label)
        if scene["kind"]=="bars":
            length=w*.76*value/maximum*progress
            parts.append(f'<rect x="{w*.08}" y="{y+12}" width="{length}" height="{min(28,step*.3)}" rx="4" fill="#60a5fa"/>')
            text(w*.08+length,y+55,f"{value*progress:.2f}",24)
        elif progress*len(labels)>=i+1:
            parts.append(f'<circle cx="{w*.08}" cy="{y+25}" r="8" fill="#60a5fa"/>')
            text(w*.12,y+35,value,24)
    return "".join(parts)+"</svg>"
