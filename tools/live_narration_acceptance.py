"""Run actual strict narration acceptance on a user-supplied multilingual script matrix.

No mocks, publishing, model downloads by this runner, or automatic passing of
unexecuted cases. This checks narration, not final video synchronization.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import time

LANGUAGES=("english","hindi","hinglish")
MINUTES=(1,5,10,15,20,30)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def load_matrix(path):
    path=Path(path).resolve()
    if path.stat().st_size>200000:
        raise ValueError("Matrix too large")
    rows=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows,list) or not 1<=len(rows)<=18:
        raise ValueError("Expected 1–18 cases")
    cases={}
    for row in rows:
        if set(row)!={"language","minutes","script"}:
            raise ValueError("Invalid matrix row")
        language,minutes=row["language"],row["minutes"]
        if language not in LANGUAGES or type(minutes) is not int or minutes not in MINUTES:
            raise ValueError("Invalid case")
        key=f"{language}-{minutes}m"
        if key in cases:
            raise ValueError("Duplicate case")
        script=(path.parent/row["script"]).resolve()
        if not script.is_relative_to(path.parent) or not script.is_file() or script.stat().st_size>200000:
            raise ValueError("Invalid script path")
        content=script.read_text(encoding="utf-8").strip()
        if not content:
            raise ValueError("Empty script")
        cases[key]=(language,minutes,content)
    return cases


def run_case(language,minutes,text,root):
    from core.voice import synthesise
    from core.ffmpeg_utils import probe_streams
    from src.narration_speaker_qa import inspect_audio
    from core.audio_quality import inspect_audio as audio_qa
    started=time.monotonic()
    result={"language":language,"minutes":minutes,"status":"REVIEW",
            "script_sha256":hashlib.sha256(text.encode()).hexdigest(),
            "video_sync_verified":False,"phonetic_accuracy_verified":False}
    try:
        path,timings=synthesise(text,root,language=language)
        path=Path(path)
        report=json.loads((root/"narration_synthesis_report.json").read_text(encoding="utf-8"))
        gate=report.get("strict_narration_qa") or {}
        duration=probe_streams(path)["duration_seconds"]
        sha=digest(path)
        if report.get("actual_engine")!="chatterbox" or gate.get("status")!="TECHNICAL_PASS" or gate.get("audio_sha256")!=sha or report.get("audio_sha256")!=sha:
            raise ValueError("Missing strict real narration evidence")
        if not math.isfinite(duration) or abs(duration-minutes*60)>minutes*60*.1:
            raise ValueError("Actual duration outside ten percent tolerance")
        previous=0.
        if not timings:
            raise ValueError("Missing phrase timings")
        for start,end,phrase in timings:
            if not all(math.isfinite(t) for t in (start,end)) or not previous-.001<=start<end<=duration+.35 or not phrase.strip():
                raise ValueError("Invalid phrase timing")
            previous=end
        if abs(previous-duration)>.35:
            raise ValueError("Final phrase timing drift")
        # Audit final mastered bytes, not only the pre-master speaker evidence.
        speaker=inspect_audio(path,os.environ["STUDIO_SPEAKER_REFERENCE"],
            os.environ["STUDIO_SPEAKER_REFERENCE_SHA256"],
            [{"chapter":"programme","start":0,"end":duration}],
            os.environ["STUDIO_LOCAL_SPEAKER_MODEL"])
        qa=audio_qa(path,target_lufs=-16,true_peak_target=-1.5)
        metrics=qa.get("metrics",{})
        result.update(audio_sha256=sha,duration_seconds=duration,phrase_count=len(timings),
                      speaker=speaker,mastering=qa,gate=gate)
        if speaker.get("status")!="MATCH" or speaker.get("audio_sha256")!=sha or qa.get("status") not in {"PASS","REVIEW"}:
            raise ValueError("Final speaker or mastering inspection failed")
        from src.narration_mastering import _verify
        if not _verify(metrics,-16,-1.5) or digest(path)!=sha:
            raise ValueError("Final mastered bytes failed technical gate")
        (root/"phrase_timings.json").write_text(json.dumps(timings,ensure_ascii=False),encoding="utf-8")
        result["status"]="NARRATION_TECHNICAL_PASS"
    except Exception as exc:
        result["error_type"]=type(exc).__name__
        result["error"]=str(exc)[:500]
    result["elapsed_seconds"]=round(time.monotonic()-started,2)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--matrix",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--case",choices=[f"{l}-{m}m" for l in LANGUAGES for m in MINUTES])
    args=p.parse_args()
    if os.environ.get("STUDIO_STRICT_NARRATION_QA")!="1" or os.environ.get("TTS_ENGINE")!="chatterbox":
        p.error("Strict Chatterbox narration must be explicitly enabled")
    if os.environ.get("NVIDIA_TTS_ENABLED","").lower() in {"1","true","yes"}:
        p.error("Disable alternate TTS provider")
    cases=load_matrix(args.matrix)
    if args.case and args.case not in cases:
        p.error("Requested case missing")
    args.output.mkdir(parents=True,exist_ok=False)
    results={}
    for key in [f"{l}-{m}m" for l in LANGUAGES for m in MINUTES]:
        if key not in cases or (args.case and key!=args.case):
            results[key]={"status":"NOT_RUN"}
            continue
        root=args.output/key
        root.mkdir()
        results[key]=run_case(*cases[key],root)
        (root/"acceptance.json").write_text(json.dumps(results[key],ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    passed=sum(v["status"]=="NARRATION_TECHNICAL_PASS" for v in results.values())
    summary={"cases":results,"technical_pass_count":passed,"required_count":18,
             "all_narration_cases_passed":passed==18,"production_certified":False,
             "video_sync_verified":False}
    (args.output/"acceptance_matrix.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    if passed!=18:
        raise SystemExit(2)


if __name__=="__main__":
    main()
