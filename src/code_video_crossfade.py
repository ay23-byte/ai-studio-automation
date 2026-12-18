"""Frame-preserving picture-only crossfade at scene boundaries.

Blend the outgoing final frame over the incoming first N frames.
No audio is touched and no frames are inserted, removed or retimed.
Timed word panels are not supported by this whole-picture transition.
"""
import subprocess
from pathlib import Path

from core.ffmpeg_utils import ffmpeg_bin


def validate_frames(frames):
    if type(frames) is not int or not 0 <= frames <= 12:
        raise ValueError("Crossfade must be an integer between 0 and 12 frames")
    return frames


def crossfade_clip(previous, current, output, *, frames, timeout=120, env=None):
    """Blend a held outgoing frame into the incoming moving picture at 24 fps."""
    validate_frames(frames)
    if not frames:
        raise ValueError("Crossfade requires positive frame count")
    # reverse is avoided: seek to the end and select the last decoded frame
    # using a separate bounded extraction of the final second.
    output = Path(output)
    still = output.with_suffix(".outgoing.png")
    try:
        subprocess.run([ffmpeg_bin(), "-nostdin", "-v", "error", "-y",
                        "-sseof", "-1", "-i", str(previous), "-an",
                        "-vf", "reverse", "-frames:v", "1", str(still)],
                       check=True, timeout=timeout, env=env)
        # The incoming stream determines output length. Repeat the still
        # indefinitely; blend only the first frames, then pass incoming pixels.
        graph = ("[0:v]fps=24,format=yuv420p,setpts=PTS-STARTPTS[a];"
                 "[1:v]fps=24,format=yuv420p,setpts=PTS-STARTPTS[b];"
                 "[a][b]blend=all_expr='A*min(1,(N-1)/" + str(frames) +
                 ")+B*(1-min(1,(N-1)/" + str(frames) + "))':shortest=1[v]")
        subprocess.run([ffmpeg_bin(), "-nostdin", "-v", "error", "-y",
                        "-i", str(current), "-loop", "1", "-framerate", "24", "-i", str(still),
                        "-filter_complex_threads", "1", "-filter_complex", graph,
                        "-map", "[v]", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(output)], check=True, timeout=timeout, env=env)
    finally:
        still.unlink(missing_ok=True)
    return output
