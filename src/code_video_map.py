"""Render schematic geographic routes, not navigational maps."""
import math
from html import escape
from urllib.parse import urlsplit

def validate(spec):
    if not isinstance(spec,dict) or set(spec)!={"title","source","points","seconds"}:
        raise ValueError("Invalid map schema")
    if not isinstance(spec["title"],str) or not 1<=len(spec["title"])<=80:
        raise ValueError("Invalid title")
    if not isinstance(spec["source"],str):
        raise ValueError("Invalid source")
    url=urlsplit(spec["source"])
    if url.scheme!="https" or not url.hostname or url.username or url.password or len(spec["source"])>500:
        raise ValueError("HTTPS source required")
    if type(spec["seconds"]) not in (int,float) or not 1<=spec["seconds"]<=30:
        raise ValueError("Invalid duration")
    if not isinstance(spec["points"],list) or not 2<=len(spec["points"])<=12:
        raise ValueError("Expected 2–12 locations")
    for point in spec["points"]:
        if not isinstance(point,dict) or set(point)!={"label","lat","lon"} or not isinstance(point["label"],str) or not 1<=len(point["label"])<=40:
            raise ValueError("Invalid location")
        for key,limit in (("lat",90),("lon",180)):
            v=point[key]
            if type(v) not in (int,float) or not math.isfinite(v) or abs(v)>limit:
                raise ValueError("Invalid coordinates")
    if any(abs(a["lon"]-b["lon"])>180 for a,b in zip(spec["points"],spec["points"][1:])):
        raise ValueError("Antimeridian crossing not supported")
    return spec

def frame_svg(spec,progress,*,vertical=False):
    validate(spec)
    if not math.isfinite(progress) or not 0<=progress<=1:
        raise ValueError("Invalid progress")
    w,h=(1080,1920) if vertical else (1920,1080)
    left,top=80,220
    width=min(w-160,1100)
    height=width/2
    def xy(lon,lat):
        return left+(lon+180)*width/360,top+(90-lat)*height/180
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">',
           f'<rect width="{w}" height="{h}" fill="#101827"/>',
           f'<text x="80" y="90" fill="white" font-size="38">{escape(spec["title"])}</text>',
           '<text x="80" y="145" fill="#b5c7da" font-size="25">Schematic coordinates — not for navigation</text>']
    for lon in range(-180,181,30):
        x,y=xy(lon,90)
        parts.append(f'<path d="M{x} {y} v{height}" stroke="#334155"/>')
    for lat in range(-90,91,30):
        x,y=xy(-180,lat)
        parts.append(f'<path d="M{x} {y} h{width}" stroke="#334155"/>')
    points=spec["points"]
    rows_per_column = 12 if vertical else 6
    caption_size = 21 if vertical else 24
    count=progress*(len(points)-1)
    for i,(a,b) in enumerate(zip(points,points[1:])):
        fraction=min(1,max(0,count-i))
        x,y=xy(a["lon"],a["lat"])
        X,Y=xy(b["lon"],b["lat"])
        parts.append(f'<path d="M{x} {y} L{x+(X-x)*fraction} {y+(Y-y)*fraction}" stroke="#38bdf8" stroke-width="5" fill="none"/>')
    for i,p in enumerate(points):
        if i<=count:
            x,y=xy(p["lon"],p["lat"])
            parts.append(f'<circle cx="{x}" cy="{y}" r="8" fill="#fbbf24"/>')
            parts.append(f'<text x="{80+(i//rows_per_column)*(w//2)}" y="{top+height+45+(i%rows_per_column)*29}" font-size="{caption_size}" fill="white">{i+1}. {escape(p["label"])}</text>')
            parts.append(f'<text x="{x+10}" y="{y-10}" font-size="20" fill="white">{i+1}</text>')
    parts.append(f'<text x="80" y="{h-40}" font-size="20" fill="#b5c7da">Source: {escape(urlsplit(spec["source"]).hostname)}</text></svg>')
    return "".join(parts)
