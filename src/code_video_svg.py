"""Original SVG motion graphics from bounded V3 data, never raw model SVG."""
import math
from xml.sax.saxutils import escape
from core.code_video_v3 import validate

def frame_svg(scene, progress, *, vertical=False):
    validate(scene)
    if scene["kind"] not in ("bars","timeline","line","chart","text","diagram"):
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
    kind=scene["kind"]
    step=h*.68/len(labels)
    maximum=max(max(values),1)
    if kind in ("line","chart"):
        points=[]
        for i,value in enumerate(values):
            x=w*.08+w*.84*i/max(1,len(values)-1)
            if x>w*.08+w*.84*progress:
                break
            y=h*.22+h*.6*(1-value/maximum)
            points.append((x,y))
        if len(points)>1:
            polyline=" ".join(f"{x:.1f},{y:.1f}" for x,y in points)
            parts.append(f'<polyline points="{polyline}" fill="none" stroke="#60a5fa" stroke-width="6"/>')
        for i,(x,y) in enumerate(points):
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9" fill="#ffffff"/>')
            text(x,y-18,labels[i],24)
    elif kind=="text":
        shown=math.ceil(progress*len(labels))
        for i,label in enumerate(labels[:shown]):
            y=h*.22+i*(h*.6/max(1,len(labels)))
            parts.append(f'<circle cx="{w*.09}" cy="{y+10}" r="9" fill="#60a5fa"/>')
            text(w*.13,y,label,30)
    elif kind=="diagram":
        count=len(labels)
        box_w=w*.84/max(1,count)*.82
        gap=w*.84/max(1,count)*.18
        shown=math.ceil(progress*count)
        for i,label in enumerate(labels[:shown]):
            x=w*.08+i*(box_w+gap)
            parts.append(f'<rect x="{x:.1f}" y="{h*.3:.1f}" width="{box_w:.1f}" height="{h*.3:.1f}" rx="10" fill="#1c2c47" stroke="#60a5fa" stroke-width="3"/>')
            text(x+box_w/2,h*.36,str(label).split("|")[0],26)
            if i<count-1 and i+1<shown:
                arrow_y=h*.45
                x_end=x+box_w
                parts.append(f'<line x1="{x_end:.1f}" y1="{arrow_y:.1f}" x2="{x_end+gap*.75:.1f}" y2="{arrow_y:.1f}" stroke="#93c5fd" stroke-width="4"/>')
                parts.append(f'<polygon points="{x_end+gap*.75:.1f},{arrow_y:.1f} {x_end+gap*.45:.1f},{arrow_y-12:.1f} {x_end+gap*.45:.1f},{arrow_y+12:.1f}" fill="#93c5fd"/>')
    else:
        for i,(label,value) in enumerate(zip(labels,values)):
            y=h*.22+i*step
            text(w*.08,y,label)
            if kind=="bars":
                length=w*.76*value/maximum*progress
                parts.append(f'<rect x="{w*.08}" y="{y+12}" width="{length}" height="{min(28,step*.3)}" rx="4" fill="#60a5fa"/>')
                text(w*.08+length,y+55,f"{value*progress:.2f}",24)
            elif progress*len(labels)>=i+1:
                parts.append(f'<circle cx="{w*.08}" cy="{y+25}" r="8" fill="#60a5fa"/>')
                text(w*.12,y+35,value,24)
    return "".join(parts)+"</svg>"
