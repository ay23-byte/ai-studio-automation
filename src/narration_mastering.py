"""Review-only two-pass narration mastering with measured output verification."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile

from core.audio_quality import _loudnorm_data, inspect_audio, inspect_narration
from core.ffmpeg_utils import ffmpeg_bin, probe_streams


def _run(args):
    return subprocess.run([ffmpeg_bin(),"-nostdin","-hide_banner","-nostats","-xerror",*args],
                          capture_output=True,text=True,check=True,timeout=600)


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
