import os, shutil, subprocess, random, tempfile
from pathlib import Path

from core import ffmpeg_utils
from core.render_join import reduce_segments, video_chain
from core.ffmpeg_utils import PROBE_TIMEOUT, ffmpeg_bin, ffprobe_bin

W, H = 1080, 1920
FADE = 0.3
ENC = ["-c:v","libx264","-preset","fast","-crf","19","-profile:v","high",
       "-level","4.0","-pix_fmt","yuv420p","-r","30","-video_track_timescale","15360"]

def _enc():
    """Active encoder args; defaults identically to ENC unless VIDEO_ENCODER opts into Intel GPU."""
    return ffmpeg_utils.video_encoder_args(ENC, quality=20, fps=30)
TRANSITIONS = ["fade","smoothleft","fade","smoothright"]
# JPEG stills and some phone footage are full-range ("yuvj420p"). Convert to
# broadcast range up front so the export is standard yuv420p everywhere.
RANGE = "scale=out_range=tv,format=yuv420p,"

def _run(cmd): ffmpeg_utils.run(cmd)


def shorts_audio_master_filter():
    """Normalize the final narration/music/SFX mix to a consistent Shorts level."""
    return "loudnorm=I=-14:TP=-1.5:LRA=9"

def _img_size(p):
    out = subprocess.check_output([ffprobe_bin(),"-v","error","-select_streams","v:0",
        "-show_entries","stream=width,height","-of","csv=p=0",str(p)],
        stderr=subprocess.DEVNULL, timeout=PROBE_TIMEOUT).decode().strip().split(",")
    return int(out[0]), int(out[1])

def _whoosh(path):
    _run([ffmpeg_bin(),"-y","-loglevel","error","-f","lavfi",
          "-i","anoisesrc=d=0.7:c=pink:r=44100:a=0.7",
          "-af","highpass=f=250,lowpass=f=3500,afade=t=in:st=0:d=0.3,afade=t=out:st=0.3:d=0.4",
          "-ac","2",str(path)])

def _wants_parallax(settings):
    return any(row.get("framing") == "parallax" for row in (settings or {}).get("edit") or [])


def _parallax_seg(src, idx, dur, bd, out, size, grade=""):
    """Render a marked still as a depth move, then apply this editor's finish."""
    from core.parallax import render_depth_move
    enc = _enc()
    raw = bd / f"seg{idx}_depth.mp4"
    render_depth_move(src, dur, size, raw, enc)
    vf = ((grade + ",") if grade else "") + "format=yuv420p"
    _run([ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(raw), "-vf", vf,
          "-an", "-t", f"{dur:.3f}", *enc, str(out)])
    return out


def _img_seg(src, idx, dur, bd, settings=None):
    out = bd / f"seg{idx}.mp4"
    # A marked piece means the whole still is rendered as a 2.5D depth move.
    # It is expensive, so the edit plan marks at most one still per film.
    if _wants_parallax(settings):
        try:
            return _parallax_seg(src, idx, dur, bd, out, (W, H),
                                 "scale=out_range=tv,eq=brightness=-0.03:saturation=1.05,vignette=PI/7")
        except Exception as exc:
            print(f"  parallax move for still {idx + 1} failed ({type(exc).__name__}); using a reframed still.")
            out.unlink(missing_ok=True)
    w, h = _img_size(src)
    frames = max(int(dur*30), 2)
    from core.cinematic_motion import still_motion_parameters
    z, x, y = still_motion_parameters(settings, idx, frames)
    pos = f"x='{x}':y='{y}'"
    base = [ffmpeg_bin(),"-y","-loglevel","error","-loop","1","-framerate","30","-t",f"{dur:.3f}","-i",str(src)]
    from core.explainer_cards import is_card
    if h/max(w, 1) >= 1.5 and is_card(src):
        # Slow eased zooms on a flat card quantize to the same pixels near
        # the end. Track continuously inside the card's 9% text margins.
        progress = f"min(1,t/{max(float(dur), 0.1):.4f})"
        if idx % 2:
            progress = f"(1-{progress})"
        vf = (f"{RANGE}scale={W+90}:{H+160}:flags=lanczos,"
              f"crop={W}:{H}:x='90*{progress}':y='160*{progress}':exact=1,"
              "setsar=1,format=yuv420p")
        _run(base + ["-vf", vf, "-an", *_enc(), str(out)])
    elif h/max(w,1) >= 1.5:
        vf = (f"{RANGE}scale=2160:3840:force_original_aspect_ratio=increase:flags=lanczos,crop=2160:3840,"
              f"zoompan=z='{z}':{pos}:d=1:s={W}x{H}:fps=30,"
              "eq=brightness=-0.03:saturation=1.05,vignette=PI/7,format=yuv420p")
        _run(base + ["-vf",vf,"-an",*_enc(),str(out)])
    else:
        fh = min(int(round(W*h/max(w,1)/2))*2, H)
        fc = (f"[0:v]{RANGE}split=2[a][b];"
              f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"gblur=sigma=40,eq=brightness=-0.22:saturation=0.9[bg];"
              f"[b]scale={W*2}:-2:flags=lanczos,zoompan=z='{z}':{pos}:d=1:s={W}x{fh}:fps=30[fg];"
              f"[bg][fg]overlay=0:(H-h)/2,vignette=PI/7,format=yuv420p[v]")
        _run(base + ["-filter_complex",fc,"-map","[v]","-an",*_enc(),str(out)])
    return out

