"""Bounded, real-audio Hindi voice/decoder qualification, not matrix acceptance.

A candidate is chosen on a small fixed set of contrasts independent of the
programme text, before calibration or production. Preserve both actual audio
and raw recognitions; never condition ASR on expected words or accept an
opposite inflection. Every subsequent programme sentence still needs exact QA.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path

# The two Edge voices failed real qualification on run 50640022670.
# Try the existing, independently trained production TTS backend first,
# not another rate variant of the same failing voice.
CHATTERBOX_VOICE = "Chatterbox multilingual default speaker"
VOICES = (CHATTERBOX_VOICE, "hi-IN-MadhurNeural", "hi-IN-SwaraNeural")
def provider_for_voice(voice):
    if voice not in VOICES:
        raise ValueError("Unknown Hindi narrator")
    return "chatterbox" if voice == CHATTERBOX_VOICE else "edge"


BEAMS = (5, 1)
# Same context on both sides, so the recognizer must distinguish the actual
# ending rather than predict it from an explicitly singular/plural subject.
CONTRASTS = (
    ("ताकि समय पर काम पूरा कर सके।", "ताकि समय पर काम पूरा कर सकें।"),
    ("शायद आज वापस आ जाए।", "शायद आज वापस आ जाएँ।"),
)
CONTROLS = tuple(text for pair in CONTRASTS for text in pair)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def valid_selection(value):
    return (isinstance(value, dict) and value.get("voice") in VOICES
            and type(value.get("beam_size")) is int and value["beam_size"] in BEAMS
            and value.get("policy") == "hindi-contrast-sentence-v2")


# Official pinned public Hindi CTC model, diagnostic only. Its published
# evaluation is not an acceptance guarantee. No LM or programme reference
# is passed to its greedy decoder.
DIAGNOSTIC_CTC = "Harveenchadha/hindi_base_wav2vec2"
DIAGNOSTIC_CTC_REVISION = "c372b40c39a67efbe26dcf01859ad9997e6042c7"


def diagnose_failed_contrasts(evidence, *, download=None, recognize=None):
    from src.narration_phrase_qa import score
    from src.narration_secondary_asr import transcribe
    if download is None:
        from huggingface_hub import snapshot_download
        download = snapshot_download
    recognize = recognize or transcribe
    local = download(DIAGNOSTIC_CTC, revision=DIAGNOSTIC_CTC_REVISION,
                     allow_patterns=["*.json", "pytorch_model.bin"])
    rows = []
    for voice in VOICES:
        for index, text in enumerate(CONTROLS):
            path = Path(evidence)/voice/f"{index}.wav"
            if not path.is_file():
                continue
            before = digest(path)
            transcript = recognize(path, local)
            if digest(path) != before:
                raise ValueError("Contrast audio changed during CTC diagnosis")
            rows.append({"voice": voice, "control": index, "audio_sha256": before,
                         "positive": score(text, transcript, language="hindi"),
                         "negative": score(CONTROLS[index ^ 1], transcript, language="hindi")})
    return {"scope": "diagnostic_only_no_acceptance_override",
            "model": f"{DIAGNOSTIC_CTC}@{DIAGNOSTIC_CTC_REVISION}", "rows": rows}


def qualify(model, evidence, *, synth=None, inspect=None, diagnostic=None):
    from src.narration_phrase_qa import inspect_phrases, score
    from core.voice import _synth_edge, _to_wav, _prosody, _synth_all_chatterbox
    if synth is None:
        def synth(text, voice, path):
            if provider_for_voice(voice) == "chatterbox":
                # Use the existing screened, bounded-recovery production
                # synthesizer, with the same default speaker as the programme.
                import shutil
                source = _synth_all_chatterbox([text], "hindi", path.parent)[0]
                shutil.copyfile(source, path)
                return
            rate, pitch = _prosody(0, 1, text)
            mp3 = path.with_suffix(".mp3")
            try:
                asyncio.run(_synth_edge(text, voice, rate, pitch, mp3))
                _to_wav(mp3, path)
            finally:
                mp3.unlink(missing_ok=True)
    inspect = inspect or inspect_phrases
    evidence = Path(evidence)
    evidence.mkdir(parents=True, exist_ok=False)
    report = {"status": "FAIL", "scope": "contrast_qualification_not_matrix_acceptance",
              "controls": list(CONTROLS), "candidates": [], "selection": None}
    report_path = evidence / "qualification.json"
    original_beam = os.environ.get("STUDIO_HINDI_ASR_BEAM_SIZE")
    try:
        for voice in VOICES:
            folder = evidence / voice
            folder.mkdir()
            paths = [folder/f"{index}.wav" for index in range(len(CONTROLS))]
            try:
                for text, path in zip(CONTROLS, paths):
                    synth(text, voice, path)
                hashes = [digest(path) for path in paths]
                if len(set(hashes)) != len(paths):
                    raise ValueError("Duplicate contrast audio")
            except Exception as exc:
                report["candidates"].append({"voice": voice, "error": str(exc)[:300]})
                continue
            for beam in BEAMS:
                candidate = {"voice": voice, "beam_size": beam, "status": "FAIL"}
                report["candidates"].append(candidate)
                os.environ["STUDIO_HINDI_ASR_BEAM_SIZE"] = str(beam)
                try:
                    qa = inspect([{"audio": str(path), "expected": text}
                                  for path, text in zip(paths, CONTROLS)], model, "hindi")
                    candidate["qa"] = qa
                    rows = qa.get("phrases", [])
                    if (qa.get("engine") != "local_faster_whisper" or qa.get("beam_size") != beam
                            or len(rows) != len(paths)):
                        raise ValueError("Incomplete qualification evidence")
                    negative = []
                    for index, row in enumerate(rows):
                        if (row.get("audio_sha256") != hashes[index]
                                or digest(paths[index]) != hashes[index]
                                or row.get("expected_sha256") != hashlib.sha256(CONTROLS[index].encode()).hexdigest()):
                            raise ValueError("Contrast fingerprint mismatch")
                        # Same actual recognition, deliberately wrong expected
                        # contrast. It must reject the opposite meaning.
                        negative.append(score(CONTROLS[index ^ 1], row["observed_transcript"], language="hindi"))
                    candidate["negative_controls"] = negative
                    if (qa["status"] == "PASS"
                            and all(row.get("status") == "PASS" and row.get("word_error_rate") == 0
                                    and row.get("edits") == [] for row in rows)
                            and all(row["status"] == "REVIEW" and row["edits"] for row in negative)):
                        candidate["status"] = "PASS"
                        report["selection"] = {"voice": voice, "beam_size": beam,
                                               "policy": "hindi-contrast-sentence-v2"}
                        report["status"] = "PASS"
                        return report["selection"]
                except Exception as exc:
                    candidate["error"] = str(exc)[:300]
        if diagnostic is not None:
            try:
                report["independent_ctc_diagnostic"] = diagnostic(evidence)
            except Exception as exc:
                report["independent_ctc_diagnostic"] = {"error": str(exc)[:400]}
        raise ValueError("No Hindi voice/decoder passed both sides of the fixed contrast qualification")
    finally:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                               encoding="utf-8")
        if original_beam is None:
            os.environ.pop("STUDIO_HINDI_ASR_BEAM_SIZE", None)
        else:
            os.environ["STUDIO_HINDI_ASR_BEAM_SIZE"] = original_beam

# Fixed candidate policy: Qwen always receives only audio and the declared
# Hindi language. Determine one stock voice/input policy before any programme
# text, and additionally require held-out minimal-contrast sentences.
QWEN_HOLDOUT = (
    "इस तरह हर प्रश्न का जवाब दे सके।", "इस तरह हर प्रश्न का जवाब दे सकें।",
    "फिर समय पर लौट आए।", "फिर समय पर लौट आएँ।",
)
QWEN_CONTROLS = CONTROLS + QWEN_HOLDOUT

# Measured real audio run 50770013284: Madhur passed all four historical
# sentences and all eight positive + opposite-negative controls at -6%.
QWEN_VOICES = ("hi-IN-MadhurNeural", "hi-IN-SwaraNeural")
QWEN_POLICY = "hindi-fixed-qwen-nasal-v4"


def valid_qwen_selection(selection):
    from src.narration_hindi_pronunciation import POLICIES
    from src.narration_qwen_asr import QWEN_ID
    return (isinstance(selection,dict) and selection.get("voice") in QWEN_VOICES
            and selection.get("policy")==QWEN_POLICY
            and selection.get("pronunciation_policy") in POLICIES
            and selection.get("asr_model")==QWEN_ID
            and selection.get("recognition_language")=="Hindi")


def qualify_qwen(model, evidence, *, synth=None, inspect=None, stress_probe=None):
    from src.narration_phrase_qa import inspect_phrases, score
    from src.narration_qwen_asr import QWEN_ID
    from src.narration_hindi_pronunciation import POLICIES, provider_text
    if synth is None:
        from core.voice import _synth_edge, _to_wav
        def synth(text,voice,path):
            rate,pitch="-6%","+0Hz"
            mp3=path.with_suffix(".mp3")
            try:
                asyncio.run(_synth_edge(text,voice,rate,pitch,mp3))
                _to_wav(mp3,path)
            finally:
                mp3.unlink(missing_ok=True)
    inspect=inspect or inspect_phrases
    evidence=Path(evidence)
    evidence.mkdir(parents=True,exist_ok=False)
    report={"status":"FAIL","scope":"fixed_voice_independent_contrast_not_matrix_acceptance",
            "controls":list(QWEN_CONTROLS),"candidates":[],"selection":None,"asr_model":QWEN_ID}
    keys=("STUDIO_HINDI_ASR_ENGINE","STUDIO_HINDI_TTS_PRONUNCIATION_POLICY")
    prior={key:os.environ.get(key) for key in keys}
    # The same voice and identical transformed stress text need not be
    # resynthesized merely because a different nasal policy is considered.
    stress_cache={}
    try:
        os.environ[keys[0]]="qwen3"
        for voice in QWEN_VOICES:
            for policy in POLICIES:
                os.environ[keys[1]]=policy
                folder=evidence/f"{voice}-{policy}"
                folder.mkdir()
                candidate={"voice":voice,"pronunciation_policy":policy,"status":"FAIL",
                           "spoken_input":[provider_text(t,policy) for t in QWEN_CONTROLS]}
                report["candidates"].append(candidate)
                try:
                    if stress_probe is not None:
                        stress_key=stress_probe.identity(voice,policy)
                        if stress_key in stress_cache:
                            stress=stress_cache[stress_key]
                            candidate["historical_stress_reused"]=True
                        else:
                            stress=stress_probe(model,voice,policy,folder/"historical-stress")
                            stress_cache[stress_key]=stress
                        candidate["historical_stress"]=stress
                        if stress.get("status")!="PASS":
                            continue
                        if not isinstance(stress.get("report_sha256"),str) or len(stress["report_sha256"])!=64:
                            raise ValueError("Incomplete historical stress evidence")
                    paths=[folder/f"{i}.wav" for i in range(len(QWEN_CONTROLS))]
                    for path,text in zip(paths,QWEN_CONTROLS):
                        synth(text,voice,path)
                    hashes=[digest(path) for path in paths]
                    if len(set(hashes))!=len(hashes):
                        raise ValueError("Duplicate minimal-contrast audio")
                    qa=inspect([{"audio":str(p),"expected":t} for p,t in zip(paths,QWEN_CONTROLS)],model,"hindi")
                    candidate["qa"]=qa
                    rows=qa.get("phrases",[])
                    if (qa.get("engine")!="local_qwen3_asr" or qa.get("asr_model")!=QWEN_ID
                            or qa.get("recognition_language_policy")!="unprompted_declared_hindi_v1"
                            or len(rows)!=len(paths)):
                        raise ValueError("Wrong decoder or incomplete independent evidence")
                    negatives=[]
                    for i,row in enumerate(rows):
                        if (row.get("audio_sha256")!=hashes[i] or digest(paths[i])!=hashes[i]
                                or row.get("expected_sha256")!=hashlib.sha256(QWEN_CONTROLS[i].encode()).hexdigest()):
                            raise ValueError("Contrast fingerprint mismatch")
                        negatives.append(score(QWEN_CONTROLS[i^1],row["observed_transcript"],language="hindi"))
                    candidate["negative_controls"]=negatives
                    if (qa.get("status")=="PASS" and all(r.get("status")=="PASS" and r.get("word_error_rate")==0
                                and r.get("edits")==[] for r in rows)
                            and all(r["status"]=="REVIEW" and r["edits"] for r in negatives)):
                        candidate["status"]="PASS"
                        selection={"voice":voice,"policy":QWEN_POLICY,"pronunciation_policy":policy,
                                   "asr_model":QWEN_ID,"recognition_language":"Hindi"}
                        if stress_probe is not None:
                            selection["historical_stress_sha256"]=stress["report_sha256"]
                        report.update(status="PASS",selection=selection)
                        return selection
                except Exception as exc:
                    candidate["error"]=str(exc)[:300]
        raise ValueError("No fixed Hindi voice/pronunciation policy distinguished all eight real contrasts"+
                         (" and passed the original historical stress sentences" if stress_probe is not None else ""))
    finally:
        (evidence/"qualification.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",
                                                  encoding="utf-8")
        for key,value in prior.items():
            if value is None:
                os.environ.pop(key,None)
            else:
                os.environ[key]=value
