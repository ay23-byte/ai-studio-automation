"""Resume independent documentary picture chapters, never cached audio or overlays."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import tempfile

from core import ffmpeg_utils, render_join
from core.review_contract import sha256_file, write_json


def _identity(paths, durations, transitions, fade):
    binary = shutil.which(ffmpeg_utils.ffmpeg_bin())
    data = [sha256_file(p) for p in paths], durations, transitions, fade, render_join.INTERMEDIATE_ENC, (
        render_join.batch_size(), ffmpeg_utils.xfade_supported(), sha256_file(render_join.__file__),
        sha256_file(__file__), sha256_file(Path(binary).resolve()) if binary else None)
    return hashlib.sha256(json.dumps(data, allow_nan=False).encode()).hexdigest()


def _chapter(paths, durations, transitions, fade, root):
    key = _identity(paths, durations, transitions, fade)
    out = root / (key + ".mp4")
    meta = out.with_suffix(".json")
    if not out.is_symlink() and not meta.is_symlink() and out.is_file() and meta.is_file():
        try:
            record = json.loads(meta.read_text(encoding="utf-8"))
            if (isinstance(record, dict) and record.get("key") == key
                    and record.get("sha256") == sha256_file(out) and out.stat().st_size):
                return out, True
        except (ValueError, OSError):
            pass
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        parts, seconds, effects = render_join.reduce_segments(paths, durations, transitions, fade, tmp)
        candidate = Path(tmp) / "chapter.mp4"
        if len(parts) == 1:
            shutil.copyfile(parts[0], candidate)
        else:
            inputs = [arg for part in parts for arg in ("-i", str(part))]
            ffmpeg_utils.run([ffmpeg_utils.ffmpeg_bin(), "-y", "-v", "error", *inputs,
                              "-filter_complex", render_join.video_chain(seconds, effects, fade),
                              "-map", "[vjoin]", "-an", "-t", f"{sum(seconds)+fade:.3f}",
                              *render_join.INTERMEDIATE_ENC, str(candidate)])
        probe = ffmpeg_utils.probe_streams(candidate)
        if not probe["has_video"] or abs(probe["duration_seconds"] - sum(durations) - fade) > .1:
            raise ValueError("Unexpected chapter duration or missing video")
        if _identity(paths, durations, transitions, fade) != key:
            raise ValueError("Chapter inputs changed during render")
        digest = sha256_file(candidate)
        candidate.replace(out)
        write_json(meta, {"key": key, "sha256": digest})
    return out, False


def join(valid, transitions, fade, work):
    """Keep each boundary transition for the final pass, preserving the overlap."""
    if len(transitions) != len(valid) - 1:
        raise ValueError("Missing chapter transitions")
    starts = [0] + [i for i in range(1, len(valid))
                    if valid[i][3].get("_chapter_index") != valid[i-1][3].get("_chapter_index")]
    if len(starts) == 1:
        return render_join.reduce_segments([v[1] for v in valid], [v[2] for v in valid],
                                           transitions, fade, work)
    root = Path(os.getenv("STUDIO_CHAPTER_CACHE") or work / "chapters")
    root.mkdir(parents=True, exist_ok=True)
    parts, durations, boundaries, rows = [], [], [], []
    for start, end in zip(starts, starts[1:] + [len(valid)]):
        paths = [v[1] for v in valid[start:end]]
        lengths = [v[2] for v in valid[start:end]]
        path, reused = _chapter(paths, lengths, transitions[start:end-1], fade, root)
        parts.append(path)
        durations.append(sum(lengths))
        if end < len(valid):
            boundaries.append(transitions[end-1])
        rows.append({"chapter": valid[start][3].get("_chapter_index"), "key": path.stem,
                     "reused": reused, "seconds": sum(lengths)})
        write_json(work / "chapter_progress.json", {"planned": len(starts), "completed": rows})
    return render_join.reduce_segments(parts, durations, boundaries, fade, work, prefix="chapters")
