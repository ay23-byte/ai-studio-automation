import hashlib, json, math, os, shutil, subprocess, tempfile
from pathlib import Path

from core import ffmpeg_utils
from core.render_join import reduce_segments, video_chain
from core.ffmpeg_utils import ffmpeg_bin  # honours FFMPEG_BINARY

W, H = 1920, 1080
FADE = 0.4
ENC = ["-c:v","libx264","-preset","medium","-crf","18","-profile:v","high",
       "-level","4.1","-pix_fmt","yuv420p","-r","30","-video_track_timescale","15360"]

def _enc():
    """Active encoder args; defaults identically to ENC unless VIDEO_ENCODER opts into Intel GPU."""
    return ffmpeg_utils.video_encoder_args(ENC, quality=19, fps=30)
TRANSITIONS = ["fade", "smoothleft", "fade", "circlecrop", "fade", "wipeleft"]
# Normalise full-range ("yuvj420p") stills/footage to broadcast range first.
RANGE = "scale=out_range=tv,format=yuv420p,"
# Keep documentary transitions restrained; reserve directional wipes for chapter changes.
TRANSITION_BY_TYPE = {
    "chart": "fade", "timeline": "fade", "document": "fade",
    "evidence": "fade", "interview": "smoothleft", "presenter": "fade",
    "map": "smoothleft", "archival": "fade", "ai_reconstruction": "fade",
}


def _transition_for(previous, current, index):
    prev_type = str(previous.get("visual_type") or "").lower()
    curr_type = str(current.get("visual_type") or "").lower()
    if previous.get("_chapter_index") != current.get("_chapter_index"):
        return "wipeleft"
    if curr_type in {"chart", "timeline", "document", "evidence"} or prev_type in {"chart", "timeline", "document", "evidence"}:
        return "fade"
    return TRANSITION_BY_TYPE.get(curr_type, TRANSITIONS[index % len(TRANSITIONS)])


def _pacing_duration(shot):
    """Bound individual B-roll beats to a documentary-friendly visual rhythm."""
    duration = max(float(shot.get("_dur", 8.0)), 0.1)
    kind = str(shot.get("visual_type") or "").lower()
    if kind in {"chart", "timeline", "document", "evidence", "map", "diagram"}:
        return min(max(duration, 4.0), 10.0)
    if kind in {"interview", "presenter"}:
        return min(max(duration, 5.0), 14.0)
    return min(max(duration, 3.5), 8.0)

def _video_motion_expressions(index):
    """Return deterministic, low-amplitude crop expressions for moving B-roll."""
    phase = (int(index) % 7) * 0.37
    x = f"(in_w-out_w)*(0.5+0.18*sin(t*0.12+{phase:.3f}))"
    y = f"(in_h-out_h)*(0.5+0.14*cos(t*0.10+{phase:.3f}))"
    return x, y


def _run(cmd): ffmpeg_utils.run(cmd)


def _audio_master_filter():
    """Build a bounded one-pass loudness master for the final documentary mix."""
    import os

    def setting(name, default, low, high):
        try:
            value = float(os.getenv(name, str(default)))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    target = setting("DOCUMENTARY_TARGET_LUFS", -14.0, -24.0, -8.0)
    peak = setting("DOCUMENTARY_TRUE_PEAK_DBFS", -1.6, -9.0, -0.1)
    lra = setting("DOCUMENTARY_TARGET_LRA", 9.0, 1.0, 20.0)
    return f"loudnorm=I={target}:TP={peak}:LRA={lra}"


def _wants_parallax(shot):
    edit = ((shot or {}).get("cinema_settings") or {}).get("edit") or []
    return any(row.get("framing") == "parallax" for row in edit)


def _parallax_seg(src, idx, dur, bd, out):
    """Render a marked still as a 2.5D depth move, then apply the documentary grade."""
    from core.parallax import render_depth_move
    from core.visual_consistency import color_grade_filter
    enc = _enc()
    raw = bd / f"lseg{idx}_depth.mp4"
    render_depth_move(src, dur, (W, H), raw, enc)
    _run([ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(raw),
          "-vf", f"{color_grade_filter()},format=yuv420p",
          "-an", "-t", f"{dur:.3f}", *enc, str(out)])
    return out


