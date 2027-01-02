"""Original portrait schematics for transformer explainers."""
import math
import re

from PIL import Image, ImageDraw


def plan(script, scene):
    """Require electrical context and preserve explicit media directions."""
    if script.get("category") not in ("physics", "engineering", "science"):
        return None
    if any(scene.get(k) for k in ("visual_type", "asset_type", "kind", "diagram_type")):
        return None
    context = " ".join(str(s.get("say", "")) for s in script["scenes"]).lower()
    if not (re.search(r"\btransformers?\b|ट्रांसफ[ॉा]र्मर", context)
            and re.search(r"\bcore\b|कोर", context)):
        return None
    for line in re.split(r"[.!?।]", str(scene.get("say", "")).lower()):
        if re.search(r"\b(no|never|not|without)\b|नहीं|बिना", line):
            continue
        coil = re.search(r"\bcoils?\b|कुंडल", line)
        voltage = "voltage" in line or "वोल्टेज" in line
        turns = "turns" in line or "चक्कर" in line
        if voltage and turns and re.search(r"twice|double|more turns|दुगु?न|ज्यादा|ज़्यादा", line):
            return "ratio"
        if not coil:
            continue
        if re.search(r"\bcore\b|कोर", line) and re.search(r"\btwo\b|separate|दो अलग", line):
            return "windings"
        if re.search(r"magnetic field|चुंबकीय क्षेत्र", line) and re.search(
                r"alternating current|बदलती|बदलाव|reversal", line):
            return "flux"
        if re.search(r"primary|प्राथमिक", line) and re.search(r"alternating current|प्रत्यावर्ती", line):
            return "primary"
        if voltage and re.search(r"induc|उत्पन्न|पैदा", line) and (turns or re.search(r"field|क्षेत्र", line)):
            return "induction"
    return None


def frame(view, progress):
    """Show shared windings, reversing core flux and induced EMF in quadrature."""
    im = Image.new("RGB", (1080, 1920), "#0b192b")
    d = ImageDraw.Draw(im)
    for x in range(0, 1080, 60):
        for y in range(0, 1920, 60):
            d.point((x, y), "#52657c")
    for inset in range(0, 140, 10):
        d.rounded_rectangle((184+inset, 570+inset, 896-inset, 1210-inset),
                            radius=max(12, 105-inset), outline="#425971", width=8)
    phase = progress * 4 * math.pi
    flux = math.sin(phase)
    if view != "windings":
        for y, direction in ((640, 1), (1140, -1)):
            sign = direction if flux >= 0 else -direction
            for x in range(390, 700, 74):
                cx = x + round(direction * 32 * (1-math.cos(phase)))
                color = (49, 90+int(150*abs(flux)), 125+int(125*abs(flux)))
                d.line([(cx-14*sign, y-19), (cx+5*sign, y), (cx-14*sign, y+19)],
                       fill=color, width=9, joint="curve")
    # Show a 2:1 turns ratio when illustrating voltage multiplication.
    for side, x, turns in ((-1, 254, 5 if view == "ratio" else 6), (1, 826, 10)):
        for i in range(turns):
            y = 740 + round(i*300/(turns-1))
            length = 196
            if view == "windings":
                length = round(length * max(0, min(1, progress*2.5-i/turns-(side+1)*0.24)))
            if not length:
                continue
            for offset, width, color in ((4, 28, "#5a3029"), (0, 22, "#e98951"), (-5, 6, "#ffce8e")):
                if view == "primary" and side == 1:
                    color = "#52657c"
                d.line([(x-98, y+offset), (x-98+length, y+offset-12)], fill=color, width=width)
    if view != "windings":
        y = 1340
        d.line((202, y, 878, y), fill="#52657c", width=3)
        wave = math.sin if view in ("flux", "primary") else lambda t: -math.cos(t)
        if view == "ratio":
            d.line([(x, y-round(38*wave(phase+(x-878)*math.tau/338))) for x in range(202, 879)],
                   fill="#58d8ed", width=6)
        color = "#58d8ed" if view == "flux" else "#ffae71"
        d.line([(x, y-round(76*wave(phase+(x-878)*math.tau/338))) for x in range(202, 879)],
               fill=color, width=7)
        cy = y-round(76*wave(phase))
        d.ellipse((866, cy-12, 890, cy+12), fill=color)
    return im
