"""A 2.5D camera move over one still picture.

The picture is laid over a grid and each grid point moves by its estimated distance from the
camera: the ground and the middle of the frame are near and move most, the top and the outer
edges are far and move least. The view then drifts sideways and pushes in, which separates
foreground, middle ground and background.

This is an estimate from the layout of the frame, not a cutout of the subject. No depth or
segmentation model is used, so nothing is downloaded, invented or painted into the picture.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from core import ffmpeg_utils

FPS = 30
_COLUMNS, _ROWS = 24, 16
# Travel of the nearest point relative to the farthest one, as a share of the frame.
_DRIFT, _PUSH = 0.075, 0.13


def depth_at(x: float, y: float) -> float:
    """Estimated nearness (0 far, 1 near) of a point given as shares of the width and height."""
    ground = max(0.0, (y - 0.35) / 0.65) ** 1.3
    subject = max(0.0, 1.0 - ((x - 0.5) / 0.42) ** 2 - ((y - 0.55) / 0.5) ** 2)
    return min(1.0, 0.10 + 0.40 * ground + 0.55 * subject)


def _mesh(progress: float, size, source):
    """The quadrilaterals of ``source`` that fill the regular output grid at one moment."""
    (width, height), (source_w, source_h) = size, source
    margin = 0.06                       # the move never reaches past the edge of the picture

    def point(column, row):
        x, y = column / _COLUMNS, row / _ROWS
        near = depth_at(x, y)
        zoom = 1.0 + _PUSH * progress * (0.25 + 0.75 * near)
        shift = _DRIFT * (progress - 0.5) * (near - 0.35)
        u = 0.5 + (x - 0.5) / zoom - shift
        v = 0.5 + (y - 0.5) / zoom
        return ((margin + (1 - 2 * margin) * u) * source_w, (margin + (1 - 2 * margin) * v) * source_h)

    quads = []
    for row in range(_ROWS):
        for column in range(_COLUMNS):
            box = (round(column * width / _COLUMNS), round(row * height / _ROWS),
                   round((column + 1) * width / _COLUMNS), round((row + 1) * height / _ROWS))
            corners = (point(column, row), point(column, row + 1),
                       point(column + 1, row + 1), point(column + 1, row))
            quads.append((box, tuple(value for corner in corners for value in corner)))
    return quads


def render_depth_move(source, seconds: float, size, out, encoding) -> Path:
    """Write the move as a silent clip of exactly ``seconds``."""
    from PIL import Image, ImageOps

    out, (width, height) = Path(out), size
    with Image.open(source) as opened:
        # A third larger than the output, so the push does not soften the picture.
        picture = ImageOps.fit(ImageOps.exif_transpose(opened).convert("RGB"),
                               (width * 4 // 3, height * 4 // 3), Image.Resampling.LANCZOS)
    count = max(2, int(round(float(seconds) * FPS)))
    with tempfile.TemporaryDirectory(prefix="parallax-", dir=out.parent) as folder:
        for index in range(count):
            share = index / (count - 1)
            eased = share * share * (3 - 2 * share)
            frame = picture.transform((width, height), Image.Transform.MESH,
                                      _mesh(eased, (width, height), picture.size), Image.Resampling.BICUBIC)
            frame.save(Path(folder) / f"f{index:05d}.jpg", quality=94, subsampling=0)
        ffmpeg_utils.run([ffmpeg_utils.ffmpeg_bin(), "-y", "-loglevel", "error", "-framerate", str(FPS),
                          "-i", str(Path(folder) / "f%05d.jpg"), "-vf",
                          "scale=out_range=tv,format=yuv420p", "-an", *encoding, str(out)])
    return out