def _seg(src, idx, dur, is_image, bd, shot=None):
    out = bd / f"lseg{idx}.mp4"
    if is_image and _wants_parallax(shot):
        # The edit plan marks at most one still per chapter for this move.
        try:
            return _parallax_seg(src, idx, dur, bd, out)
        except Exception as exc:
            print(f"  parallax move for shot {idx + 1} failed ({type(exc).__name__}); using a reframed still.")
            out.unlink(missing_ok=True)
    if is_image:
        frames = max(int(dur*30),2)
        from core.cinematic_motion import still_motion_parameters
        z, x, y = still_motion_parameters((shot or {}).get("cinema_settings"), idx, frames)
        pos = f"x='{x}':y='{y}'"
        from core.visual_consistency import color_grade_filter
        grade = color_grade_filter()
        vf = (f"{RANGE}scale={W*2}:{H*2}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={W*2}:{H*2},zoompan=z='{z}':{pos}:d=1:s={W}x{H}:fps=30,"
              f"{grade},format=yuv420p")
        _run([ffmpeg_bin(),"-y","-loglevel","error","-loop","1","-framerate","30",
              "-t",f"{dur:.3f}","-i",str(src),"-vf",vf,"-an",*_enc(),str(out)])
    else:
        from core.visual_consistency import color_grade_filter
        from core.source_sanitizer import sanitize_clip
        # (§9.2/§9.7) Strip black leaders/tails before looping so stock
        # footage cannot inject a black scene into the programme.
        src = sanitize_clip(src, bd, name=f"lseg{idx}_clean", grade=0.05)
        grade = color_grade_filter()
        # Give moving B-roll a restrained, slow camera drift. The 6.7% overscan
        # prevents empty edges while the crop travels gently across the frame.
        from core.cinematic_motion import edited_clip_filter, video_crop_expressions
        settings = (shot or {}).get("cinema_settings") or {}
        if settings.get("edit"):
            framing = edited_clip_filter(settings["edit"], W, H)
        else:
            x_motion, y_motion = video_crop_expressions(settings, idx, dur, 128, 72)
            framing = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
                       f"crop={W}:{H},scale=2048:1152:flags=lanczos,"
                       f"crop={W}:{H}:x='{x_motion}':y='{y_motion}',fps=30,setsar=1")
        vf = f"{RANGE}{framing},{grade},format=yuv420p"
        _run([ffmpeg_bin(),"-y","-loglevel","error","-stream_loop","-1",
              "-i",str(src),"-t",f"{dur:.3f}","-vf",vf,"-an",*_enc(),str(out)])
    return out


def _paginate_credit_lines(raw_lines, width=100, lines_per_page=14):
    """Wrap and paginate the complete attribution register for readable end credits."""
    import textwrap

    if width < 20:
        raise ValueError("Credit line width must be at least 20 characters.")
    if lines_per_page < 1:
        raise ValueError("Credit lines per page must be at least one.")
    display_lines = []
    for line in raw_lines:
        clean = str(line or "").strip()
        if clean:
            display_lines.extend(textwrap.wrap(clean, width=width) or [""])
    return [display_lines[index:index + lines_per_page]
            for index in range(0, len(display_lines), lines_per_page)]


