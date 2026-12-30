"""Analytic lunar phase schematic. Phase zero is new, 0.5 is full."""
import math
import random
from functools import lru_cache

from PIL import Image, ImageDraw

from core.fonts import load_font


@lru_cache(maxsize=2)
def _sphere(radius):
    import numpy as np

    y, x = np.mgrid[-radius:radius, -radius:radius].astype("float32") / radius
    z2 = 1 - x*x - y*y
    z = np.sqrt(np.maximum(0, z2))
    rng = np.random.default_rng(37)
    texture = np.full(x.shape, 210, dtype="float32")
    for n, strength in [(9, 24), (32, 10), (110, 8)]:
        field = Image.fromarray(rng.standard_normal((n, n)).astype("float32"))
        texture += strength * np.asarray(field.resize(x.shape, Image.Resampling.BICUBIC))
    surface = Image.fromarray(texture.clip(90, 240).astype("uint8"))
    draw = ImageDraw.Draw(surface)
    for _ in range(130):
        cx, cy = rng.integers(0, 2*radius, 2)
        r = int(rng.uniform(.004, .05)*radius)
        box = (cx-r, cy-r, cx+r, cy+r)
        draw.arc(box, 20, 160, 125, 2)
        draw.arc(box, 200, 340, 244, 2)
    return x, z, np.asarray(surface), Image.fromarray((z2 >= 0).astype("uint8")*255)


def disk(radius, cycle):
    import numpy as np

    x, z, surface, mask = _sphere(radius)
    angle = math.tau * cycle
    light = (x*math.sin(angle) - z*math.cos(angle)).clip(0, 1)
    level = surface*(.09 + .9*np.sqrt(light))
    return Image.fromarray(level.astype("uint8")).convert("RGB"), mask


@lru_cache(maxsize=4)
def _base(size, title, orbit=True):
    w, h = size
    # Maintain contrast through the documentary grade, even at new moon.
    from PIL import ImageOps
    gradient = Image.radial_gradient("L").resize(size)
    im = ImageOps.colorize(gradient, "#294862", "#17283f")
    d = ImageDraw.Draw(im)
    rng = random.Random(11)
    for _ in range(650):
        x, y = rng.randrange(w), rng.randrange(h)
        d.point((x, y), fill=rng.choice(("#436080", "#b8d9ee")))
    unit = min(size)
    d.text((.075*w, .11*h), "LUNAR PHASES    /    SCHEMATIC", fill="#68e0ce",
           font=load_font(round(unit*.025), True))
    font = load_font(round(unit*.054), True, title)
    if d.textlength(title, font=font) > .85*w:
        font = load_font(max(10, int(font.size*.85*w / d.textlength(title, font=font))), True, title)
    d.text((.075*w, .16*h), title, fill="#f8f6ef", font=font)
    if not orbit:
        return im
    for i in range(8):
        angle = math.tau*i/8
        x = .267*w + .146*unit*math.cos(angle)
        y = .49*h - .146*unit*math.sin(angle)
        d.ellipse((x-4, y-4, x+4, y+4), fill="#7c98af")
    return im


def frame(size, title, phase_range, progress, view="orbit"):
    start, stop = map(float, phase_range)
    if not 0 <= start < stop <= 1:
        raise ValueError("phase_range must increase within one lunation")
    phase = start + progress*(stop-start)
    w, h = size
    if view in {"light", "sequence", "rotation"} and w >= 1.5*h:
        return _detail(size, title, phase, progress, view)
    im = _base(size, title).copy()
    d = ImageDraw.Draw(im)
    radius = round(min(.225*h, .19*w))
    cx, cy = round(w*.69), round(h*.49)
    moon, mask = disk(radius, phase)
    im.paste(moon, (cx-radius, cy-radius), mask)
    d.ellipse((cx-radius, cy-radius, cx+radius, cy+radius), outline="#51708e", width=2)
    # Polar view with incident light from the right. The sunlit half stays fixed.
    x, y, orbit = round(.267*w), cy, round(.146*min(w,h))
    d.ellipse((x-orbit,y-orbit,x+orbit,y+orbit), outline="#53708b", width=2)
    d.arc((x-orbit,y-orbit,x+orbit,y+orbit), -phase*360, 0, fill="#75e4cc", width=4)
    d.ellipse((x-21,y-21,x+21,y+21), fill="#36a2d5")
    mx, my = x+orbit*math.cos(phase*math.tau), y-orbit*math.sin(phase*math.tau)
    box = (mx-14,my-14,mx+14,my+14)
    d.ellipse(box, fill="#334058")
    d.pieslice(box, -90, 90, fill="#ffdb94")
    font = load_font(round(min(size)*.024), True)
    for pos, label in [(x,"ORBIT"),(cx,"VIEW FROM EARTH")]:
        d.text((pos, .775*h), label, font=font, anchor="mm", fill="#a2b9cf")
    # Parallel rays travelling toward the orbit from the Sun on the right.
    # Keep the polar diagram distinct from the Earth-facing disk.
    if w >= 1.5*h:
        left, right = .38*w, .53*w
        step = (right-left)/3
        d.text(((left+right)/2, .315*h), "SUNLIGHT", font=font, anchor="mm", fill="#ffdb94")
        for row in range(7):
            y = (.355 + .045*row)*h
            for k in range(4):
                u = k-(progress*6 % 1)
                strength = max(0., min(1., u*2, (3-u)*2))
                if strength == 0:
                    continue
                x = left+u*step
                tint = tuple(round(a+(b-a)*strength) for a,b in zip((33,57,79),(255,218,145)))
                d.line([(x+.017*h,y-.013*h),(x,y),(x+.017*h,y+.013*h)],
                       fill=tint, width=max(2,round(.007*h)), joint="curve")
                d.line([(x,y),(x+.045*h,y)], fill=tint, width=max(1,round(.004*h)))
    return im


