"""Opt-in production narration quality gate for the existing voice engine.

Chatterbox, explicit Hindi Edge and fixed Hinglish Edge narration are supported. No provider fallback or publication action.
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


def _phrase_qa_samples(result,unresolved,*,limit=10):
    """Compact expected/observed evidence per unresolved phrase."""
    samples=[]
    for entry in result.get("history",[]):
        if entry.get("phrase_index") not in unresolved or len(samples)>=limit:
            continue
        checked=[a for a in entry.get("attempts",[]) if "qa" in a]
        if not checked:
            continue
        rows=checked[-1]["qa"].get("phrases",[])
        if not rows:
            continue
        expected=str(rows[0].get("expected_transcript",""))[:120]
        observed=str(rows[0].get("observed_transcript",""))[:120]
        if expected or observed:
            # Truncated transcripts hide the differing tokens in
            # long-form phrases (run 51496880318); append the first
            # alignment edits so the annotation pinpoints the diff.
            edits=[]
            for edit in (rows[0].get("edits") or [])[:4]:
                edits.append(f"{edit.get('kind')}:{str(edit.get('expected',''))[:24]!r}->{str(edit.get('observed',''))[:24]!r}")
            suffix=f" edits={edits}" if edits else ""
            samples.append(f"[{entry['phrase_index']}] expected={expected!r} observed={observed!r}{suffix}")
    return samples


def _emit_phrase_annotations(samples):
    """One ::error workflow command per unresolved-phrase sample.

    Printed inside the failing step, these become check-run annotations
    retrievable from the checks API without downloading job logs. Each is
    bounded well under GitHub's 1024-character annotation cap and the total
    stays far below the 50-annotations-per-run limit.
    """
    for sample in samples:
        text=sample.replace("%","%25").replace("\r"," ").replace("\n"," ")
        print(f"::error title=Narration phrase QA::{text[:900]}", flush=True)


def _english_clause_parts(sentences):
    """Use the written pause after a substantial introductory clause.

    Run 50860775101 lost 'When' even after regenerating full sentences.
    Keep the comma in the recording and verify the entire joined WAV.
    """
    parts = []
    for sentence in sentences:
        first, comma, rest = sentence.partition(", ")
        words = first.split()
        if (comma and 3 <= len(words) <= 12 and len(rest.split()) >= 5
                and words[0] in {"When", "While", "If", "As", "Before", "After"}
                and "," not in first and rest == rest.strip()):
            parts.extend([first + ",", rest])
        else:
            parts.append(sentence)
    return parts


# Split only at natural Hindi clause boundaries. This is a delivery variation,
# not an edit of the intended words. A complete sentence or an incomplete
# clause too short to sound natural is otherwise left intact.
_HINDI_CLAUSE_STARTS = frozenset({
    "ताकि", "क्योंकि", "जिससे", "जबकि", "लेकिन", "परंतु", "परन्तु",
    "मगर", "इसलिए", "हालाँकि", "हालांकि",
})


# A complement marker कि and a coordinated clause और are natural
# delivery boundaries only after a finite predication. Unlike a blanket
# split around और, this leaves noun/adjective coordination undisturbed.
_HINDI_FINITE_ENDINGS = frozenset({
    "है", "हैं", "था", "थी", "थे", "थीं", "करें", "रखें", "लिखें",
    "चुनें", "देखें", "बताएँ", "बताएं", "सुनें", "समझें", "जाँचें",
    "जांचें", "पढ़ें", "कीजिए", "रखिए", "लिखिए", "बताइए",
})


def _hindi_clause_parts(sentences):
    parts=[]
    for sentence in sentences:
        words=sentence.split(" ")
        if any(not word for word in words):
            parts.append(sentence)
            continue
        # One bounded split per sentence, keeping at least five words on
        # either side. Prefer a connective over a punctuation-only boundary.
        valid=range(5,len(words)-4)
        cuts=[i for i in valid if words[i].strip(",:;") in _HINDI_CLAUSE_STARTS
              or (words[i].strip(",:;") in {"कि", "और"}
                  and words[i-1].strip(",:;") in _HINDI_FINITE_ENDINGS)]
        if not cuts:
            # A time clause such as "विद्युत पर चर्चा करते समय" can
            # be delivered separately without splitting the noun pair.
            cuts=[i for i in valid if words[i-2:i] == ["करते", "समय"]]
        if not cuts:
            # A temporal adjunct can precede a complete imperative, e.g.
            # "तो उदाहरण या व्याख्या चुनने से पहले | उसका प्रश्न ध्यान से सुनें।"
            cuts=[i for i in valid if words[0] == "तो" and words[i-2:i] == ["से", "पहले"]
                  and words[i-3].endswith("ने")]
        if not cuts:
            cuts=[i for i in valid if words[i-1].endswith((",", ";"))]
        if not cuts:
            # A short attribution can end before the subject. Give the
            # adjective a fresh onset while keeping its noun attached.
            cuts = [i for i in range(3, len(words)-4)
                    if words[i-2:i] == ["के", "अनुसार"] and words[i] in {"नई", "नए", "नया"}]
        if not cuts:
            parts.append(sentence)
            continue
        cut=min(cuts,key=lambda i: (abs(len(words)-2*i),i))
        parts.extend((" ".join(words[:cut])," ".join(words[cut:])))
    return parts


# Real diagnostic 50770013284: complete Madhur sentences at -6% passed all
# four historical stresses and eight contrast positives. Try that exact
# whole-sentence delivery before additional bounded variations.
HINDI_EDGE_REPAIR_RATES = ("-6%", "+0%", "-18%", "-6%")
UNSPLIT_EDGE_RATE = "-12%"


def _latin_clause_parts(sentences):
    """One bounded split per Latin sentence at a comma/semicolon boundary.

    Mirrors _hindi_clause_parts for complete English sentences inside Indic
    productions (run 51315846920): keep at least four words on either side,
    prefer a coordinating conjunction after the punctuation, otherwise the
    most balanced punctuation cut. Parts rejoin byte-for-byte by construction.
    """
    parts = []
    for sentence in sentences:
        words = sentence.split(" ")
        if any(not word for word in words) or len(words) < 9:
            parts.append(sentence)
            continue
        valid = range(4, len(words) - 3)
        cuts = [i for i in valid if words[i - 1].endswith((",", ";"))
                and words[i].strip(",;:").casefold() in {"and", "but", "so", "which", "that"}]
        if not cuts:
            cuts = [i for i in valid if words[i - 1].endswith((",", ";"))]
        if not cuts:
            parts.append(sentence)
            continue
        cut = min(cuts, key=lambda i: (abs(len(words) - 2 * i), i))
        parts.extend((" ".join(words[:cut]), " ".join(words[cut:])))
    return parts


def _focus_parts(source, index):
    """Separate one repeatedly misheard word from its neighbours for delivery.

    Edge words may be isolated even when short (two-part split): a recurrently
    dropped phrase-final particle needs its own prosodic chunk ("keeps them
    up", run 51315846920). Interior short particles remain refused — poor
    standalone TTS inputs.
    """
    from src.code_video_sync_qa import tokens
    words = source.split(" ")
    if (type(index) is not int or not 0 <= index < len(words) or len(words) < 3
            or any(len(tokens(w)) != 1 for w in words)):
        return [source]
    at_edge = index == 0 or index == len(words) - 1
    if len(tokens(words[index])[0]) < (2 if at_edge else 3):
        return [source]
    if at_edge:
        spans = (words[:index + 1], words[index + 1:]) if index == 0 else (words[:index], words[index:])
    else:
        spans = (words[:index], words[index:index + 1], words[index + 1:])
    parts = [" ".join(span) for span in spans if span]
    return parts if " ".join(parts) == source else [source]


def synth_hindi_edge_candidate(source, voice, attempt, output, *, focus=None):
    """One original-text fixed-voice candidate, shared by qualification and production."""
    import asyncio
    from core.voice import _sentences, _join, _synth_edge, _to_wav
    if type(attempt) is not int or not 0 <= attempt < len(HINDI_EDGE_REPAIR_RATES):
        raise ValueError("Hindi Edge candidate budget exhausted")
    if voice not in {"hi-IN-SwaraNeural", "hi-IN-MadhurNeural"}:
        raise ValueError("Known fixed Hindi narrator required")
    output=Path(output)
    from core.edge_delivery import active, phrase
    from core.voice import _contextual_delivery
    cadence = active()
    rate = HINDI_EDGE_REPAIR_RATES[attempt]
    pitch = "+0Hz"
    if cadence:
        base, pitch = phrase(cadence, 1, 3, _contextual_delivery(source)[0])
        # Vary the native rate within a small range and recheck every take.
        rate = f"{max(-3, int(base[:-1]) + (-2, 2, -4, -1)[attempt]):+d}%"
    def generate(text,path):
        # Hindi Edge sometimes substitutes "cruise" for "truce". On the
        # last take only, give it a pronunciation hint in its native script.
        # Keep the English reference and verify the entire recording again.
        if attempt == 3 and source.isascii():
            import re
            text = re.sub(r"(?i)(?<!\S)truce(?=[.,!?]?(?:\s|$))", "ट्रूस", text)
        mp3=Path(path).with_suffix(".edge.mp3")
        try:
            asyncio.run(_synth_edge(text,voice,rate,pitch,mp3))
            _to_wav(mp3,Path(path))
        finally:
            mp3.unlink(missing_ok=True)
    parts=_sentences(source)
    # After two independent rejections at the same position, change its
    # acoustic context. The complete rejoined WAV must still pass exact ASR.
    if attempt == 2 and parts == [source] and focus is not None:
        parts = _focus_parts(source, focus)
        if len(parts) > 1 and not cadence:
            rate = "-6%"
    if attempt==3 and " ".join(parts)==source:
        if any("\u0900" <= ch <= "\u097f" for ch in source):
            parts=_hindi_clause_parts(parts)
        else:
            parts=_latin_clause_parts(parts)
    # Separate the thousands and remainder on the final retry. A decoder
    # hearing 2022 for 2042 must still reject the complete rejoined take.
    if attempt == 3 and parts == [source]:
        # Keep adjacent name components together. Give frequently confused
        # words a clean onset without accepting a different ASR transcript.
        for phrase in ("डॉनल्ड ट्रंप", "डोनाल्ड ट्रंप", "व्हील डिस्क", "सारा राज़"):
            prefix, match, suffix = source.partition(phrase)
            if match and (not prefix or prefix.endswith(" ")) and suffix.startswith(" "):
                parts = [s for s in (prefix.rstrip(), match, suffix.lstrip()) if s]
                break
    if attempt == 3 and parts == [source]:
        import re
        match = re.search(r"(?<!\S)दो ह(?:ज़|ज)ार (?=\S)", source)
        if match:
            parts = [source[:match.end()-1], source[match.end():]]
    if attempt==0 or len(parts)<=1 or " ".join(parts)!=source:
        # A single unsplittable sentence at -6% would duplicate the first
        # Hindi retry or the original Hinglish recording.
        if attempt == 3 and not cadence:
            rate = UNSPLIT_EDGE_RATE
        generate(source,output)
        return {"rate": rate, "part_words": [len(source.split())]}
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        paths=[]
        for i,part in enumerate(parts):
            path=Path(work)/f"{i:03d}.wav"
            generate(part,path);paths.append(path)
        _join(paths,[.12]*(len(paths)-1)+[0.0],output)
    return {"rate": rate, "part_words": [len(p.split()) for p in parts],
            "focus": focus if attempt == 2 else None}


class NarrationGate:
    def __init__(self, build_dir, language, engine):
        from src.narration_hindi_pronunciation import HINGLISH_POLICY, fixed_hinglish_voice
        if engine not in {"chatterbox", "edge"} or (engine == "edge" and language not in {"hindi", "hinglish"}):
            raise ValueError("Unsupported strict narration provider or language")
        mixed = engine == "edge" and language == "hinglish"
        self.engine=engine
        self.edge_voice=None
        if engine == "edge":
            from core.voice import _LAST_EDGE_VOICE
            if _LAST_EDGE_VOICE not in {"hi-IN-MadhurNeural", "hi-IN-SwaraNeural"}:
                raise ValueError("Strict Hindi Edge QA requires a known Hindi stock narrator")
            if mixed and not fixed_hinglish_voice(_LAST_EDGE_VOICE):
                raise ValueError("Strict Hinglish Edge requires a fixed narrator and pronunciation policy")
            self.edge_voice=_LAST_EDGE_VOICE
            if os.environ.get("STUDIO_SPEAKER_REFERENCE_VOICE") != self.edge_voice:
                raise ValueError("Reference voice must match the selected Hindi provider voice")
        self.hindi_pronunciation_policy=os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY","").strip() if engine=="edge" else None
        self.language=language
        from src.narration_phrase_qa import local_asr_engine
        self.asr_engine=local_asr_engine(language)
        if mixed and self.asr_engine != "local_qwen3_asr":
            raise ValueError("Fixed Hinglish Edge requires independent Qwen ASR")
        model_key="STUDIO_LOCAL_QWEN_ASR_MODEL" if self.asr_engine=="local_qwen3_asr" else "STUDIO_LOCAL_WHISPER_MODEL"
        self.whisper=Path(os.environ[model_key]).resolve()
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
                     "lexical_asr_engine":self.asr_engine,"hindi_pronunciation_policy":self.hindi_pronunciation_policy,
                     "hinglish_edge_policy":HINGLISH_POLICY if mixed else None,
                     "scope":"lexical_speaker_similarity_and_technical_mastering"}
        if self.asr_engine=="local_qwen3_asr":
            from src.narration_qwen_asr import QWEN_ID
            self.report["lexical_asr_model"]=QWEN_ID
        self._write()

    def _write(self):
        (self.root/"gate.json").write_text(json.dumps(self.report,indent=2,allow_nan=False),encoding="utf-8")

    def publish_report(self):
        """Mirror the verdict to the path production consumers already look for.

        Audit 01 found this report orphaned twice over. `self.root` is a
        randomized temp directory (`mkdtemp(prefix="narration-qa-")`), while
        `core/production_package.py:959` loads `narration_qa.json` /
        `qa/narration_qa.json` and `scripts/ci/persist_build_evidence.py` ships
        that name — so nothing ever wrote it, `natural_voiceover` scored
        "unmeasured: no narration QA report provided" on every build (15 of 100
        points forfeited by an artefact that did exist), and the only live record
        of the gate that blocked six days of General Shorts builds was a temp
        directory nobody read.

        The second mismatch is vocabulary: this gate reports `TECHNICAL_PASS` and
        speaker `MATCH`, but `_score_natural_voiceover` accepts only
        PASS/REVIEW/FAIL and halves the score for any speaker status that is not
        "PASS". Publishing the raw report would therefore have registered a
        passing gate as unmeasured, and a MATCHING speaker as a penalty. Both are
        translated here, never invented: each mapped value is guarded by the
        raise that already makes it unreachable in a failing build, and the
        original tokens plus the pre-repair unresolved indices stay in the payload
        so the audit trail is complete.
        """
        build_dir = self.root.parent
        lexical = self.report.get("repair_status")
        technical = self.report.get("status")
        # A returned gate is, by construction of repair_phrases/finalize, a gate
        # whose accepted phrases each verified word_error_rate == 0
        # (src/narration_phrase_repair.py:107-108) with speaker MATCH and
        # mastering TECHNICAL_PASS; anything else raised before this point.
        passed = lexical == "PASS" and technical == "TECHNICAL_PASS" \
            and self.report.get("speaker_status") == "MATCH" \
            and self.report.get("mastering_status") == "TECHNICAL_PASS" \
            and not self.report.get("unresolved_phrase_indices") \
            and not self.report.get("uninspected_phrase_count")
        summary = dict(self.report)
        summary.update({
            "status": "PASS" if passed else ("REVIEW" if lexical in {"PASS", "REVIEW"} else "FAIL"),
            "word_error_rate": 0.0 if passed else None,
            "word_error_rate_basis": ("accepted_phrases_verified_zeroWER" if passed
                                      else "not_estimated"),
            # `_score_natural_voiceover` reads `speaker_status` FIRST and halves
            # the category for anything that is not "PASS", so the contract field
            # has to live under that name; the gate's own token is kept beside it.
            "speaker_status": "PASS" if self.report.get("speaker_status") == "MATCH"
                              else (self.report.get("speaker_status") or "REVIEW"),
            "speaker_gate_status": self.report.get("speaker_status"),
            "technical_status": technical,
            "lexical_gate_status": lexical,
            "human_listening_review_required": True,
            "published_from": str(self.root/"gate.json"),
        })
        destination = build_dir/"qa"/"narration_qa.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")
        return destination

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
        # Each bounded candidate retains the original provider, speaker and words.
        # Try stronger text conditioning, shorter complete sentences and varied
        # delivery. The whole reconstructed original phrase is still checked
        # by independent ASR, not only its easier component sentences.
        from core.voice import _sentences, _join
        attempts={}
        edge_rates=HINDI_EDGE_REPAIR_RATES
        # Only explicit Hindi Edge gets the additional clause-level recovery;
        # already-passing phrases never pay for it, and Chatterbox stays at 3.
        max_attempts=4 if engine=="edge" and self.language=="hindi" else 3
        chatterbox_delivery=((0.50, 0.35), (0.65, 0.40), (0.40, 0.30))

        def synth(text,language,path,*,focus=None):
            key=(text,str(path))
            attempt=attempts.get(key,0)
            attempts[key]=attempt+1
            if attempt >= max_attempts:
                raise ValueError("Narration repair exhausted")
            source=original[text]
            if engine=="edge":
                # Preserve the three-attempt Hinglish budget and final clause retry.
                candidate = attempt + 1 if language == "hinglish" else attempt
                return synth_hindi_edge_candidate(source,self.edge_voice,candidate,path,focus=focus)
            def generate(part, output):
                cfg, exaggeration=chatterbox_delivery[attempt]
                _synth_chatterbox(part,language,output,
                                  repair_cfg_weight=cfg,repair_exaggeration=exaggeration)
            parts=_sentences(source)
            if attempt == 2 and " ".join(parts) == source:
                if language == "hinglish":
                    parts = _hindi_clause_parts(parts)
                elif language == "english":
                    parts = _english_clause_parts(parts)
            if attempt == 0 or len(parts) <= 1 or " ".join(parts) != source:
                # Never drop punctuation/words or split a source that cannot
                # be reconstructed byte-for-byte.
                generate(source, path)
                return {"part_words": [len(source.split())], "delivery": chatterbox_delivery[attempt]}
            with tempfile.TemporaryDirectory(dir=Path(path).parent) as work:
                wavs=[]
                for i, part in enumerate(parts):
                    item=Path(work)/f"{i:03d}.wav"
                    generate(part,item)
                    wavs.append(item)
                # Standard narration join with a normal inter-sentence pause;
                # no duration stretching or reference text substitution.
                _join(wavs,[.12]*(len(wavs)-1)+[0.0],Path(path))
                return {"part_words": [len(p.split()) for p in parts], "delivery": chatterbox_delivery[attempt]}

        repair_policy = ("whole_then_sentences_then_clauses"
                         if engine == "edge" or self.language in {"english", "hinglish"}
                         else "whole_then_sentences")

        def signature(text,language):
            policy=["bounded-phrase-repair-v11","strict-original-text",max_attempts,
                    repair_policy]
            if engine=="edge":
                pronunciation_policy=os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY","").strip()
                if pronunciation_policy!=getattr(self,"hindi_pronunciation_policy",pronunciation_policy):
                    raise ValueError("Fixed Hindi pronunciation policy changed")
                identity=[self.edge_voice,edge_rates,UNSPLIT_EDGE_RATE,"+0Hz",pronunciation_policy,original[text]]
                from core.edge_delivery import active
                if active():
                    identity.extend(["edge-format-cadence-v2", active()])
                if self.language == "hinglish":
                    from src.narration_hindi_pronunciation import HINGLISH_POLICY, fixed_hinglish_voice
                    if not fixed_hinglish_voice(self.edge_voice):
                        raise ValueError("Fixed Hinglish voice policy changed")
                    identity.append(HINGLISH_POLICY)
            else:
                identity=[_chatterbox_phrase_signature(original[text],language),chatterbox_delivery]
                if language == "english":
                    identity.append("english-introductory-clause-v1")
            return hashlib.sha256(json.dumps([policy,identity],ensure_ascii=False).encode("utf-8")).hexdigest()
        self.report["repair_policy"]=repair_policy
        self.report["repair_max_attempts"]=max_attempts
        # PN-016 must expose all failed positions in one run. Keep the
        # production fail-fast policy for unrelated long-form renders.
        full_scan = os.getenv("STUDIO_PN016_FULL_SCAN") == "1"
        stop_on_unresolved=len(sentences)>80 and not full_scan
        self.report["stop_on_unresolved"]=stop_on_unresolved
        self._write()
        def checkpoint(index, candidate, verified_hash):
            from core import edge_checkpoint
            from core.voice import _prosody
            sentence = sentences[index]
            rate, pitch = _prosody(index, len(sentences), sentence)
            key = edge_checkpoint.location(self.language, self.edge_voice, sentence, rate, pitch)
            edge_checkpoint.save(key, candidate, verified_hash)

        cache_enabled = engine == "edge" and os.getenv("STUDIO_EDGE_CACHE")
        try:
            result=repair([{"audio":str(w),"expected":e} for w,e in zip(wavs,expected)],
                          self.whisper,self.language,self.root/"repair",synth=synth,signature=signature,
                          max_attempts=max_attempts,stop_on_unresolved=stop_on_unresolved,
                          target_repeated_errors=engine=="edge",
                          **({"checkpoint": checkpoint} if cache_enabled else {}))
        finally:
            if getattr(self,"asr_engine",None)=="local_qwen3_asr":
                from src.narration_qwen_asr import close_worker
                close_worker()
        self.report["repair_status"]=result["status"]
        self.report["unresolved_phrase_indices"]=result.get("unresolved",[])
        self.report["uninspected_phrase_count"]=len(result.get("uninspected",[]))
        self._write()
        if result["status"]!="PASS":
            # Bounded, retrievable evidence: one ::error workflow command per
            # unresolved phrase, each inside GitHub's 1024-character
            # annotation cap. A single combined annotation truncates
            # (run 51569346868: only samples [0]/[6] of six unresolved
            # phrases survived in the check-run output, and job logs sit on
            # the blocked log host). The gate still fails.
            unresolved=self.report['unresolved_phrase_indices']
            samples=_phrase_qa_samples(result,unresolved,limit=10)
            _emit_phrase_annotations(samples)
            detail=""
            if samples:
                detail="; unresolved_samples: " + "; ".join(samples[:2])
            raise ValueError(f"Independent narration phrase QA failed: unresolved={self.report['unresolved_phrase_indices']}, "
                             f"uninspected={self.report['uninspected_phrase_count']}{detail}")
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
        # Last step: publish only once every check above has passed, so the
        # scorecard can never observe a verdict the gate did not actually grant.
        self.publish_report()
        return output
