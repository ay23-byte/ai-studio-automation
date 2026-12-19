"""Generate a review-only timing bundle from exact final narration audio.

Never distribute timings evenly or rewrite the expected text from ASR output.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tempfile

from core.ffmpeg_utils import probe_streams
from src.code_video_sync_qa import tokens


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def validate_words(expected, records, duration):
    if not math.isfinite(duration) or not 0 < duration <= 1800:
        raise ValueError("Invalid narration duration")
    if not 1 <= len(records) <= 1500:
        raise ValueError("Expected 1–1500 timed words; split longer programmes into chapters")
    previous=0.0
    observed=[]
    for row in records:
        if set(row)!={"start","end","text"}:
            raise ValueError("Invalid word record")
        start,end=row["start"],row["end"]
        if any(type(t) not in (float,int) or not math.isfinite(t) for t in (start,end)):
            raise ValueError("Nonfinite timing")
        if not previous <= start < end <= duration:
            raise ValueError("Invalid or overlapping word timing")
        previous=end
        word=tokens(row["text"])
        if len(word)!=1:
            raise ValueError("Expected exactly one lexical token per timestamp")
        observed.extend(word)
    if not observed or tokens(expected)!=observed:
        raise ValueError("Recognition does not exactly match intended spoken text")
    return records


def align(audio, expected, model_path, language, destination):
    from faster_whisper import WhisperModel
    audio,model_path,destination=map(Path,(audio,model_path,destination))
    if language not in {"english","hindi","hinglish"}:
        raise ValueError("Unsupported language")
    if not model_path.is_dir() or not audio.is_file():
        raise ValueError("Local model and narration required")
    if not isinstance(expected,str) or not 1<=len(expected)<=160000:
        raise ValueError("Invalid intended spoken text")
    info=probe_streams(audio)
    if not info["has_audio"] or info["has_video"]:
        raise ValueError("Narration audio required")
    duration=info["duration_seconds"]
    if not math.isfinite(duration) or not 0 < duration <= 1800:
        raise ValueError("Invalid narration duration")
    fingerprint=digest(audio)
    model=WhisperModel(str(model_path.resolve()),device="cpu",compute_type="int8",local_files_only=True)
    segments,_=model.transcribe(str(audio),word_timestamps=True,
        language={"english":"en","hindi":"hi","hinglish":None}[language],
        condition_on_previous_text=False)
    records=[]
    for segment in segments:
        for word in segment.words or []:
            if not tokens(word.word):
                continue
            records.append({"start":word.start,"end":word.end,"text":word.word.strip()})
            if len(records)>1500:
                raise ValueError("Word budget exceeded; split by chapter")
    validate_words(expected,records,duration)
    if digest(audio)!=fingerprint:
        raise ValueError("Audio changed during alignment")
    report={"schema":1,"source":"local_whisper_verified_words","status":"PASS",
        "word_count":len(records),"duration_seconds":duration,"audio_sha256":fingerprint,
        "expected_sha256":hashlib.sha256(expected.encode("utf-8")).hexdigest(),
        "words_sha256":hashlib.sha256(json.dumps(records,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest(),
        "language":language,"production_certified":False,"visual_sync_verified":False}
    destination.mkdir(parents=True,exist_ok=False)
    (destination/"word_timestamps.json").write_text(json.dumps(records,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    (destination/"timing_report.json").write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf-8")
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("audio","script","model","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--language",choices=["english","hindi","hinglish"],required=True)
    args=parser.parse_args()
    if args.script.stat().st_size>640000:
        parser.error("Script exceeds budget")
    align(args.audio,args.script.read_text(encoding="utf-8"),args.model,args.language,args.output)


if __name__=="__main__":
    main()