def _clip_seg(src, idx, dur, bd, settings=None, *, graphic=False):
    from core.source_sanitizer import sanitize_clip
    # (§9.2/§9.7) Strip black leaders/tails before looping; a fully black
    # source fails here instead of wasting a full render for QA to reject.
    # Editorial graphics are already graded and laid out at final resolution.
    # Inspect the actual grade, including zero for graphics, before composition.
    src = sanitize_clip(src, bd, name=f"seg{idx}_clean", grade=0.0 if graphic else 0.10)
    out = bd / f"seg{idx}.mp4"
    from core.cinematic_motion import edited_clip_filter, video_crop_expressions
    if graphic:
        # A gentle track through the 6.8% safe margins keeps the layout
        # moving after a chart reveal without punching into its labels.
        travel = f"min(1,t/{max(0.1, float(dur)):.4f})"
        if idx % 2:
            travel = f"(1-{travel})"
        framing = (f"fps=30,scale={W+54}:{H+96},"
                   f"crop={W}:{H}:x='54*{travel}':y='28+40*{travel}':exact=1,setsar=1")
    elif (settings or {}).get("edit"):
        framing = edited_clip_filter(settings["edit"], W, H)
    else:
        sw = int(W*1.12)//2*2; sh = int(H*1.12)//2*2
        x, y = video_crop_expressions(settings, idx, dur, sw-W, sh-H)
        framing = (f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos,crop={sw}:{sh},fps=30,"
                   f"crop={W}:{H}:x='{x}':y='{y}',setsar=1")
    grade = "" if graphic else "eq=brightness=-0.08:saturation=0.85,vignette=PI/6,"
    vf = f"{RANGE}{framing},{grade}format=yuv420p"
    _run([ffmpeg_bin(),"-y","-loglevel","error","-stream_loop","-1",
          "-i",str(src),"-t",f"{dur:.3f}","-vf",vf,"-an",*_enc(),str(out)])
    return out

def render(media, lens, cuts, voice, ass, total, out, music=None, music_vol=0.45, sfx_vol=0.15,
           work_dir=None):
    """Render a Short. Intermediate files live in a private work directory.

    ``work_dir`` defaults to a unique temporary directory beside ``out`` that is
    removed afterwards, so concurrent renders can no longer overwrite each
    other's ``seg*.mp4``/``whoosh.wav`` in the shared output folder. The final
    MP4 is written to a temporary name and moved into place only on success.
    """
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    owns_work_dir = work_dir is None
    bd = Path(tempfile.mkdtemp(prefix=f".{out.stem}_work_", dir=str(out.parent))) if owns_work_dir \
        else Path(work_dir)
    bd.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f".{out.stem}.partial{out.suffix or '.mp4'}")
    try:
        _render(media, lens, cuts, voice, ass, total, partial, bd, music, music_vol, sfx_vol)
        if not partial.is_file() or partial.stat().st_size == 0:
            raise RuntimeError("FFmpeg finished without producing a Shorts video.")
        os.replace(partial, out)
    finally:
        partial.unlink(missing_ok=True)
        if owns_work_dir and os.getenv("KEEP_RENDER_WORK", "").strip().lower() not in {"1", "true", "yes"}:
            shutil.rmtree(bd, ignore_errors=True)
    return out