def _append_credits_card(video_path, credits_path):
    """Append paginated, readable source credits without holding one static slate."""

    credits_file = Path(credits_path)
    if not credits_file.is_file():
        return video_path
    raw_lines = [
        line.strip() for line in credits_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("DOCUMENTARY SOURCE CREDITS")
        and not line.strip().startswith("Human rights and context review")
    ]
    if not raw_lines:
        return video_path

    # The former implementation placed the entire 27 KB credits register on one
    # static screen. Its duration grew by 0.48 s for every wrapped line (162 s in
    # production), while most lines were outside the visible frame. Paginate it.
    pages = _paginate_credit_lines(raw_lines, width=100, lines_per_page=14)
    page_seconds = 3.75
    duration = max(6.0, len(pages) * page_seconds)

    def ass_time(seconds):
        centiseconds = int(round(seconds * 100))
        return f"{centiseconds // 360000}:{(centiseconds // 6000) % 60:02d}:{(centiseconds % 6000) / 100:05.2f}"

    ass_path = Path(video_path).parent / "source_credits.ass"
    events = []
    for index, page in enumerate(pages):
        page_start = index * page_seconds
        page_end = duration if index == len(pages) - 1 else (index + 1) * page_seconds
        heading = f"SOURCE CREDITS  /  {index + 1:02d} OF {len(pages):02d}"
        body = r"\N".join(
            line.replace("{", "(").replace("}", ")").replace("\\", "/")
            for line in page
        )
        events.append(
            f"Dialogue: 0,{ass_time(page_start)},{ass_time(page_end)},Heading,,0,0,0,,{heading}"
        )
        events.append(
            f"Dialogue: 0,{ass_time(page_start)},{ass_time(page_end)},Credit,,0,0,0,,{body}"
        )
    ass_content = "\n".join([
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920",
        "PlayResY: 1080", "WrapStyle: 2", "", "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding",
        "Style: Heading,Noto Sans,42,&H00D6C39A,&H000000FF,&H0010151D,&H0010151D,1,0,0,0,100,100,0,0,1,0,0,8,110,110,48,1",
        "Style: Credit,Noto Sans,24,&H00F2F2F2,&H000000FF,&H0010151D,&H0010151D,0,0,0,0,100,100,0,0,1,0,0,7,120,120,125,1",
        "", "[Events]",
        "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text",
        *events, "",
    ])
    ass_path.write_text(ass_content, encoding="utf-8")
    temp_out = Path(video_path).with_name(Path(video_path).stem + "_with_credits.mp4")
    args = [
        ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(video_path),
        "-f", "lavfi", "-i", f"gradients=s=480x270:r=30:c0=0x0b1421:c1=0x25516a:x0=60:y0=135:x1=420:y1=135:speed=0.025:seed=7:d={duration:.2f}",
        "-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate=48000:d={duration:.2f}",
        "-filter_complex",
        f"[1:v]scale=1920:1080,setsar=1,{ffmpeg_utils.subtitles_filter(ass_path)},format=yuv420p,setpts=PTS-STARTPTS[cv];"
        "[0:v]setpts=PTS-STARTPTS[v0];[0:a]aresample=48000,asetpts=PTS-STARTPTS[a0];"
        "[2:a]asetpts=PTS-STARTPTS[ca];[v0][a0][cv][ca]concat=n=2:v=1:a=1[v][a]",
        "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium",
        "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac",
        "-b:a", "256k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
        str(temp_out),
    ]
    try:
        _run(args)
        if temp_out.is_file() and temp_out.stat().st_size > 100_000:
            temp_out.replace(video_path)
    finally:
        temp_out.unlink(missing_ok=True)
        ass_path.unlink(missing_ok=True)
    return video_path

def _segment_key(src, idx, dur, is_image, shot, identity):
    """Fingerprint the bytes and settings that determine a cached segment."""
    from core.review_contract import sha256_file
    from core.visual_consistency import color_grade_filter
    from core import cinematic_motion, parallax

    executable = shutil.which(ffmpeg_bin())
    binary = None
    if executable:
        # Do not memoise by size or timestamp: a same-size replacement on a
        # coarse-timestamp filesystem must invalidate an otherwise valid cache.
        binary = sha256_file(Path(executable).resolve())
    payload = {
        "schema": 2, "source": identity, "index": idx, "duration": float(dur),
        "image": bool(is_image), "settings": (shot or {}).get("cinema_settings") or {},
        "grade": color_grade_filter(), "width": W, "height": H, "encoding": _enc(),
        "renderer_sha256": sha256_file(__file__),
        "motion_sha256": sha256_file(cinematic_motion.__file__),
        "parallax_sha256": sha256_file(parallax.__file__), "ffmpeg_sha256": binary,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str, allow_nan=False).encode("utf-8")).hexdigest()


def _cached_seg(src, idx, dur, is_image, bd, shot=None, reuse=False):
    """Reuse only a hash-verified segment from the identical media and settings.

    Old size/mtime-only keys and changed segment bytes are rendered again. Hashes
    detect changes, not an attacker who can rewrite both the key and the files.
    """
    from core.review_contract import sha256_file, write_json
    from core.visual_integrity import snapshot_visual, verify_visual

    out = bd / f"lseg{idx}.mp4"
    key_path = bd / f"lseg{idx}.key"
    identity = snapshot_visual(src)
    key = _segment_key(src, idx, dur, is_image, shot, identity)
    if reuse and not out.is_symlink() and out.is_file() and out.stat().st_size > 0 \
            and not key_path.is_symlink() and key_path.is_file():
        try:
            record = json.loads(key_path.read_text(encoding="utf-8"))
            if (isinstance(record, dict) and record.get("schema") == 2 and record.get("key") == key
                    and record.get("segment_sha256") == sha256_file(out)):
                verify_visual(src, identity, label=f"Documentary segment {idx + 1}")
                if _segment_key(src, idx, dur, is_image, shot, identity) != key:
                    raise ValueError("Documentary segment renderer changed during cache verification.")
                return out
        except (OSError, ValueError, TypeError):
            pass
    key_path.unlink(missing_ok=True)
    if out.is_symlink():
        out.unlink()
    result = _seg(src, idx, dur, is_image, bd, shot)
    verify_visual(src, identity, label=f"Documentary segment {idx + 1}")
    if _segment_key(src, idx, dur, is_image, shot, identity) != key:
        raise ValueError(f"Documentary segment {idx + 1} renderer or settings changed during encoding.")
    if Path(result) != out or not out.is_file() or out.is_symlink() or out.stat().st_size == 0:
        raise RuntimeError(f"Documentary segment {idx + 1} is missing or invalid.")
    write_json(key_path, {"schema": 2, "key": key, "segment_sha256": sha256_file(out)})
    return result


