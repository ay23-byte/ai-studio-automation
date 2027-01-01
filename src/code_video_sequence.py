"""Opt-in code video sequence assembly; never uploads or calls AI providers."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from core.code_video_v3 import render, validate
from core.ffmpeg_utils import ffmpeg_bin, probe_streams

def plan(scenes, duration, fps=24):
    """Allocate exact frame counts by scene weights, without cumulative drift."""
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= 1800:
        raise ValueError("Invalid scene count")
    if not math.isfinite(duration) or not 1 <= duration <= 1800:
        raise ValueError("Invalid narration duration")
    for scene in scenes:
        validate(scene)
    total = round(duration * fps)
    weights = [s["seconds"] for s in scenes]
    cumulative = 0
    previous = 0
    result = []
    for scene, weight in zip(scenes, weights):
        cumulative += weight
        end = round(total * cumulative / sum(weights))
        count = end - previous
        if not fps <= count <= 60 * fps:
            raise ValueError("Split or combine scenes to fit 1–60 second limits")
        result.append(dict(scene, seconds=count / fps))
        previous = end
    return result

def _valid_clip(path, seconds, vertical, audio=False):
    try:
        info = probe_streams(path)
        return (info["has_video"] and info["has_audio"] == audio
                and (info["width"], info["height"]) == ((1080,1920) if vertical else (1920,1080))
                and abs(info["duration_seconds"] - seconds) <= .12
                and info["video_codec"] == "h264")
    except (OSError, ValueError, subprocess.SubprocessError):
        return False

def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cache_receipt(clip):
    return Path(str(clip) + ".receipt.json")


def _cache_trusted(clip, seconds, vertical):
    """Never trust MP4 metadata alone: verify the immutable cache receipt."""
    if not _valid_clip(clip, seconds, vertical):
        return False
    receipt = _cache_receipt(clip)
    try:
        if not receipt.is_file() or receipt.stat().st_size > 1024:
            return False
        record = json.loads(receipt.read_text(encoding="utf-8"))
        return (type(record) is dict and record.get("schema") == 1
                and record.get("bytes") == clip.stat().st_size
                and record.get("sha256") == _sha256_file(clip))
    except (OSError, ValueError, TypeError):
        return False


def _seal_cache(clip):
    receipt = _cache_receipt(clip)
    record = {"schema": 1, "bytes": clip.stat().st_size,
              "sha256": _sha256_file(clip)}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                     dir=receipt.parent, prefix=".cache-receipt-",
                                     suffix=".json", delete=False) as output:
        staged = Path(output.name)
        try:
            json.dump(record, output, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    os.replace(staged, receipt)


def _assembly_timeout(duration):
    """Bound final encoding while allowing slower-than-realtime long films."""
    if not math.isfinite(duration) or not 1 <= duration <= 1800:
        raise ValueError("Invalid assembly duration")
    # 4x realtime + 120s headroom, bounded to avoid runaway jobs.
    return min(5400, max(600, math.ceil(duration * 4 + 120)))


def prune_scene_cache(cache_dir, *, max_bytes=5 * 1024**3, max_age_days=14, keep=None, dry_run=False):
    """Evict stale/orphaned scene-cache files. Never delete paths in `keep`.

    Safety rules:
    - only operates inside cache_dir
    - only touches known cache patterns (*.mp4, *.mp4.receipt.json, .cache-receipt-*.json)
    - never deletes any path in keep (resolved)
    - keeps a receipt when its mp4 is kept, and keeps an mp4 when its receipt is kept
    - removes stale temp receipt files older than 1 hour
    """
    cache_dir = Path(cache_dir)
    if not cache_dir.is_dir():
        return {"deleted": 0, "freed_bytes": 0, "kept": 0}
    keep_resolved = set()
    for p in (keep or []):
        p = Path(p).resolve()
        keep_resolved.add(p)
        # keep paired receipt/mp4 together
        if p.name.endswith(".mp4.receipt.json"):
            keep_resolved.add(Path(str(p)[:-len(".receipt.json")]).resolve())
        elif p.name.endswith(".mp4"):
            keep_resolved.add(Path(str(p) + ".receipt.json").resolve())
    now = __import__("time").time()
    max_age_seconds = max_age_days * 86400 if max_age_days is not None else None
    entries = []
    for p in cache_dir.iterdir():
        if not p.is_file():
            continue
        name = p.name
        is_cache = name.endswith(".mp4") or name.endswith(".mp4.receipt.json")
        is_temp = name.startswith(".cache-receipt-") and name.endswith(".json")
        if not (is_cache or is_temp):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        entries.append({"path": p, "mtime": st.st_mtime, "size": st.st_size, "is_temp": is_temp})
    deleted = 0
    freed = 0
    kept = 0
    remaining = []
    # First pass: remove stale temp files and age-expired entries (unless kept).
    for e in entries:
        p = e["path"]
        rp = p.resolve()
        if rp in keep_resolved:
            kept += 1
            remaining.append(e)
            continue
        age = now - e["mtime"]
        if e["is_temp"] and age > 3600:
            try:
                if not dry_run:
                    p.unlink()
                deleted += 1
                freed += e["size"]
            except OSError:
                remaining.append(e)
            continue
        if max_age_seconds is not None and age > max_age_seconds:
            try:
                if not dry_run:
                    p.unlink()
                deleted += 1
                freed += e["size"]
            except OSError:
                remaining.append(e)
            continue
        remaining.append(e)
    # Second pass: enforce max_bytes by evicting oldest non-kept first.
    if max_bytes is not None:
        total = sum(e["size"] for e in remaining)
        for e in sorted(remaining, key=lambda x: x["mtime"]):
            if total <= max_bytes:
                break
            rp = e["path"].resolve()
            if rp in keep_resolved:
                continue
            try:
                if not dry_run:
                    e["path"].unlink()
                deleted += 1
                freed += e["size"]
                total -= e["size"]
            except OSError:
                pass
    return {"deleted": deleted, "freed_bytes": freed, "kept": kept}


def _preflight_disk_space(path, *, min_free_gb=None):
    import shutil as _shutil
    if min_free_gb is None:
        raw = os.environ.get("STUDIO_MIN_FREE_GB", "2").strip() or "2"
        min_free_gb = float(raw)
    if min_free_gb <= 0:
        return None
    probe = Path(path)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = _shutil.disk_usage(str(probe))
    free_gb = usage.free / (1024 ** 3)
    if free_gb < min_free_gb:
        raise RuntimeError(
            f"Insufficient disk space: {free_gb:.1f} GB free at {probe}; need >= {min_free_gb:g} GB")
    return free_gb


def _write_assemble_failure_report(output, exc, *, stage="assemble", scene_index=None, cache_dir=None):
    """Persist structured failure diagnostics (mission §4.6) without secrets."""
    report = {
        "status": "FAILED",
        "stage": stage,
        "scene_index": scene_index,
        "error_type": type(exc).__name__,
        "error_category": (
            "timeout" if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) else
            "dependency" if isinstance(exc, (FileNotFoundError, ImportError, ModuleNotFoundError)) else
            "validation" if isinstance(exc, (ValueError,)) else
            "runtime"
        ),
        "recoverable": isinstance(exc, (OSError, subprocess.SubprocessError, RuntimeError, TimeoutError)),
        "retry_count": 0,
        "last_valid_checkpoint": None,
        "suggested_action": "Inspect logs and retry; verify ffmpeg/dependencies/disk space and rerun from cache.",
        "cache_dir": str(cache_dir) if cache_dir else None,
    }
    # Discover last valid checkpoint from cache if possible.
    try:
        if cache_dir:
            cache_path = Path(cache_dir)
            if cache_path.is_dir():
                receipts = sorted(cache_path.glob("*.mp4.receipt.json"))
                report["last_valid_checkpoint"] = receipts[-1].name if receipts else None
                report["cached_clip_count"] = len(list(cache_path.glob("*.mp4")))
    except Exception:
        pass
    try:
        out = Path(output)
        report_path = out.with_name(out.stem + ".failure.json")
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        report["report_path"] = str(report_path)
    except Exception:
        pass
    return report


def assemble(scenes, narration, output, cache, *, vertical=False, scientific=False, svg=False, routed=False, cues=None, scene_words=None, crossfade_frames=0):
    try:
        return _assemble_impl(scenes, narration, output, cache, vertical=vertical, scientific=scientific, svg=svg, routed=routed, cues=cues, scene_words=scene_words, crossfade_frames=crossfade_frames)
    except Exception as exc:
        _write_assemble_failure_report(output, exc, cache_dir=cache)
        raise


def _remotion_cache_identity():
    """Separate opt-in motion clips from SVG and invalidate changed templates."""
    from src import code_video_remotion
    project = code_video_remotion.PROJECT
    files = [Path(code_video_remotion.__file__), project / "index.jsx",
             project / "package.json"]
    lock = project / "package-lock.json"
    if lock.is_file():
        files.append(lock)
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\\0")
        digest.update(bytes.fromhex(_sha256_file(path)))
    return ":remotion:" + digest.hexdigest()


def _scene_cache_key(version, scene, *, vertical, scientific, svg, routed):
    """Render-identity key shared by cache lookup and opt-in pruning.

    The prune keep-set must derive keys with the exact same inputs as the
    in-loop lookup, or pruning would delete freshly rendered clips.
    """
    return hashlib.sha256(json.dumps(
        [version, vertical, scientific, svg, routed, scene],
        sort_keys=True).encode()).hexdigest()


def _assemble_impl(scenes, narration, output, cache, *, vertical=False, scientific=False, svg=False, routed=False, cues=None, scene_words=None, crossfade_frames=0):
    from src.code_video_crossfade import validate_frames
    validate_frames(crossfade_frames)
    if crossfade_frames and scene_words is not None:
        raise ValueError("Whole-picture crossfade cannot overlap timed word panels")
    narration, output, cache = map(Path, (narration, output, cache))
    audio = probe_streams(narration)
    if not audio["has_audio"]:
        raise ValueError("Narration has no audio")
    duration = audio["duration_seconds"]
    if cues is None:
        planned = plan(scenes, duration)
    else:
        from src.code_video_timing import plan_cues
        planned = plan_cues(scenes, duration, cues)
    cache.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    _preflight_disk_space(output.parent)
    # Include renderer source so a renderer change invalidates old clips.
    import core.code_video_v3 as renderer
    from src import code_video_isolation
    version = hashlib.sha256(Path(renderer.__file__).read_bytes()
                             + Path(code_video_isolation.__file__).read_bytes()).hexdigest()
    if scientific:
        from src import code_video_scientific as backend
        from core import animation_integration
        version += hashlib.sha256(Path(backend.__file__).read_bytes() + Path(animation_integration.__file__).read_bytes()).hexdigest()
    if svg:
        from src import code_video_svg, code_video_svg_render
        version += hashlib.sha256(Path(code_video_svg.__file__).read_bytes() + Path(code_video_svg_render.__file__).read_bytes()).hexdigest()
    if routed:
        from src import code_video_router, code_video_manim, code_video_blender, code_video_svg, code_video_svg_render
        version += hashlib.sha256(b''.join(Path(m.__file__).read_bytes() for m in (code_video_router,code_video_manim,code_video_blender,code_video_svg,code_video_svg_render))).hexdigest()
    policy = code_video_router.motion_policy() if routed else None
    if policy is not None:
        version += ":motion-policy:" + json.dumps(policy)
        if policy[1]:
            version += _remotion_cache_identity()
    if scene_words is not None:
        if cues is None or not routed or not isinstance(scene_words, list) or len(scene_words) != len(planned):
            raise ValueError("Word animations require routed scenes and explicit cue groups")
        from src.code_video_remotion import composition_props
        from src.narration_visual_events import declared_label_events
        scene_events = []
        for scene, words in zip(planned, scene_words):
            if code_video_router.select_motion(scene, policy=policy)[0] != "remotion":
                raise ValueError("Word animations require Remotion for every scene")
            if words is None:
                raise ValueError("Missing scene word timings")
            # Fail fast on declarative narration->element events; a label the
            # scene's narration never speaks declares no event (honest).
            scene_events.append(declared_label_events(
                scene, " ".join(str(row["text"]) for row in words)))
            composition_props(scene, vertical, words=words,
                              sync_events=scene_events[-1] or None)
    def cache_key(index, scene):
        identity = version
        if scene_words is not None:
            identity += ":words:" + hashlib.sha256(json.dumps(scene_words[index], sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        return _scene_cache_key(identity, scene, vertical=vertical, scientific=scientific, svg=svg, routed=routed)
    env = {k: os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR") if k in os.environ}
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        work = Path(work)
        entries = []
        previous = None
        for index, scene in enumerate(planned):
            key = cache_key(index, scene)
            clip = cache / (key + ".mp4")
            if not _cache_trusted(clip, scene["seconds"], vertical):
                def produce(target):
                    rendered = None
                    if scene_words is not None:
                        from src.code_video_remotion import render_remotion
                        rendered = render_remotion(scene, target, vertical=vertical,
                                                   words=scene_words[index],
                                                   sync_events=scene_events[index] or None)
                    elif routed:
                        rendered = code_video_router.render_routed(scene, target, vertical=vertical, policy=policy)
                    if rendered is None and scientific:
                        rendered = backend.render_scientific(scene["title"], target,
                            seconds=scene["seconds"], vertical=vertical)
                    if rendered is None and svg and scene["kind"] in ("bars","timeline"):
                        rendered = code_video_svg_render.render_svg(scene, target, vertical=vertical)
                    if rendered is None:
                        from src.code_video_isolation import run_native
                        run_native(scene, target, vertical=vertical)
                    if not _valid_clip(target, scene["seconds"], vertical):
                        raise RuntimeError("Scene failed media validation")
                from src.code_video_recovery import recover_clip
                recover_clip(clip, produce, lambda p: _valid_clip(p, scene["seconds"], vertical), index=index)
                _seal_cache(clip)
                if not _cache_trusted(clip, scene["seconds"], vertical):
                    raise RuntimeError("Scene cache seal failed integrity verification")
            # Safe generated relative names avoid concat-list injection.
            local = work / f"scene-{index:04d}.mp4"
            import shutil
            shutil.copyfile(clip, local)
            if crossfade_frames and previous is not None:
                from src.code_video_crossfade import crossfade_clip
                blended = work / f"blend-{index:04d}.mp4"
                crossfade_clip(previous, local, blended, frames=crossfade_frames,
                               timeout=_assembly_timeout(scene["seconds"]), env=env)
                if not _valid_clip(blended, scene["seconds"], vertical):
                    raise RuntimeError("Crossfade clip failed media validation")
                entries.append(f"file '{blended.name}'")
            else:
                entries.append(f"file '{local.name}'")
            previous = local
        listing = work / "clips.txt"
        listing.write_text("\n".join(entries)+"\n",encoding="utf-8")
        target = work / "final.mp4"
        subprocess.run([ffmpeg_bin(),"-nostdin","-v","error","-f","concat","-safe","1",
                        "-i",str(listing),"-i",str(narration),"-map","0:v:0","-map","1:a:0",
                        "-c:v","libx264","-pix_fmt","yuv420p","-r","24","-c:a","aac","-shortest","-movflags","+faststart",str(target)],
                       check=True,timeout=_assembly_timeout(duration),env=env)
        if not _valid_clip(target,duration,vertical,audio=True):
            raise RuntimeError("Final sequence failed media validation")
        # ffprobe validates the container header, not the complete video/audio
        # payload. Decode all streams before replacing an accepted output.
        from core.review_contract import decode_check
        decoded = decode_check(target, duration_seconds=duration)
        if decoded.get("decoded") is not True:
            raise RuntimeError("Final sequence failed full audio/video decode")
        os.replace(target,output)
    # Opt-in post-run cache maintenance (off by default). Never fails the render.
    if os.environ.get("STUDIO_SCENE_CACHE_AUTO_PRUNE", "").strip() == "1":
        try:
            keep = set()
            # Keys are derived from `planned` (the re-timed scenes actually
            # rendered), never the input scenes, using the shared key helper.
            for index, s in enumerate(planned):
                key = cache_key(index, s)
                keep.add((cache / f"{key}.mp4").resolve())
                keep.add((cache / f"{key}.mp4.receipt.json").resolve())
            prune_scene_cache(cache, keep=keep)
        except Exception:
            pass
    return output