def _detail(size, title, phase, progress, view):
    """Show illuminated fraction, a phase sequence or synchronous rotation."""
    w,h = size
    im = _base(size, title, False).copy()
    draw = ImageDraw.Draw(im)
    teal, gold, white = '#75e4cc', '#ffdb94', '#f8f6ef'

    def label(x,y,text,scale,colour=white,anchor='lm'):
        draw.text((x,y),text,font=load_font(max(10,round(h*scale)),True,text),
                  anchor=anchor,fill=colour)

    def sphere(x,y,r,cycle):
        r = round(r)
        moon,mask = disk(r,cycle)
        im.paste(moon,(round(x)-r,round(y)-r),mask)
        draw.ellipse((x-r,y-r,x+r,y+r),outline='#7997ae',width=2)

    if view == 'sequence':
        # The observer follows the phase around a cyclic strip.
        names = ('NEW','WAXING CRESCENT','FIRST QUARTER','WAXING GIBBOUS',
                 'FULL','WANING GIBBOUS','LAST QUARTER','WANING CRESCENT')
        for i in range(-3,12):
            distance = i - phase*8
            x = w*(.5 + distance*.236)
            if not -.14*w <= x <= 1.14*w:
                continue
            focus = math.exp(-distance**2*2)
            sphere(x,.493*h,(.113+.079*focus)*h,i/8)
            if .09*w <= x <= .91*w:
                label(x,.733*h,names[i%8],.024,gold if focus>.6 else white,'mm')
        draw.polygon([(.49*w,.262*h),(.51*w,.262*h),(.5*w,.285*h)],fill=teal)
    elif view == 'light':
        fraction = (1-math.cos(phase*math.tau))/2

        sphere(w*(.735-.07*progress),.49*h,h*(.225+.077*progress),phase)
        label(.09*w,.35*h,'SUNLIT FRACTION',.032,teal)
        label(.085*w,.48*h,f'{100*fraction:.1f}%',.115)
        label(.09*w,.59*h,'of the visible disk',.035)
        for i in range(101):
            x = (.09+.325*i/100)*w
            draw.line((x,.66*h,x,(.71 if i%10==0 else .69)*h),
                     fill=gold if i<=100*fraction else '#547894',width=max(1,round(.002*w)))
    else:
        x,y,r = .32*w,.514*h,.20*h
        theta = phase*math.tau
        dx,dy = math.cos(theta),-math.sin(theta)
        mx,my = x+r*dx,y+r*dy
        draw.ellipse((x-r,y-r,x+r,y+r),outline='#688fab',width=3)
        draw.arc((x-r,y-r,x+r,y+r),-phase*360,0,fill=teal,width=7)
        draw.line((x,y,mx,my),fill=gold,width=3)
        for xx,yy,rad,colour in [(x,y,.056*h,'#36a2d5'),(mx,my,.082*h,'#c3cdd6'),
                                  (mx-.053*h*dx,my-.053*h*dy,.019*h,'#963b1b')]:
            draw.ellipse((xx-rad,yy-rad,xx+rad,yy+rad),fill=colour)
        # A fixed surface landmark stays on the Earth-facing hemisphere.
        for offset, depth, radius in ((.041,.018,.017),(-.047,-.01,.012),(.008,.053,.01)):
            px = mx+h*(depth*dx-offset*dy)
            py = my+h*(depth*dy+offset*dx)
            rr = h*radius
            draw.ellipse((px-rr,py-rr,px+rr,py+rr), fill='#8d9dab')
        label(x,y,'EARTH',.021,white,'mm')
        label(.59*w,.36*h,'THE NEAR SIDE',.032,teal)
        label(.59*w,.475*h,'One rotation',.055)
        label(.59*w,.55*h,'per orbit',.055)
        label(.59*w,.67*h,'Follow the dot',.033,gold)
    return im