def render(sections, voice, ass, total, out, music=None, music_vol=0.10, credits_path=None,
           work_dir=None):
    """Render a documentary.

    Intermediate segments go to ``work_dir`` (a private temporary directory by
    default). When the caller supplies a persistent ``work_dir``, segments
    already rendered by an interrupted attempt are reused, so a crash near the
    end of a long render no longer repeats hours of encoding. The final MP4 is
    moved into place only after a complete, successful render.
    """
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    owns_work_dir = work_dir is None
    bd = Path(tempfile.mkdtemp(prefix=f".{out.stem}_work_", dir=str(out.parent))) if owns_work_dir \
        else Path(work_dir)
    bd.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f".{out.stem}.partial{out.suffix or '.mp4'}")
    try:
        _render(sections, voice, ass, total, partial, bd, music, music_vol, credits_path,
                reuse=not owns_work_dir)
        if not partial.is_file() or partial.stat().st_size == 0:
            raise RuntimeError("FFmpeg finished without producing a documentary video.")
        os.replace(partial, out)
    finally:
        partial.unlink(missing_ok=True)
        if owns_work_dir and os.getenv("KEEP_RENDER_WORK", "").strip().lower() not in {"1", "true", "yes"}:
            shutil.rmtree(bd, ignore_errors=True)
    return out


def _create_original_ambient_bed(path, duration, topic=""):
    """Compatibility wrapper for the shared original documentary music generator."""
    from core.audio_production import create_original_music_bed
    generated, _ = create_original_music_bed(path, duration, topic, "documentary")
    return generated


