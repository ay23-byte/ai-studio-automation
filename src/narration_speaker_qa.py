"""Local speaker-embedding drift inspection. Similarity is not identity proof.

Use only the studio's own generated narration and authorized reference audio.
The encoder must be a locally provisioned SpeechBrain ECAPA model.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile

from core.ffmpeg_utils import ffmpeg_bin, probe_streams


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unit(values):
    v = [float(x) for x in values]
    if not 1 <= len(v) <= 4096 or not all(math.isfinite(x) for x in v):
        raise ValueError("Invalid speaker embedding")
    norm = math.hypot(*v)
    if not math.isfinite(norm) or norm <= 1e-12:
        raise ValueError("Empty speaker embedding")
    return [x/norm for x in v]


def cosine(a, b):
    a, b = unit(a), unit(b)
    if len(a) != len(b):
        raise ValueError("Embedding dimensions differ")
    return max(-1., min(1., math.fsum(x*y for x,y in zip(a,b))))


def assess(windows, reference, *, threshold=.75):
    """Flag drift against a fixed reference, never a moving centroid."""
    if not math.isfinite(threshold) or not .5 <= threshold <= .99:
        raise ValueError("Threshold must be between .5 and .99")
    if not windows or len(windows)>600:
        raise ValueError("Invalid window count")
    rows=[]
    previous=None
    for window in windows:
        vector=window["embedding"]
        similarity=cosine(reference,vector)
        adjacent=None if previous is None else cosine(previous,vector)
        rows.append({k:window[k] for k in ("chapter","start","end")} |
                    {"reference_similarity":similarity,"adjacent_similarity":adjacent,
                     "status":"REVIEW" if similarity<threshold or
                     (adjacent is not None and adjacent<threshold) else "MATCH"})
        previous=vector
    chapters={}
    for row in rows:
        group=chapters.setdefault(row["chapter"],{"windows":0,"flagged":0,"min_similarity":1.0})
        group["windows"]+=1
        group["flagged"]+=row["status"]=="REVIEW"
        group["min_similarity"]=min(group["min_similarity"],row["reference_similarity"])
    return {"status":"REVIEW" if any(r["status"]=="REVIEW" for r in rows) else "MATCH",
            "threshold":threshold,"windows":rows,"chapters":chapters,
            "identity_verified":False,"production_certified":False}


def inspect_audio(audio, reference, reference_sha256, chapters, model_path, *,
                  threshold=.75, embed=None, probe=probe_streams):
    """Inspect every complete 6–12 second window; fail on missing evidence."""
    audio,reference=Path(audio),Path(reference)
    for p in (audio,reference):
        if not p.is_file() or p.stat().st_size>512*1024*1024:
            raise ValueError("Missing or oversized audio")
    audio_hash=digest(audio)
    if digest(reference)!=reference_sha256:
        raise ValueError("Reference fingerprint mismatch")
    duration=probe(audio)["duration_seconds"]
    ref_duration=probe(reference)["duration_seconds"]
    if not math.isfinite(duration) or not 6<=duration<=1800 or not math.isfinite(ref_duration) or not 6<=ref_duration<=30:
        raise ValueError("Audio duration outside inspection budget")
    if not isinstance(chapters,list) or not 1<=len(chapters)<=100:
        raise ValueError("Invalid chapters")
    end=0.
    plan=[]
    for row in chapters:
        if set(row)!={"chapter","start","end"} or not isinstance(row["chapter"],str) or not row["chapter"].strip():
            raise ValueError("Invalid chapter")
        a,b=row["start"],row["end"]
        if not all(type(x) in (int,float) and math.isfinite(x) for x in (a,b)) or abs(a-end)>.001 or b-a<6 or b>duration+.001:
            raise ValueError("Chapter ranges must be contiguous and at least six seconds")
        count=math.ceil((b-a)/12)
        for i in range(count):
            plan.append({"chapter":row["chapter"],"start":a+(b-a)*i/count,
                         "end":a+(b-a)*(i+1)/count})
        end=b
    if abs(end-duration)>.001:
        raise ValueError("Incomplete chapter coverage")
    if embed is None:
        model_path=Path(model_path).resolve()
        if not model_path.is_dir():
            raise ValueError("Local speaker model directory required")
        # Load only trusted, pre-provisioned model files. No remote model ID.
        from speechbrain.inference.speaker import EncoderClassifier
        encoder=EncoderClassifier.from_hparams(source=str(model_path),savedir=str(model_path),
                                               run_opts={"device":"cpu"})
        def embed(path):
            import torch
            import wave
            from array import array
            with wave.open(str(path),"rb") as wav:
                pcm=array("h",wav.readframes(wav.getnframes()))
            signal=torch.tensor(pcm,dtype=torch.float32)/32768
            if signal.numel()<96000 or signal.square().mean().sqrt().item()<.003:
                raise ValueError("Insufficient audible speaker evidence")
            with torch.no_grad():
                return encoder.encode_batch(signal.unsqueeze(0)).flatten().tolist()
        engine="local_speechbrain_ecapa"
    else:
        engine="injected_test_or_external_encoder"
    with tempfile.TemporaryDirectory() as tmp:
        wav=Path(tmp)/"sample.wav"
        def sample(path,start,end):
            subprocess.run([ffmpeg_bin(),"-nostdin","-v","error","-y","-ss",str(start),
                            "-i",str(path),"-t",str(end-start),"-vn","-ac","1","-ar","16000",
                            "-c:a","pcm_s16le",str(wav)],check=True,timeout=60)
            return unit(embed(wav))
        anchor=sample(reference,0,min(12,ref_duration))
        for row in plan:
            row["embedding"]=sample(audio,row["start"],row["end"])
    if digest(audio)!=audio_hash or digest(reference)!=reference_sha256:
        raise ValueError("Audio changed during inspection")
    report=assess(plan,anchor,threshold=threshold)
    report.update(engine=engine,audio_sha256=audio_hash,reference_sha256=reference_sha256,
                  duration_seconds=duration,scope="speaker_similarity_not_identity")
    if engine!="local_speechbrain_ecapa":
        report["status"]="REVIEW"
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("audio","reference","chapters","model","report"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--reference-sha256",required=True)
    p.add_argument("--threshold",type=float,default=.75)
    a=p.parse_args()
    if a.chapters.stat().st_size>200000:
        p.error("Chapter manifest exceeds budget")
    report=inspect_audio(a.audio,a.reference,a.reference_sha256,
                         json.loads(a.chapters.read_text(encoding="utf-8")),a.model,
                         threshold=a.threshold)
    with a.report.open("x",encoding="utf-8") as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2)
    if report["status"]!="MATCH":
        raise SystemExit(2)


if __name__=="__main__":
    main()
