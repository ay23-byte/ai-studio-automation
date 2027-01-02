"""Opt-in, bounded Chatterbox phrase repair before final narration assembly.

All candidates are independently inspected. Original audio and wording are
never modified; unresolved batches produce evidence but no accepted manifest.
"""
import argparse
import hashlib
from importlib import metadata
import json
import re
from pathlib import Path
import shutil
import tempfile

from src.narration_phrase_qa import inspect_phrases


def _inspection_error(exc: Exception, attempt: int) -> dict:
    """Only report code locations in known modules, never messages or paths."""
    versions = {}
    for name in ("av", "faster-whisper", "ctranslate2"):
        try:
            value = metadata.version(name)
        except (OSError, ValueError, metadata.PackageNotFoundError):
            value = "unknown"
        versions[name] = value if re.fullmatch(r"[0-9]+(?:[.][0-9]+){1,3}", value or "") else "unknown"
    frames = []
    trace = exc.__traceback__
    while trace is not None:
        module = trace.tb_frame.f_globals.get("__name__", "")
        if re.fullmatch(r"(?:src[.]narration_[a-z_]+|av|faster_whisper|ctranslate2)(?:[.][a-z_]+)*", module):
            code = trace.tb_frame.f_code
            frames.append(f"{module}.{code.co_name}:{trace.tb_lineno}")
        trace = trace.tb_next
    return {"error": type(exc).__name__, "stage": "inspection", "attempt": attempt,
            "frames": frames[-6:], "versions": versions}


def _hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _repeated_position(records: list[dict], source: str = "") -> int | None:
    """Use only the location of a recurrent error, never the decoder's words."""
    checked = [r["qa"]["phrases"][0] for r in records if "qa" in r]
    if len(checked) < 2:
        return None
    def positions(row):
        return {e["reference_index"] for e in row.get("edits", [])
                if e.get("kind") in {"missing", "substitution"}
                and type(e.get("reference_index")) is int
                and 0 <= e["reference_index"] < row.get("expected_words", 0)}
    common = positions(checked[-2]) & positions(checked[-1])
    if source and len(common) > 1:
        # A short interior word can be unsafe to synthesize alone. Try the
        # next repeatedly rejected position before falling back to rate only.
        from src.narration_production_gate import _focus_parts
        return next((i for i in sorted(common) if len(_focus_parts(source, i)) > 1), None)
    return min(common) if common else None


