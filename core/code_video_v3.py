"""Declarative motion graphics renderer. No generated executable code."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from core.ffmpeg_utils import ffmpeg_bin

KINDS = {"wave", "bars", "timeline", "orbit", "line", "chart", "text", "diagram"}
VERSION = 1

def validate(scene):
    if not isinstance(scene, dict) or set(scene) != {"kind", "title", "labels", "values", "seconds"}:
        raise ValueError("Invalid scene fields")
    if scene["kind"] not in KINDS:
        raise ValueError("Unsupported scene kind")
    if not isinstance(scene["title"], str) or not 1 <= len(scene["title"]) <= 80:
        raise ValueError("Invalid title")
    labels, values = scene["labels"], scene["values"]
    if not isinstance(labels, list) or not isinstance(values, list) or not 1 <= len(labels) == len(values) <= 8:
        raise ValueError("Invalid data length")
    if any(not isinstance(x, str) or len(x) > 30 for x in labels):
        raise ValueError("Invalid label")
    if any(type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 10000 for x in values):
        raise ValueError("Invalid value")
    s = scene["seconds"]
    if type(s) not in (int, float) or not math.isfinite(s) or not 1 <= s <= 60:
        raise ValueError("Invalid duration")
    return scene

def frame(scene, t, size):
    from PIL import Image, ImageDraw, ImageFont
    w,h = size
    im = Image.new("RGB", size, "#101827")
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype("DejaVuSans.ttf", max(16,w//35))
    small = ImageFont.truetype("DejaVuSans.ttf", max(12,w//50))
    d.text((w//12,h//10),scene["title"],font=font,fill="white")
    p = min(1,t*2)
    x0,y0 = w*.12,h*.3
    ww,hh = w*.76,h*.45
    kind = scene["kind"]
    vals,labels = scene["values"],scene["labels"]
    if kind == "wave":
        points = [(x0+ww*i/300,y0+hh/2+hh*.4*math.sin(i/300*math.tau*max(.1,min(vals[0],8))-t*math.tau)) for i in range(301)]
        d.line(points,fill="#56d9ee",width=max(2,w//200))
    elif kind == "orbit":
        cx,cy=w/2,h*.52
        for i in range(len(vals)):
            rad=min(ww,hh)*(.12+.32*(i+1)/len(vals))
            d.ellipse((cx-rad,cy-rad,cx+rad,cy+rad),outline="#667a98",width=2)
            a=t*math.tau/(i+2)
            x,y=cx+rad*math.cos(a),cy+rad*math.sin(a)
            d.ellipse((x-8,y-8,x+8,y+8),fill="#56d9ee")
        d.ellipse((cx-12,cy-12,cx+12,cy+12),fill="#f6c76c")
    elif kind == "bars":
        for i,(label,v) in enumerate(zip(labels,vals)):
            y=y0+i*hh/len(vals)
            d.rectangle((x0,y,x0+ww*.8*v/max(1,max(vals))*p,y+hh/len(vals)*.5),fill="#56d9ee")
            d.text((x0,y+hh/len(vals)*.5),label+" "+str(v),font=small,fill="white")
    elif kind in ("line", "chart"):
        maximum=max(max(vals),1)
        points=[]
        for i,v in enumerate(vals):
            x=x0+ww*i/max(1,len(vals)-1)
            if x>x0+ww*p:
                break
            y=y0+hh-(hh*.85*v/maximum)
            points.append((x,y))
        if len(points)>1:
            d.line(points,fill="#56d9ee",width=max(3,w//160))
        for i,(x,y) in enumerate(points):
            d.ellipse((x-6,y-6,x+6,y+6),fill="white")
            d.text((x,y-16),labels[i],font=small,fill="white",anchor="ms")
    elif kind == "text":
        shown=math.ceil(p*len(labels))
        for i,label in enumerate(labels[:shown]):
            y=y0+i*(hh/max(1,len(labels)))
            d.ellipse((x0,y+10,x0+14,y+24),fill="#56d9ee")
            d.text((x0+30,y),label,font=small,fill="white")
    elif kind == "diagram":
        count=len(labels)
        box_w=ww/max(1,count)*.82
        gap=ww/max(1,count)*.18
        shown=math.ceil(p*count)
        for i,label in enumerate(labels[:shown]):
            x=x0+i*(box_w+gap)
            d.rectangle((x,y0,x+box_w,y0+hh*.55),outline="#56d9ee",
                        width=max(2,w//300),fill="#1c2c47")
            for line_no,line in enumerate(str(label).split("|")[:3]):
                d.text((x+box_w/2,y0+hh*.12+line_no*26),line,font=small,
                       fill="white",anchor="mt")
            if i<count-1 and i+1<shown:
                d.line((x+box_w,y0+hh*.275,x+box_w+gap*.8,y0+hh*.275),
                       fill="#93c5fd",width=max(2,w//320))
                d.polygon([(x+box_w+gap*.8,y0+hh*.275),
                           (x+box_w+gap*.5,y0+hh*.275-gap*.14),
                           (x+box_w+gap*.5,y0+hh*.275+gap*.14)],fill="#93c5fd")
    else:
        d.line((x0,y0+hh/2,x0+ww*p,y0+hh/2),fill="#56d9ee",width=4)
        for i,label in enumerate(labels):
            x=x0+ww*i/max(1,len(labels)-1)
            if x<=x0+ww*p:
                d.ellipse((x-5,y0+hh/2-5,x+5,y0+hh/2+5),fill="white")
                d.text((x,y0+hh/2+12+(i%2)*40),label,font=small,fill="white",anchor="mt")
    d.text((w//12,int(h*.87)),"Illustrative graphic",font=small,fill="#b5c4da")
    return im

def render(scene, output, vertical=False):
    validate(scene)
    size=(1080,1920) if vertical else (1920,1080)
    fps=24
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        target=Path(tmp)/"clip.mp4"
        env={k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR") if k in os.environ}
        with subprocess.Popen([ffmpeg_bin(),"-nostdin","-v","error","-y","-f","rawvideo","-pix_fmt","rgb24","-s",f"{size[0]}x{size[1]}","-r",str(fps),"-i","-","-an","-c:v","libx264","-pix_fmt","yuv420p",str(target)],stdin=subprocess.PIPE,env=env) as proc:
            try:
                for i in range(round(scene["seconds"]*fps)):
                    proc.stdin.write(frame(scene,i/fps,size).tobytes())
                proc.stdin.close()
                timeout = min(300, max(60, int(scene["seconds"] * 5)))
                if proc.wait(timeout=timeout):
                    raise RuntimeError("FFmpeg failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        pass
        os.replace(target,output)
    return output

def main():
    p=argparse.ArgumentParser()
    p.add_argument("scene",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--vertical",action="store_true")
    a=p.parse_args()
    if a.scene.stat().st_size>16384:
        raise ValueError("Scene too large")
    render(json.loads(a.scene.read_text(encoding="utf-8")),a.output,a.vertical)

if __name__ == "__main__":
    main()