def _render(sections, voice, ass, total, out, bd, music, music_vol, credits_path, reuse=False):
    from core.audio_production import (
        fade_after_narration, narration_cleanup_filter, music_profile, write_audio_production_report,
    )
    from core.documentary_audio_engine import chapter_music_cue_plan, create_chapter_music_bed
    T = total + 1.5
    topic = " ".join(str(section.get("title") or section.get("narration") or "") for section in sections)
    profile = music_profile(topic, "documentary")
    music_source = "caller_supplied"
    if not music or not Path(music).is_file():
        music, chapter_music_cues = create_chapter_music_bed(
            sections, bd / "chapter_aware_documentary_music.wav", T
        )
        music_source = "original_generated_chapter_aware"
    else:
        chapter_music_cues = chapter_music_cue_plan(sections, T)
    write_audio_production_report(
        Path(out).parent, profile, music_source,
        mix_settings={
            "music_base_gain_linear": float(music_vol),
            "music_base_gain_db": round(20.0 * math.log10(max(float(music_vol), 1e-6)), 2),
            "music_base_gain_reference": "relative to the loudness-normalized music stem",
            "dialogue_priority_method": "sidechain compression keyed from narration",
            "dialogue_music_separation_verified": False,
            "dialogue_music_separation_note": "The music stem is attenuated and sidechain-ducked; final dialogue/music separation still requires listening review.",
            "chapter_music_cues": chapter_music_cues,
            "chapter_music_cues_applied": music_source == "original_generated_chapter_aware",
            "music_arrangement": (
                "chapter-specific original instrumental cues with timed boundary fades"
                if music_source == "original_generated_chapter_aware"
                else "caller-supplied continuous music bed; chapter cue plan is editorial metadata only"
            ),
        },
    )
    from core.audio_quality import inspect_narration, assert_narration_screening
    narration_report = inspect_narration(voice, Path(out).parent)
    assert_narration_screening(narration_report)
    sfx_cues = [(float(cue["at"]), cue["sound"]) for sec in sections
                for cue in sec.get("sfx") or []]
    valid = []
    for i, sec in enumerate(sections):
        m = sec.get("_media",{}); src = Path(m.get("path","")) if m.get("path") else None
        if src and src.exists():
            d = sec.get("_dur",10.0)+FADE
            valid.append((i, _cached_seg(src, i, d, m.get("type")=="image", bd, sec, reuse=reuse),
                          sec.get("_dur",10.0), sec))
    if not valid: raise RuntimeError("No visual segments")
    transitions = [_transition_for(valid[k][3], valid[k+1][3], k) for k in range(len(valid)-1)]
    from core.tracked_edit import prepare
    transitions, overlay = prepare([v[1] for v in valid], [v[2] for v in valid], [v[3] for v in valid], transitions, bd, W, H)
    from core.chapter_recovery import join
    parts, joined_durations, transitions = join(valid, transitions, FADE, bd)
    # Match the post-narration audio tail with a visual fade before the credits.
    exit_fade = (f",tpad=stop_mode=clone:stop_duration=1.5,fade=t=out:st={total:.3f}:d=1.5"
                 if credits_path and Path(credits_path).is_file() else "")
    filt = video_chain(joined_durations, transitions, FADE, "vjoin") \
        + f";[vjoin]{overlay}{ffmpeg_utils.subtitles_filter(ass)}{exit_fade}[vout];"
    inputs = []
    for p2 in parts: inputs += ["-i",str(p2)]
    inputs += ["-i",str(voice)]
    valid = parts
    n = len(valid); norm = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    afilt = [f"[{n}:a]{narration_cleanup_filter()},{norm},apad=whole_dur={T:.3f}[va]"]
    mix_in = ["[va]"]; idx = n+1
    music_added = False
    if not music or not Path(music).is_file():
        music = _create_original_ambient_bed(bd / "original_ambient_bed.wav", T)
    if music and Path(music).exists():
        inputs += ["-stream_loop","-1","-t",f"{T+1:.2f}","-i",str(music)]
        afilt[0] = f"[{n}:a]{narration_cleanup_filter()},{norm},apad=whole_dur={T:.3f}[va0];[va0]asplit=2[va][key]"
        afilt.append(f"[{idx}:a]{norm},loudnorm=I=-14:TP=-2:LRA=7,aresample=48000,"
                     f"highpass=f=100,lowpass=f=10000,volume={music_vol},afade=t=in:st=0:d=1.5[mu]")
        afilt.append("[mu][key]"
                     "sidechaincompress=threshold=0.03:ratio=5:attack=15:release=600:makeup=1[duck]")
        mix_in = ["[va]","[duck]"]; music_added = True
    if sfx_cues:
        # Sounds the edit plan named (chapter impacts, map ticks, paper, risers).
        # One synthesised track carries them all; no cues, no extra input.
        from core.sound_effects import write_track
        inputs += ["-i", str(write_track(sfx_cues, T, bd / "sound_effects.wav"))]
        # Keep effects out of the vocal presence band and duck them
        # independently from the ambient bed while the narrator speaks.
        afilt.append("[va]asplit=2[dialogue][fxkey]")
        mix_in[0] = "[dialogue]"
        afilt.append(f"[{idx + (1 if music_added else 0)}:a]{norm},highpass=f=55,equalizer=f=2700:t=q:w=1:g=-3,"
                     f"volume=0.8[fxbed]")
        afilt.append("[fxbed][fxkey]sidechaincompress=threshold=0.04:ratio=4:attack=8:release=240[sfx]")
        mix_in.append("[sfx]")
    fade = fade_after_narration(total, T)
    afilt.append("".join(mix_in)+f"amix=inputs={len(mix_in)}:duration=first:dropout_transition=0:"
                 f"normalize=0,alimiter=limit=0.95,{fade},{_audio_master_filter()}[aout]")
    filt += ";".join(afilt)
    _run([ffmpeg_bin(),"-y","-loglevel","error",*inputs,"-filter_complex",filt,
          "-map","[vout]","-map","[aout]","-t",f"{T:.3f}",*_enc(),
          "-c:a","aac","-b:a","256k","-ar","48000","-ac","2","-movflags","+faststart",str(out)])
    if credits_path:
        _append_credits_card(out, credits_path)
    return out