def repair(phrases, model, language, destination, *, max_attempts=2,
           synth=None, signature=None, inspector=inspect_phrases,
           stop_on_unresolved=False, target_repeated_errors=False, checkpoint=None):
    if type(stop_on_unresolved) is not bool:
        raise ValueError("Expected a boolean stop policy")
    if language not in {"english","hindi","hinglish"}:
        raise ValueError("Unsupported language")
    limit=4 if language=="hindi" else 3
    if type(max_attempts) is not int or not 0 <= max_attempts <= limit:
        raise ValueError(f"Repair attempts must be between zero and {limit} for {language}")
    if not isinstance(phrases,list) or not 1<=len(phrases)<=500:
        raise ValueError("Expected 1–500 phrases")
    if synth is None or signature is None:
        if synth is not None or signature is not None:
            raise ValueError("Custom synthesis and identity must be supplied together")
        from core.voice import _synth_chatterbox, _chatterbox_phrase_signature
        synth, signature = _synth_chatterbox, _chatterbox_phrase_signature
    inputs=[]
    for phrase in phrases:
        if not isinstance(phrase,dict) or set(phrase)!={"audio","expected"}:
            raise ValueError("Invalid phrase manifest")
        source=Path(phrase["audio"]).resolve()
        expected=phrase["expected"]
        if not source.is_file() or source.stat().st_size>64*1024*1024:
            raise ValueError("Missing or oversized audio")
        if not isinstance(expected,str) or not expected.strip() or len(expected)>16000:
            raise ValueError("Invalid expected text")
        inputs.append((source,expected,signature(expected,language)))
    destination=Path(destination).resolve()
    destination.mkdir(parents=True,exist_ok=False)
    history=[]
    accepted=[]
    unresolved=[]
    uninspected=[]
    rejected_audio=[]
    rejected_audio_limit=12
    def check(candidate, expected, index):
        digest=_hash(candidate)
        from src.narration_phrase_qa import local_asr_engine
        expected_engine=local_asr_engine(language)
        # An isolated Hindi particle after an English noun phrase loses
        # grammatical context. Route BOTH vowel lengths identically before
        # decoding, with no fallback based on a recognition result.
        options = {}
        # A clause-initial की/कि loses its grammatical context when decoded
        # alone (probe 51146374279: की heard as कि after a three-word English
        # span, which the earlier two-word trigger missed). Decode it after
        # the actual accepted previous audio, whatever that phrase was.
        if (language in {"hinglish", "hindi"} and expected_engine == "local_qwen3_asr"
                and expected.startswith(("की ", "कि ")) and index > 0):
            if not accepted or accepted[-1]["phrase_index"] != index-1:
                raise ValueError("Unverified previous context")
            previous = accepted[-1]
            options["verified_previous"] = (candidate.parent / previous["audio"],
                                            previous["audio_sha256"], index-1,
                                            previous["expected"])
        report=inspector([{"audio":str(candidate),"expected":expected}],model,language,**options)
        rows=report.get("phrases",[])
        if len(rows)!=1:
            raise ValueError("Incomplete inspection")
        row=rows[0]
        if row.get("audio_sha256")!=digest or _hash(candidate)!=digest or row.get("expected_sha256")!=_text_hash(expected):
            raise ValueError("Inspection evidence mismatch")
        if expected_engine=="local_qwen3_asr":
            from src.narration_qwen_asr import QWEN_ID
            if report.get("asr_model")!=QWEN_ID:
                raise ValueError("Qwen ASR model fingerprint mismatch")
        ok=(report.get("status")=="PASS" and report.get("engine")==expected_engine
            and row.get("status")=="PASS" and row.get("word_error_rate")==0
            and row.get("edits")==[])
        return ok, report, digest
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        stage=Path(tmp)
        for index,(source,expected,identity) in enumerate(inputs):
            candidate=stage/f"{index:04d}.wav"
            records=[]
            last_checked=stage/f"{index:04d}.rejected.wav"
            last_checked_evidence=None
            history.append({"phrase_index":index,"synthesis_identity":identity,"attempts":records})
            try:
                shutil.copyfile(source,candidate)
                for attempt in range(max_attempts+1):
                    if signature(expected,language)!=identity:
                        raise ValueError("Synthesis identity changed")
                    delivery = None
                    if attempt:
                        candidate.unlink(missing_ok=True)
                        try:
                            if target_repeated_errors:
                                delivery = synth(expected, language, candidate,
                                                 focus=_repeated_position(records, expected))
                            else:
                                synth(expected,language,candidate)
                        except Exception as exc:
                            # A transient provider error must not discard the
                            # remaining bounded candidates; identity/evidence
                            # failures below still fail closed immediately.
                            records.append({"attempt":attempt,"stage":"synthesis","error":type(exc).__name__})
                            if signature(expected,language)!=identity:
                                raise ValueError("Synthesis identity changed")
                            continue
                    if signature(expected,language)!=identity:
                        raise ValueError("Synthesis identity changed")
                    try:
                        ok, evidence, digest=check(candidate,expected,index)
                    except Exception as exc:
                        records.append(_inspection_error(exc, attempt))
                        unresolved.append(index)
                        break
                    records.append({"attempt":attempt,"qa":evidence,"audio_sha256":digest})
                    if delivery is not None:
                        records[-1]["delivery"] = delivery
                    if ok:
                        # Keep only the original delivery. A different repair rate
                        # must never be stored under the requested prosody.
                        if checkpoint is not None and attempt == 0:
                            checkpoint(index, candidate, digest)
                        accepted.append({"phrase_index":index,"expected":expected,
                                         "audio":candidate.name,"audio_sha256":digest})
                        break
                    if len(rejected_audio)<rejected_audio_limit:
                        shutil.copyfile(candidate,last_checked)
                        last_checked_evidence={"attempt":attempt,"audio_sha256":digest}
                else:
                    unresolved.append(index)
            except Exception as exc:
                records.append({"error":type(exc).__name__})
                unresolved.append(index)
            if index in unresolved and last_checked_evidence is not None and last_checked.is_file():
                if _hash(last_checked)==last_checked_evidence["audio_sha256"]:
                    folder=destination/"rejected"
                    folder.mkdir(exist_ok=True)
                    name=f"{index:04d}.wav"
                    shutil.move(str(last_checked),folder/name)
                    rejected_audio.append(dict(last_checked_evidence,phrase_index=index,audio=f"rejected/{name}"))
            # Once a phrase is irreparable, the complete programme cannot
            # pass. Do not spend minutes/hours repairing later phrases.
            # Explicitly record every remaining uninspected phrase; no batch
            # containing an uninspected or unresolved phrase may be accepted.
            if stop_on_unresolved and index in unresolved:
                uninspected=list(range(index+1,len(inputs)))
                break
        status="PASS" if not unresolved and not uninspected and len(accepted)==len(inputs) else "REVIEW"
        if status=="PASS":
            for row in accepted:
                if _hash(stage/row["audio"])!=row["audio_sha256"]:
                    raise ValueError("Accepted audio changed")
            # Publish only the complete batch into a fresh, review-only directory.
            ready=destination/"accepted"
            ready.mkdir()
            for row in accepted:
                shutil.move(str(stage/row["audio"]),ready/row["audio"])
            (ready/"manifest.json").write_text(json.dumps(accepted,ensure_ascii=False,indent=2),encoding="utf-8")
    report={"status":status,"scope":"independent_lexical_phrase_repair",
            "production_certified":False,"max_attempts":max_attempts,
            "unresolved":unresolved,"uninspected":uninspected,
            "stop_on_unresolved":stop_on_unresolved,"history":history,
            "rejected_audio":rejected_audio,"rejected_audio_sample_limit":rejected_audio_limit,
            "speaker_identity_verified":False}
    (destination/"repair_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("manifest","model","output"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--language",choices=["english","hindi","hinglish"],required=True)
    p.add_argument("--max-attempts",type=int,choices=range(5),default=2)
    a=p.parse_args()
    if a.manifest.stat().st_size>2000000:
        p.error("Manifest exceeds budget")
    report=repair(json.loads(a.manifest.read_text(encoding="utf-8")),a.model,a.language,
                  a.output,max_attempts=a.max_attempts)
    if report["status"]!="PASS":
        raise SystemExit(2)


if __name__=="__main__":
    main()
