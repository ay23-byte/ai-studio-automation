"""Review-only two-pass narration mastering with measured output verification."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from core.audio_quality import _loudnorm_data, inspect_audio, inspect_narration
from core.ffmpeg_utils import ffmpeg_bin, probe_streams


def _run(args):
    return subprocess.run([ffmpeg_bin(),"-nostdin","-hide_banner","-nostats","-xerror",*args],
                          capture_output=True,text=True,check=True,timeout=600)


# --------------------------------------------------------------------- de-essing
# Mission 03 item 20 asked for de-essing; FFmpeg ships no de-esser, so the cut is
# built from its parametric EQ. Two decisions matter here:
#
# * It is measured, not assumed. A narrow 5-9 kHz cut removes air and intelligibility
#   from a voice that does not need it, so the filter is only emitted when the
#   sibilant band is actually loud relative to the speech band. This mirrors the
#   "noise reduction when necessary" wording of the same item.
# * It is reported. sibilance_before/after land in the mastering report, so a later
#   reviewer can see the condition was real and the treatment worked, instead of
#   trusting that a filter string was present.
SIBILANT_BAND = (5000, 9000)        # where /s/, /sh/ and /f/ energy concentrates
SPEECH_BAND = (75, 14500)           # the band the renderer already keeps
# Relative level at which treatment starts. A voice whose 5-9 kHz band sits far
# below the speech band is smooth and must be left alone; one that sits close to it
# is harsh. Calibrated against the band-limited proxies in
# tests/test_narration_mastering.py, not against this studio's published corpus, so
# it is env-tunable (STUDIO_DEESS_THRESHOLD_DB) and the gap is recorded in
# docs/engineering_ledger.md rather than presented as validated.
DEFAULT_SIBILANCE_THRESHOLD_DB = -15.0
MAX_DE_ESSENTIAL_CUT_DB = 7.0
# volumedetect floors out near -91 dB; anything at or below this is silence, and a
# ratio between two floors says nothing about the voice.
MIN_SIGNAL_DB = -80.0


def _deess_threshold() -> float:
    """Configurable sibilance threshold; a bad value falls back to the shipped one."""
    raw = os.getenv("STUDIO_DEESS_THRESHOLD_DB", "").strip()
    if not raw:
        return DEFAULT_SIBILANCE_THRESHOLD_DB
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_SIBILANCE_THRESHOLD_DB


def _mean_volume_db(path, *, band=None, start=None, seconds=None):
    """Mean level of a file, optionally band-limited, via volumedetect."""
    chain = ""
    if band:
        low, high = band
        chain = f"highpass=f={low},lowpass=f={high},"
    seek = [] if not start else ["-ss", str(start)]
    trimmed = [] if not seconds else ["-t", str(seconds)]
    result = _run([*seek, "-i", str(path), *trimmed, "-map", "0:a:0",
                   "-af", f"{chain}volumedetect", "-f", "null", "-"])
    import re as _re
    match = _re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", result.stderr or "")
    if not match:
        raise ValueError("volumedetect produced no mean_volume reading")
    return float(match.group(1))


def _deess_enabled() -> bool:
    """Whether to spend passes on sibilance at all.

    Off by default. De-essing changes the sound of a voice, and this studio's
    mastering envelope was qualified by PN-003/PN-012 against listening review, so
    enabling it for every render is an audio decision, not a merge side effect --
    the same reasoning PN-009 used to ship the narration gate opt-in. The
    implementation, measurement and reporting are complete; set STUDIO_DEESS=1 to
    activate after a listening check.
    """
    return os.getenv("STUDIO_DEESS", "").strip().lower() in {"1", "true", "yes"}


def measure_sibilance(path, *, window_seconds: float = 45.0) -> dict:
    """Relative level of the sibilant band against the full speech band, in dB.

    A negative number: -4.0 means the 5-9 kHz band sits only 4 dB below the whole
    speech band, which is a harsh or lisping voice; -20 means it is well below it,
    which is a normal or dull one. Comparing the two bands instead of quoting an
    absolute level is what makes the measurement usable across loudness targets.
    """
    # Sample a bounded window instead of the whole file. Long-form narration runs to
    # half an hour, and two extra full decodes per master would make an optional
    # quality check cost more than the mastering pass it feeds.
    start = 0.0
    try:
        duration = float(probe_streams(path).get("duration_seconds") or 0.0)
    except Exception:
        duration = 0.0
    if duration > window_seconds:
        start = max(0.0, round((duration - window_seconds) / 2.0, 3))
    band = _mean_volume_db(path, band=SIBILANT_BAND, start=start, seconds=window_seconds)
    full = _mean_volume_db(path, band=SPEECH_BAND, start=start, seconds=window_seconds)
    if not all(math.isfinite(value) for value in (band, full)):
        raise ValueError("Sibilance measurement produced a non-finite level")
    if full <= MIN_SIGNAL_DB:
        # Both bands sit at the encoder noise floor, so their ratio is meaningless:
        # a digital-silence file measures 0.0 dB relative, which reads as the most
        # sibilant signal possible and would take the maximum cut. A ratio is only
        # evidence when there is a signal to compare.
        raise ValueError(f"no usable signal to measure (speech band at {full} dB)")
    return {"sibilant_band_db": round(band, 3), "speech_band_db": round(full, 3),
            "relative_sibilance_db": round(band - full, 3),
            "band_hz": [SIBILANT_BAND[0], SIBILANT_BAND[1]],
            "sampled_start_seconds": start, "sampled_seconds": window_seconds}


def deess_filter(relative_db, *, threshold_db: float | None = None,
                 max_cut_db: float = MAX_DE_ESSENTIAL_CUT_DB) -> tuple[str, float]:
    """The de-essing filter for a measured voice, or an empty string when unneeded.

    The cut scales with how far the measurement exceeds the threshold, so a
    borderline voice gets a gentle touch and an extreme one gets more, capped so a
    bad measurement cannot mute the whole top end.
    """
    # Closer to 0 dB means *more* sibilant: the band is nearly as loud as the whole
    # speech range. Treatment therefore starts when the reading rises to or above
    # the threshold, and the amount scales with how far above it it went. (The
    # inverse comparison applies the maximum cut to the smoothest voices, which is
    # how an unmeasured implementation dulls every narration it touches.)
    if threshold_db is None:
        # Resolved here rather than at the call site so no caller can silently
        # measure against a different threshold than the one it reports.
        threshold_db = _deess_threshold()
    excess = float(relative_db) - float(threshold_db)
    if excess <= 0:
        return "", 0.0
    cut = min(max_cut_db, round(excess * 0.8, 1))
    return (f"equalizer=f=6500:t=q:w=1.6:g=-{cut},"
            f"equalizer=f=8200:t=q:w=1.8:g=-{round(cut * 0.7, 1)}"), cut


def de_ess(path) -> tuple[str, dict]:
    """Return the de-essing filter for a narration file, and the report rows for it.

    Single place where the enable flag, the measurement, the threshold and the
    failure policy meet, so a caller cannot apply a cut without also recording why.
    A measurement failure never changes the sound and never fails an otherwise
    accepted render -- it is recorded, because a silently skipped quality step is
    the class of defect this mission exists to remove.
    """
    if not _deess_enabled():
        return "", {"de_essing": {"applied": False, "cut_db": 0.0,
                                  "reason": "disabled: set STUDIO_DEESS=1 after a listening check"}}
    try:
        before = measure_sibilance(path)
        chain, cut = deess_filter(before["relative_sibilance_db"])
        return chain, {
            "sibilance_before": before,
            "sibilance_threshold_db": _deess_threshold(),
            "de_essing": {
                "applied": bool(chain), "cut_db": cut,
                "reason": (f"measured sibilance {before['relative_sibilance_db']} dB reaches the "
                           f"{_deess_threshold()} dB threshold" if chain
                           else "measurement is within threshold; no top-end removed")}}
    except Exception as exc:
        return "", {"de_essing": {"applied": False, "cut_db": 0.0,
                                  "reason": f"sibilance could not be measured: "
                                            f"{type(exc).__name__}: {str(exc)[:120]}"}}


def _digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def _measure(path, target, peak, lra, *, start=None, end=None):
    args=[] if start is None else ["-ss",str(start)]
    args+=["-i",str(path)]
    if start is not None:
        args+=["-t",str(end-start)]
    result=_run(args+["-map","0:a:0","-af",
        f"loudnorm=I={target}:TP={peak}:LRA={lra}:print_format=json","-f","null","-"])
    values=_loudnorm_data(result.stderr)
    required=("input_i","input_tp","input_lra","input_thresh","target_offset")
    if any(not isinstance(values.get(k),(int,float)) or not math.isfinite(values[k]) for k in required):
        raise ValueError("Incomplete or non-finite loudness measurement")
    return values


def _chapter_ranges(chapters,duration):
    if chapters is None:
        return [{"chapter":"programme","start":0.,"end":duration}]
    if not isinstance(chapters,list) or not 1<=len(chapters)<=100:
        raise ValueError("Invalid chapters")
    previous=0.
    for row in chapters:
        if not isinstance(row,dict) or set(row)!={"chapter","start","end"} or not isinstance(row["chapter"],str):
            raise ValueError("Invalid chapter")
        a,b=row["start"],row["end"]
        if not all(type(x) in (int,float) and math.isfinite(x) for x in (a,b)) or abs(a-previous)>.001 or b-a<3 or b>duration+.001:
            raise ValueError("Chapter ranges must cover the programme without gaps")
        previous=b
    if abs(previous-duration)>.001:
        raise ValueError("Incomplete chapter coverage")
    return chapters


def _verify(metrics,target,peak):
    required=("integrated_lufs","true_peak_dbfs","clipped_samples","long_silence_count")
    if any(type(metrics.get(k)) not in (int,float) or not math.isfinite(metrics[k]) for k in required):
        return False
    return (abs(metrics["integrated_lufs"]-target)<=1.0 and
            metrics["true_peak_dbfs"]<=peak+.1 and metrics["clipped_samples"]==0 and
            metrics["long_silence_count"]==0)


def _json_safe(value):
    """Represent unavailable non-finite diagnostic measurements as null.

    Keep the original numeric values for all technical gate decisions.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def master(narration,destination,*,music=None,chapters=None,target=-16.,peak=-1.5,lra=9.):
    """Master a narration stem and optional licensed music; never overwrite inputs."""
    if not all(type(x) in (int,float) and math.isfinite(x) for x in (target,peak,lra)) or not -24<=target<=-14 or not -3<=peak<=-1 or not 3<=lra<=15:
        raise ValueError("Mastering targets outside supported range")
    narration=Path(narration).resolve()
    music=Path(music).resolve() if music is not None else None
    sources=[narration]+([music] if music is not None else [])
    for source in sources:
        if not source.is_file() or source.stat().st_size>512*1024*1024:
            raise ValueError("Missing or oversized source")
        if not probe_streams(source)["has_audio"]:
            raise ValueError("Source has no audio")
    hashes=[_digest(p) for p in sources]
    duration=probe_streams(narration)["duration_seconds"]
    if not math.isfinite(duration) or not 3<=duration<=1800:
        raise ValueError("Narration duration outside supported range")
    ranges=_chapter_ranges(chapters,duration)
    destination=Path(destination).resolve()
    destination.mkdir(parents=True,exist_ok=False)
    report={"status":"REVIEW","production_certified":False,"human_listening_review_required":True,
            "input_sha256":hashes,"target_lufs":target,"true_peak_target":peak,"chapters":[]}
    try:
        noise=inspect_narration(narration)
        report["input_noise_screen"]=noise
        if noise["status"]=="FAIL":
            raise ValueError("Defective narration requires regeneration")
        with tempfile.TemporaryDirectory(dir=destination) as tmp:
            root=Path(tmp)
            pre=root/"premaster.wav"
            candidate=root/"candidate.wav"
            # Conservative speech-band EQ and compression; do not pretend to repair clipped audio.
            voice="aresample=48000,highpass=f=75,equalizer=f=250:t=q:w=1:g=-1.5,acompressor=threshold=-20dB:ratio=2.2:attack=15:release=150"
            # De-ess only a voice that measures as sibilant (item 20: "noise reduction
            # when necessary"). Measured on the raw narration, before any EQ, so the
            # reading describes the performance rather than this filter chain's own work.
            deess, deess_report = de_ess(narration)
            voice = f"{voice},{deess}" if deess else voice
            report.update(deess_report)
            if music is None:
                _run(["-y","-i",str(narration),"-map","0:a:0","-af",voice,"-ac","1","-c:a","pcm_f32le",str(pre)])
            else:
                # Music must be authorized by caller. Loop only the supplied asset.
                graph=(f"[0:a]{voice},aformat=channel_layouts=mono,asplit=2[v][key];"
                       "[1:a]aresample=48000,aformat=channel_layouts=mono,highpass=f=100,volume=0.15[bed];"
                       "[bed][key]sidechaincompress=threshold=0.025:ratio=6:attack=15:release=500[duck];"
                       "[v][duck]amix=inputs=2:duration=first:normalize=0[out]")
                _run(["-y","-i",str(narration),"-stream_loop","-1","-i",str(music),
                      "-filter_complex",graph,"-map","[out]","-t",str(duration),"-c:a","pcm_f32le",str(pre)])
            # A loudnorm pass can meet its internal ceiling yet overshoot
            # after resampling/encoding. Retry from the immutable premaster,
            # never from a previously normalized candidate. Acceptance always
            # uses the caller's original targets and independent measurements.
            processing_peak=peak
            report["normalization_attempts"]=[]
            for attempt in range(1,4):
                measured=_measure(pre,target,processing_peak,lra)
                report["premaster_measurement"]=measured
                filt=(f"loudnorm=I={target}:TP={processing_peak}:LRA={lra}:measured_I={measured['input_i']}:"
                      f"measured_TP={measured['input_tp']}:measured_LRA={measured['input_lra']}:"
                      f"measured_thresh={measured['input_thresh']}:offset={measured['target_offset']}:linear=true")
                _run(["-y","-i",str(pre),"-map","0:a:0","-af",filt,"-ar","48000","-ac","1","-c:a","pcm_s24le",str(candidate)])
                qa=inspect_audio(candidate,target_lufs=target,true_peak_target=peak,lra_target=lra)
                report["output_qa"]=qa
                report["processing_true_peak_target"]=processing_peak
                report["chapters"]=[]
                # Keep chapter levels as measured evidence, not destructive gain edits.
                for row in ranges:
                    m=_measure(candidate,target,peak,lra,start=row["start"],end=row["end"])
                    report["chapters"].append(dict(row,integrated_lufs=m["input_i"],true_peak_dbfs=m["input_tp"]))
                levels=[row["integrated_lufs"] for row in report["chapters"]]
                report["chapter_loudness_spread_lu"]=max(levels)-min(levels)
                duration_out=probe_streams(candidate)["duration_seconds"]
                metrics=qa["metrics"]
                actual_peak=metrics.get("true_peak_dbfs")
                other_checks=(qa["status"] in {"PASS","REVIEW"}
                              and report["chapter_loudness_spread_lu"]<=3.0
                              and math.isfinite(duration_out) and abs(duration_out-duration)<=.1
                              and [_digest(p) for p in sources]==hashes)
                accepted=other_checks and _verify(metrics,target,peak)
                report["normalization_attempts"].append({
                    "attempt":attempt,"processing_true_peak_target":processing_peak,
                    "output_qa":qa,"chapter_loudness_spread_lu":report["chapter_loudness_spread_lu"],
                    "duration_seconds":duration_out,"accepted":accepted})
                if accepted:
                    break
                # Only a finite, isolated peak overshoot is recoverable here.
                # Do not retry away clipping, silence, loudness, chapter, timing
                # or source-integrity failures. The real ceiling stays unchanged.
                if (not other_checks or type(actual_peak) not in (int,float)
                    or not math.isfinite(actual_peak) or actual_peak<=peak+.1
                    or not _verify(metrics,target,actual_peak) or attempt==3):
                    raise ValueError("Mastering output did not satisfy technical limits")
                # Compensate for the measured overshoot plus 0.15 dB margin.
                next_peak=round(max(-6.0,processing_peak-(actual_peak-peak)-.15),2)
                if next_peak>=processing_peak:
                    raise ValueError("Mastering peak recovery exhausted")
                processing_peak=next_peak
            report["output_sha256"]=_digest(candidate)
            candidate.replace(destination/"master.wav")
            report["status"]="TECHNICAL_PASS"
    except Exception as exc:
        report["error_type"]=type(exc).__name__
        report["error"]=str(exc)[:400]
    report = _json_safe(report)
    with (destination/"mastering_report.json").open("x",encoding="utf-8") as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2,allow_nan=False)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--narration",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--music",type=Path)
    p.add_argument("--chapters",type=Path)
    p.add_argument("--target-lufs",type=float,default=-16.)
    p.add_argument("--true-peak",type=float,default=-1.5)
    a=p.parse_args()
    if a.chapters and a.chapters.stat().st_size>200000:
        p.error("Chapter manifest too large")
    chapters=json.loads(a.chapters.read_text(encoding="utf-8")) if a.chapters else None
    report=master(a.narration,a.output,music=a.music,chapters=chapters,target=a.target_lufs,peak=a.true_peak)
    if report["status"]!="TECHNICAL_PASS":
        raise SystemExit(2)


if __name__=="__main__":
    main()
