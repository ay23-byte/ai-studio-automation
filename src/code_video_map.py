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
    width=w-160
    # Fit the geographical extent of the requested route. Mapping every local
    # route onto a world-wide 360° grid made nearby points nearly coincident:
    # the acceptance clip changed zero sampled pixels despite its valid MP4.
    height=min(width/2, h-top-(440 if vertical else 260))
    points=spec["points"]
    longitudes=[p["lon"] for p in points]
    latitudes=[p["lat"] for p in points]
    ratio=width/height
    lon_span=min(360, max(8.0, (max(longitudes)-min(longitudes))*1.35,
                          (max(latitudes)-min(latitudes))*1.35*ratio))
    lat_span=min(180, max(4.0, lon_span/ratio,
                          (max(latitudes)-min(latitudes))*1.35))

    def bounds(values, span, limit):
        mid=(min(values)+max(values))/2
        lo=max(-limit,min(limit-span,mid-span/2))
        return lo,lo+span

    west,east=bounds(longitudes,lon_span,180)
    south,north=bounds(latitudes,lat_span,90)
    def xy(lon,lat):
        return left+(lon-west)*width/(east-west),top+(north-lat)*height/(north-south)

    def grid_values(low,high):
        span=high-low
        step=next((step for step in (1,2,5,10,15,20,30,45,60,90) if span/step<=8),90)
        return range(math.ceil(low/step)*step, math.floor(high/step)*step+1, step)
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">',
           f'<rect width="{w}" height="{h}" fill="#101827"/>',
           f'<text x="80" y="90" fill="white" font-size="38">{escape(spec["title"])}</text>',
           '<text x="80" y="145" fill="#b5c7da" font-size="25">Schematic coordinates — not for navigation</text>']
    for lon in grid_values(west,east):
        x,y=xy(lon,north)
        parts.append(f'<path d="M{x} {y} v{height}" stroke="#334155"/>')
    for lat in grid_values(south,north):
        x,y=xy(west,lat)
        parts.append(f'<path d="M{x} {y} h{width}" stroke="#334155"/>')
    rows_per_column = 12 if vertical else 6
    caption_size = 21 if vertical else 24
    # Hold the completed map for the final quarter of the narration beat.
    # Previously the last pin/label appeared only on the final frame, making
    # the destination unreadable and invisible to many frame samplers.
    count=min(1.0,progress/0.75)*(len(points)-1)
    for i,(a,b) in enumerate(zip(points,points[1:])):
        fraction=min(1,max(0,count-i))
        x,y=xy(a["lon"],a["lat"])
        X,Y=xy(b["lon"],b["lat"])
        parts.append(f'<path d="M{x} {y} L{x+(X-x)*fraction} {y+(Y-y)*fraction}" stroke="#38bdf8" stroke-width="16" stroke-linecap="round" fill="none"/>')
    for i,p in enumerate(points):
        if i<=count:
            x,y=xy(p["lon"],p["lat"])
            parts.append(f'<circle cx="{x}" cy="{y}" r="13" stroke="#101827" stroke-width="3" fill="#fbbf24"/>')
            card_x=80+(i//rows_per_column)*(w//2)
            card_y=top+height+20+(i%rows_per_column)*29
            card_w=w-160 if vertical else w//2-120
            # The route index is a progressive legend: each site appears when
            # reached. A coloured row makes that editorial change readable
            # even on a small screen, without fabricating underlying geography.
            parts.append(f'<rect x="{card_x}" y="{card_y}" width="{card_w}" height="27" rx="5" fill="#304c69"/>')
            parts.append(f'<text x="{card_x+12}" y="{card_y+22}" font-size="{caption_size}" fill="white">{i+1}. {escape(p["label"])}</text>')
            parts.append(f'<text x="{x+10}" y="{y-10}" font-size="20" fill="white">{i+1}</text>')
    parts.append(f'<text x="80" y="{h-40}" font-size="20" fill="#b5c7da">Source: {escape(urlsplit(spec["source"]).hostname)}</text></svg>')
    return "".join(parts)
