"""Opt-in production narration quality gate for the existing voice engine.

Chatterbox and explicit Hindi Edge narration are supported. No provider fallback or publication action.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from core.ffmpeg_utils import probe_streams
from src.narration_phrase_repair import repair
from src.narration_speaker_qa import inspect_audio
from src.narration_mastering import master


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


class NarrationGate:
    def __init__(self, build_dir, language, engine):
        if engine not in {"chatterbox", "edge"} or (engine == "edge" and language != "hindi"):
            raise ValueError("Strict narration QA supports Chatterbox or explicit Hindi Edge narration")
        self.engine=engine
        self.edge_voice=None
        if engine == "edge":
            from core.voice import _LAST_EDGE_VOICE
            if _LAST_EDGE_VOICE not in {"hi-IN-MadhurNeural", "hi-IN-SwaraNeural"}:
                raise ValueError("Strict Hindi Edge QA requires a known Hindi stock narrator")
            self.edge_voice=_LAST_EDGE_VOICE
            if os.environ.get("STUDIO_SPEAKER_REFERENCE_VOICE") != self.edge_voice:
                raise ValueError("Reference voice must match the selected Hindi provider voice")
        self.language=language
        self.whisper=Path(os.environ["STUDIO_LOCAL_WHISPER_MODEL"]).resolve()
        self.speaker=Path(os.environ["STUDIO_LOCAL_SPEAKER_MODEL"]).resolve()
        self.reference=Path(os.environ["STUDIO_SPEAKER_REFERENCE"]).resolve()
        self.reference_hash=os.environ["STUDIO_SPEAKER_REFERENCE_SHA256"]
        if not self.whisper.is_dir() or not self.speaker.is_dir() or not self.reference.is_file():
            raise ValueError("Local QA models and authorized reference are required")
        if digest(self.reference)!=self.reference_hash:
            raise ValueError("Authorized reference fingerprint mismatch")
        self.root=Path(tempfile.mkdtemp(prefix="narration-qa-",dir=build_dir))
        self.report={"status":"REVIEW","production_certified":False,
                     "engine":engine,"reference_voice":self.edge_voice,
                     "scope":"lexical_speaker_similarity_and_technical_mastering"}
        self._write()

    def _write(self):
        (self.root/"gate.json").write_text(json.dumps(self.report,indent=2,allow_nan=False),encoding="utf-8")

    def repair_phrases(self,wavs,sentences):
        from core.voice import _chatterbox_spoken_text, _chatterbox_language_id, _synth_chatterbox, _chatterbox_phrase_signature
        # Compare ASR to the intended spoken text, not to unexpanded acronyms.
        # Regenerate with the original provider input and language, never the ASR output.
        engine=getattr(self,"engine","chatterbox")
        expected=list(sentences) if engine=="edge" else [_chatterbox_spoken_text(s,_chatterbox_language_id(s,self.language)) for s in sentences]
        # The repair adapter receives spoken text. Bind each unique spoken form
        # to its exact original provider input; reject ambiguous mappings.
        original={}
        for s,e in zip(sentences,expected):
            if e in original and original[e]!=s:
                raise ValueError("Ambiguous spoken-text mapping")
            original[e]=s
        # Recovery varies delivery only; provider, voice and intended words stay fixed.
        attempts={}
        def synth(text,language,path):
            if engine=="edge":
                import asyncio
                from core.voice import _synth_edge, _to_wav
                mp3=Path(path).with_suffix(".edge.mp3")
                attempt=attempts.get(text,0)
                rates=("-12%","0%","-18%")
                attempts[text]=attempt+1
                asyncio.run(_synth_edge(original[text],self.edge_voice,rates[attempt % len(rates)],"+0Hz",mp3))
                _to_wav(mp3,Path(path))
                return
            return _synth_chatterbox(original[text],language,path)
        def signature(text,language):
            if engine=="edge":
                return hashlib.sha256(json.dumps(["edge-hindi-v1",self.edge_voice,["-12%","0%","-18%"],"+0Hz",original[text]],ensure_ascii=False).encode("utf-8")).hexdigest()
            return _chatterbox_phrase_signature(original[text],language)
        result=repair([{"audio":str(w),"expected":e} for w,e in zip(wavs,expected)],
                      self.whisper,self.language,self.root/"repair",synth=synth,signature=signature,
                      max_attempts=3 if engine=="edge" else 2)
        self.report["repair_status"]=result["status"]
        self._write()
        if result["status"]!="PASS":
            raise ValueError("Independent narration phrase QA failed")
        ready=self.root/"repair"/"accepted"
        rows=json.loads((ready/"manifest.json").read_text(encoding="utf-8"))
        if len(rows)!=len(sentences):
            raise ValueError("Incomplete accepted phrase manifest")
        paths=[]
        for i,row in enumerate(rows):
            name=f"{i:04d}.wav"
            if row["phrase_index"]!=i or row["expected"]!=expected[i] or row["audio"]!=name:
                raise ValueError("Accepted phrase manifest mismatch")
            path=ready/name
            if digest(path)!=row["audio_sha256"]:
                raise ValueError("Accepted phrase fingerprint mismatch")
            paths.append(path)
        return paths

    def finalize(self,audio):
        duration=probe_streams(audio)["duration_seconds"]
        # The voice API does not receive chapter boundaries. Inspect the
        # entire narration, without claiming chapter-specific certification.
        chapters=[{"chapter":"programme","start":0,"end":duration}]
        speaker=inspect_audio(audio,self.reference,self.reference_hash,chapters,self.speaker)
        self.report["speaker_status"]=speaker["status"]
        (self.root/"speaker.json").write_text(json.dumps(speaker,indent=2,allow_nan=False),encoding="utf-8")
        self._write()
        if speaker["status"]!="MATCH" or speaker.get("audio_sha256")!=digest(audio):
            raise ValueError("Speaker consistency QA requires review")
        mastering=master(audio,self.root/"master")
        self.report["mastering_status"]=mastering["status"]
        self._write()
        if mastering["status"]!="TECHNICAL_PASS":
            raise ValueError("Narration mastering requires review")
        output=self.root/"master"/"master.wav"
        if digest(output)!=mastering.get("output_sha256"):
            raise ValueError("Mastered audio fingerprint mismatch")
        if abs(probe_streams(output)["duration_seconds"]-duration)>.02:
            raise ValueError("Mastering changed narration timing")
        self.report["status"]="TECHNICAL_PASS"
        self.report["audio_sha256"]=digest(output)
        self._write()
        return output