def _render(media, lens, cuts, voice, ass, total, out, bd, music, music_vol, sfx_vol):
    from core.audio_production import (
        create_original_music_bed, fade_after_narration, narration_cleanup_filter, music_profile,
        write_audio_production_report,
    )
    T = total + 0.6
    topic = " ".join(str(item.get("visual_prompt") or item.get("topic") or "") for item in media)
    profile = music_profile(topic, "shorts")
    music_source = "caller_supplied"
    if not music or not Path(music).is_file():
        music, profile = create_original_music_bed(bd / "original_shorts_music.wav", T, topic, "shorts")
        music_source = "original_generated"
    write_audio_production_report(Path(out).parent, profile, music_source)
    from core.audio_quality import inspect_narration, assert_narration_screening
    narration_report = inspect_narration(voice, Path(out).parent)
    assert_narration_screening(narration_report)
    parts = []
    for i, m in enumerate(media):
        d = lens[i] + FADE
        parts.append(_img_seg(Path(m["path"]), i, d, bd, m.get("cinema_settings")) if m["type"]=="image"
                     else _clip_seg(Path(m["path"]), i, d, bd, m.get("cinema_settings"),
                                    graphic=m.get("provider") == "graphic_scene"))
    transitions = [TRANSITIONS[(k-1)%len(TRANSITIONS)] for k in range(1, len(parts))]
    from core.tracked_edit import prepare
    transitions, overlay = prepare(parts, lens, media, transitions, bd, W, H)
    parts, joined_lens, transitions = reduce_segments(parts, list(lens[:len(parts)]), transitions, FADE, bd)
    filt = video_chain(joined_lens, transitions, FADE, "vjoin") \
        + f";[vjoin]tpad=stop_mode=clone:stop_duration=0.3,{overlay}{ffmpeg_utils.subtitles_filter(ass)}[vout];"
    inputs = []
    for p in parts: inputs += ["-i",str(p)]
    inputs += ["-i",str(voice)]
    n = len(parts); idx = n+1
    norm = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
    afilt = [f"[{n}:a]{narration_cleanup_filter()},{norm},apad=whole_dur={T:.3f}[va0]"]
    mix_in = []
    if music and Path(music).exists():
        inputs += ["-stream_loop","-1","-t",f"{T+1:.2f}","-i",str(music)]
        afilt.append("[va0]asplit=2[va][key]")
        afilt.append(f"[{idx}:a]{norm},loudnorm=I=-20:TP=-4:LRA=7,aresample=44100,"
                     f"highpass=f=100,lowpass=f=10000,volume={music_vol},afade=t=in:st=0:d=1.0[mu]")
        afilt.append("[mu][key]"
                     "sidechaincompress=threshold=0.03:ratio=6:attack=12:release=450:makeup=1[duck]")
        mix_in = ["[va]","[duck]"]; idx += 1
    else:
        afilt[0] = f"[{n}:a]{narration_cleanup_filter()},{norm},apad=whole_dur={T:.3f}[va]"; mix_in = ["[va]"]
    cues = [(float(cue["at"]), cue["sound"]) for item in media for cue in item.get("sfx") or []]
    if sfx_vol > 0 and cues:
        # The edit plan names its sounds; one track carries them all.
        from core.sound_effects import write_track
        inputs += ["-i",str(write_track(cues, T, bd/"sound_effects.wav"))]
        # Keep effects out of the vocal presence band and duck them
        # independently from the ambient bed while the narrator speaks.
        afilt.append("[va]asplit=2[dialogue][fxkey]")
        mix_in[0] = "[dialogue]"
        afilt.append(f"[{idx}:a]{norm},highpass=f=55,equalizer=f=2700:t=q:w=1:g=-3,"
                     f"volume={sfx_vol}[fxbed]")
        afilt.append("[fxbed][fxkey]sidechaincompress=threshold=0.04:ratio=4:attack=8:release=240[sfx]"); mix_in.append("[sfx]")
    elif sfx_vol > 0 and cuts and not any("sfx" in item for item in media):
        whoosh = bd/"whoosh.wav"; _whoosh(whoosh); inputs += ["-i",str(whoosh)]
        K = len(cuts)
        afilt.append(f"[{idx}:a]{norm},asplit={K}"+"".join(f"[w{i}]" for i in range(K)) if K>1
                     else f"[{idx}:a]{norm}[w0]")
        for i,tt in enumerate(cuts):
            ms = int(tt*1000)
            afilt.append(f"[w{i}]adelay={ms}|{ms},volume={sfx_vol}[d{i}]"); mix_in.append(f"[d{i}]")
    fade = fade_after_narration(total, T)
    afilt.append("".join(mix_in)+f"amix=inputs={len(mix_in)}:duration=first:dropout_transition=0:"
                 f"normalize=0,{fade},{shorts_audio_master_filter()}[aout]")
    filt += ";".join(afilt)
    _run([ffmpeg_bin(),"-y","-loglevel","error",*inputs,"-filter_complex",filt,
          "-map","[vout]","-map","[aout]","-t",f"{T:.3f}",*_enc(),
          "-c:a","aac","-b:a","192k","-ar","48000","-ac","2","-movflags","+faststart",str(out)])
    return out
