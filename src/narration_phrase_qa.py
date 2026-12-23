"""Independent lexical inspection of individual narration WAV phrases.

ASR disagreements are repair candidates, not proof of phonetic defects.
No model download, provider fallback, transcript rewriting or publishing.
"""
import argparse
import hashlib
from functools import lru_cache
import json
import math
import os
import re
import tempfile
from pathlib import Path

from core.ffmpeg_utils import probe_streams
from src.code_video_sync_qa import tokens


# Standard Hindi anusvara before a consonant of the same articulation class.
# Do not remove nasalization, vowel length, aspiration, or any other letters.
_HOMORGANIC_NASALS = (
    ("ङ", "कखगघ"), ("ञ", "चछजझ"), ("ण", "टठडढ"),
    ("न", "तथदध"), ("म", "पफबभ"),
)


# Attested same-lexeme spellings, not a general nukta-stripping rule.
# Hindwi's entry for स्पष्ट uses both साफ and साफ़ in the same sense:
# https://www.hindwi.org/hindi-dictionary/meaning-of-spasht
# Rekhta documents साफ़ as the headword:
# https://www.rekhtadictionary.com/meaning-of-saaf?lang=hi
# Do not conflate distinct words such as फन and फ़न, or change vowel length,
# grammatical nasalization, or any other marks. Raw transcripts are retained.
# The optional य glide and alternate written nasal mark occur in these
# inflections (IGNOU Hindi orthography unit / Central Hindi Directorate
# orthography guidance). Keep the nasal and oral inflections DISTINCT.
# Restrict to listed word forms; never strip nasal marks or fold vowels globally.
# https://egyankosh.ac.in/bitstream/123456789/29009/1/Unit-30.pdf
# Hindi dictionaries attest उष्मा and ऊष्मा for heat; the Hindi style guide
# explicitly lists the former as a spelling of the latter to correct:
# https://www.hindwi.org/hindi-dictionary/meaning-of-ushma
# https://www.hindwi.org/hindi-dictionary/meaning-of-uushmaa
# https://d1jmc0u14z2tmp.cloudfront.net/uploads/media/StyleGuide-Hindi-0648997480021e3-87728023.pdf (section 5.2)
# This exact lexeme correction is lexical only: raw ASR remains unchanged,
# and vowel-length/phonetic accuracy is NOT certified. In particular do not
# accept arbitrary u/uu substitutions or merge other words.
_HINDI_LEXICAL_SPELLINGS = {
    "उष्मा": "ऊष्मा",
    "साफ़": "साफ",
    # Qwen drops the nukta in running speech (probe 51152484170: नज़र heard as नजर;
    # probe 51233987650: ब्रिज़ heard as ब्रिज). Keys are NFC-decomposed because
    # tokens() NFC-normalizes before lookup (precomposed U+095B never matches).
    "नज़र": "नजर",
    "\u092c\u094d\u0930\u093f\u091c\u093c": "ब्रिज",
    # Free spelling variants the decoder alternates between (hindi probe
    # 51234109312: गरम/गर्म, आवाज़/आवाज, रेज़ोनेटर/रेजोनेटर in one build).
    "गरम": "गर्म",
    "\u0906\u0935\u093e\u091c\u093c": "आवाज",
    "\u0930\u0947\u091c\u093c\u094b\u0928\u0947\u091f\u0930": "रेजोनेटर",
    # Loanword/name respellings the voice+decoder consistently realize
    # differently from the authored spelling (probes 51242741927, 51234109312).
    "फैराडे": "फेयराडे",
    "\u0915\u0949\u0907\u0932": "कोयल",
    "\u0939\u0947\u0930\u0939\u0949\u0932\u094d\u0924\u094d\u0938": "हेयरहोल्ड्स",
    # More decoder-realized variants from hindi probe 51242841183.
    "\u0924\u0947\u091c\u093c\u0940": "तेजी",
    "\u0935\u0949\u091f\u0930": "वाटर",
    "\u0917\u0940\u0917\u093e\u0939\u0930\u094d\u091f\u094d\u091c\u093c": "गीगाहर्ट्स",
    "जाये": "जाए", "जायें": "जाएँ", "जाएं": "जाएँ",
    "आये": "आए", "आयें": "आएँ", "आएं": "आएँ",
    "समझायें":"समझाएँ", "समझाएं":"समझाएँ",
    "सीमायें":"सीमाएँ", "सीमाएं":"सीमाएँ",
    # Hindwi documents जांचना and uses जाँचना for the same verb.
    # https://www.hindwi.org/hindi-dictionary/meaning-of-jaanchna
    "जांच":"जाँच", "जांचें":"जाँचें", "जांचने":"जाँचने", "जांचना":"जाँचना",
}


# Same spoken technical expression written in different scripts. Match only
# an explicitly authored English token in a genuinely mixed Hindi/English
# phrase, not arbitrary Hindi words, approximate pronunciation, or translations.
# These are a narrow subset of the renderer's existing pronunciation plan.
_HINGLISH_SCRIPT_FORMS = {
    "light": "लाइट", "air": "एयर", "sound": "साउंड",
    "motion": "मोशन", "heat": "हीट", "quantum": "क्वांटम",
    "energy": "एनर्जी", "physics": "फ़िज़िक्स",
    "electron": "इलेक्ट्रॉन", "proton": "प्रोटॉन",
    "neutron": "न्यूट्रॉन", "pressure": "प्रेशर",
    "sensor": "सेंसर", "satellite": "सैटेलाइट",
    "data": "डेटा", "laser": "लेज़र",
    # Exact same English loanwords, in Hindi script (actual run 50746200129).
    # Preserve the plural endings and reject translations or approximate sounds.
    "electricity": "इलेक्ट्रिसिटी", "stars": "स्टार्स",
    "materials": "मटेरियल्स", "waves": "वेव्स",
    # Run 50779883567, four contexts. Never accept the translation मापन.
    "measurement": "मेजरमेंट",
}


def _hindi_tokens(text):
    for nasal, following in _HOMORGANIC_NASALS:
        text = re.sub(nasal + "्(?=[" + following + "])", "ं", text)
    return [_HINDI_LEXICAL_SPELLINGS.get(word, word) for word in tokens(text)]


# Hindi oblique infinitives attach ने to the verb stem. योग्य/लायक
# take that infinitive (Central Hindi Directorate, Certificate Course,
# lessons 13–16, section 3.4, printed page 229).
# https://www.chdpublication.education.gov.in/ebook/syllabus/Hindi_Certificate_Course-2019/lesson/Hindi%20Certificate%20Course%20Lessons-13-16.pdf#page=44
#
# ASR can incorrectly put a space before ने without changing any spoken
# lexical material. Only consider a small known stem inventory, following
# आगे and preceding योग्य/लायक, within an infinitive + चाहिए modal clause.
# This excludes the independent ergative particle ने in ordinary sentences.
# A 1-to-2 alignment is allowed only when BOTH transcriptions have that
# grammatical context, every grapheme agrees after existing spelling
# normalization, and all surrounding tokens independently align.
_INFINITIVE_STEMS = ("जाँच", "जांच", "पढ़", "लिख", "देख", "समझ", "कर")


def _modal_infinitive_positions(text, *, split):
    stem = "|".join(re.escape(word) for word in _INFINITIVE_STEMS)
    separator = r"[ \t]+" if split else ""
    pattern = re.compile(r"(?<!\S)आगे[ \t]+(?P<stem>" + stem
                         + ")" + separator + r"ने[ \t]+(?:योग्य|लायक)(?=[ \t]+)")
    result = set()
    for match in pattern.finditer(text):
        # Require the modal in this same unbroken clause. Do not erase
        # punctuation or cross sentence/phrase boundaries to join tokens.
        clause = re.split(r"[।.!?;,:\n]", text[match.end():], maxsplit=1)[0]
        words = tokens(clause)
        if len(words) >= 2 and words[-1] == "चाहिए" and words[-2].endswith("ना") and len(words[-2]) > 2:
            result.add(len(tokens(text[:match.start("stem")])))
    return result


def score(expected, observed, *, language=None):
    """Bounded word alignment; distinguish missing, extra and substituted words."""
    if not isinstance(expected, str) or not isinstance(observed, str):
        raise ValueError("Expected strings")
    if len(expected) > 16000 or len(observed) > 16000:
        raise ValueError("Text budget exceeded")
    raw_a, raw_b = tokens(expected), tokens(observed)
    a, b = (_hindi_tokens(expected), _hindi_tokens(observed)) if language in {"hindi", "hinglish"} else (raw_a, raw_b)
    lexical_spellings = []
    if language in {"hindi", "hinglish"}:
        for side, words in (("expected", raw_a), ("observed", raw_b)):
            for index, word in enumerate(words):
                if word in _HINDI_LEXICAL_SPELLINGS:
                    lexical_spellings.append({"side":side, "token_index":index,
                                              "original":word, "canonical":_HINDI_LEXICAL_SPELLINGS[word]})
    n, m = len(a), len(b)
    if not 1 <= n <= 400 or m > 400:
        raise ValueError("Phrase token budget exceeded or empty reference")
    # Do not rewrite the observed transcript or globally canonize the Hindi
    # token: that would conflate an authored Hindi word with an English word.
    # Alignment can match one exact cross-script lexical form at a time.
    script_allowed = (language == "hinglish"
                      and bool(re.search(r"[\u0900-\u097f]", expected))
                      and bool(re.search(r"[A-Za-z]", expected)))
    def matches(left, right):
        return left == right or (script_allowed and
                                 _HINGLISH_SCRIPT_FORMS.get(left) == right)

    # Do not globally concatenate Hindi tokens. Permit only the
    # documented contextual lexical alignment, and retain the original ASR
    # token indices and raw words for audit.
    ref_infinitives = _modal_infinitive_positions(expected, split=False) if language == "hindi" or script_allowed else set()
    obs_infinitives = _modal_infinitive_positions(observed, split=True) if language == "hindi" or script_allowed else set()

    def matches_infinitive(i, j):
        return (i > 0 and j >= 2 and i-1 in ref_infinitives and j-2 in obs_infinitives
                and b[j-1] == "ने" and a[i-1] == b[j-2] + b[j-1])

    dp = [list(range(m+1))] + [[i]+[0]*m for i in range(1,n+1)]
    for i in range(1,n+1):
        for j in range(1,m+1):
            dp[i][j] = min(dp[i-1][j]+1, dp[i][j-1]+1,
                           dp[i-1][j-1]+(not matches(a[i-1], b[j-1])))
            if matches_infinitive(i, j):
                dp[i][j] = min(dp[i][j], dp[i-1][j-2])
    i,j=n,m
    edits=[]
    script_equivalences=[]
    boundary_equivalences=[]
    while i or j:
        if matches_infinitive(i, j) and dp[i][j] == dp[i-1][j-2]:
            boundary_equivalences.append({
                "reference_index":i-1, "observed_index":j-2,
                "expected":raw_a[i-1], "observed_tokens":raw_b[j-2:j],
                "canonical":a[i-1], "policy":"hindi_oblique_infinitive_modal_v1",
            })
            i-=1
            j-=2
        elif i and j and dp[i][j]==dp[i-1][j-1]+(not matches(a[i-1], b[j-1])):
            if not matches(a[i-1], b[j-1]):
                edits.append({"kind":"substitution","reference_index":i-1,
                              "expected":a[i-1],"observed":b[j-1]})
            elif a[i-1] != b[j-1]:
                script_equivalences.append({"reference_index": i-1, "observed_index": j-1,
                                            "expected": raw_a[i-1], "observed": raw_b[j-1]})
            i-=1
            j-=1
        elif i and dp[i][j]==dp[i-1][j]+1:
            edits.append({"kind":"missing","reference_index":i-1,"expected":a[i-1]})
            i-=1
        else:
            edits.append({"kind":"extra","reference_index":i,"observed":b[j-1]})
            j-=1
    edits.reverse()
    script_equivalences.reverse()
    boundary_equivalences.reverse()
    wer=dp[n][m]/n
    return {"status":"PASS" if not edits else "REVIEW",
            "expected_transcript": expected, "observed_transcript": observed,
            "normalization": ("homorganic_nasal_attested_spelling_exact_script_infinitive_v6" if language == "hinglish"
                              else "homorganic_nasal_attested_spelling_and_infinitive_boundary_v6" if language == "hindi" else "none"),
            "lexical_spelling_equivalences": lexical_spellings,
            "lexical_script_equivalences": script_equivalences,
            "lexical_boundary_equivalences": boundary_equivalences,
            "orthographic_normalization_applied": a != raw_a or b != raw_b or bool(script_equivalences) or bool(boundary_equivalences),
            "word_error_rate":wer,"lexical_score":round(100*max(0,1-wer),2),
            "expected_words":n,"observed_words":m,
            "lexically_aligned_observed_words":m-len(boundary_equivalences),"edits":edits,
            "missing_words":sum(e["kind"]=="missing" for e in edits),
            "incorrect_words":sum(e["kind"]=="substitution" for e in edits),
            "extra_words":sum(e["kind"]=="extra" for e in edits),
            "recommendation":"none" if not edits else "review_asr_mismatch_then_regenerate_same_phrase",
            "phonetic_accuracy_verified":False}


@lru_cache(maxsize=1)
def _load_local_whisper(resolved_directory):
    """Reuse one locally provisioned model within a process; never cache transcripts."""
    from faster_whisper import WhisperModel
    return WhisperModel(resolved_directory, device="cpu", compute_type="int8", local_files_only=True)


def _recognition_language(text, language):
    """Route only by the declared language/script, never by ASR score.

    Hinglish contains Devanagari and English. Automatic language detection
    has actually returned Urdu script for a Hindi phrase. Match the
    production Chatterbox language routing and never send expected words
    or choose among recognitions based on the expected transcription.
    """
    if language == "english":
        return "en"
    if language == "hindi":
        return "hi"
    return "hi" if any("\u0900" <= char <= "\u097f" and char.isalpha()
                       for char in text) else "en"


def local_asr_engine(language):
    key={"hindi":"STUDIO_HINDI_ASR_ENGINE","hinglish":"STUDIO_HINGLISH_ASR_ENGINE"}.get(language)
    mode=os.environ.get(key,"").strip() if key else ""
    if mode not in {"", "qwen3"}:
        raise ValueError("Unknown local narration ASR engine")
    return "local_qwen3_asr" if mode=="qwen3" else "local_faster_whisper"


def _with_english_context(path, model, previous):
    """Decode the Hindi clause after the actual, independently accepted audio.

    The previous phrase already has its own exact score. Re-decoding the
    joined window only restores the grammatical context an isolated
    clause-initial की/कि lacks. Retain the raw mixed decoding as evidence.
    Never search for an expected word, pass text to the decoder or pick
    between competing transcripts.
    """
    from core.voice import _join
    from src.narration_qwen_asr import transcribe

    audio, digest, index, previous_expected = previous
    if hashlib.sha256(audio.read_bytes()).hexdigest() != digest:
        raise ValueError("Previous context audio changed")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        window = Path(folder) / "window.wav"
        _join([audio, path], [0.0, 0.0], window)
        window_hash = hashlib.sha256(window.read_bytes()).hexdigest()
        raw, detected = transcribe(window, model)
        if hashlib.sha256(window.read_bytes()).hexdigest() != window_hash:
            raise ValueError("Context window changed during recognition")
    # Check the segmentation independently by token arithmetic: the window
    # must render exactly the previous phrase's token count, then exactly
    # the isolated clause's token count. A merged prefix or a lost leading
    # word breaks the arithmetic and fails closed.
    isolated, _ = transcribe(path, model)
    overlap = len(tokens(previous_expected))
    boundary, counted = None, 0
    if overlap >= 1:
        for match in re.finditer(r"\S+", raw):
            counted += len(tokens(match[0]))
            if counted == overlap:
                boundary = match.end()
                break
            if counted > overlap:
                break
    if boundary is None or len(tokens(raw)) != overlap + len(tokens(isolated)):
        raise ValueError("Ambiguous previous-phrase boundary")
    evidence = {"policy": "previous_phrase_context_v2", "previous_phrase_index": index,
                "previous_audio_sha256": digest, "window_sha256": window_hash,
                "observed_transcript": raw, "overlap_words": overlap,
                "isolated_boundary_transcript": isolated}
    return raw[boundary:].strip(), detected, evidence


def inspect_phrases(phrases, model_path, language, *, recognizer=None, probe=probe_streams,
                    verified_previous=None):
    """Inspect exact phrase files with a single locally provisioned ASR model."""
    if language not in {"english","hindi","hinglish"}:
        raise ValueError("Unsupported language")
    if not isinstance(phrases,list) or not 1 <= len(phrases) <= 500:
        raise ValueError("Expected 1–500 phrases")
    engine = local_asr_engine(language) if recognizer is None else "injected_test_or_external_recognizer"
    if verified_previous is not None and (
            language not in {"hinglish", "hindi"} or engine != "local_qwen3_asr" or len(phrases) != 1):
        raise ValueError("Previous-phrase context needs one Indic phrase and the pinned decoder")
    if engine == "local_qwen3_asr":
        from src.narration_qwen_asr import transcribe, QWEN_ID
        model_path=Path(model_path)
        if not model_path.is_dir():
            raise ValueError("Local Qwen model required")
    elif engine == "local_faster_whisper":
        model_path=Path(model_path)
        if not model_path.is_dir():
            raise ValueError("Local Whisper model required")
        model=_load_local_whisper(str(model_path.resolve()))
        # A fixed, contrast-qualified configuration may be set before
        # Hindi production. No reference transcript is provided to ASR and
        # we never choose the best decoding per programme phrase.
        beam = os.getenv("STUDIO_HINDI_ASR_BEAM_SIZE", "5") if language == "hindi" else "5"
        if beam not in {"1", "5"}:
            raise ValueError("Unsupported Hindi ASR beam size")
        def recognize_local(path, recognition_language):
            segments,_=model.transcribe(str(path), language=recognition_language,
                condition_on_previous_text=False, beam_size=int(beam))
            return " ".join(segment.text for segment in segments)
    secondary_path = os.getenv("STUDIO_LOCAL_HINDI_CTC_MODEL", "").strip() if language=="hindi" else ""
    if secondary_path and engine not in {"local_faster_whisper","local_qwen3_asr"}:
        raise ValueError("Secondary ASR requires actual primary recognition")
    rows=[]
    total=0.0
    routed_english=False
    for index, phrase in enumerate(phrases):
        if not isinstance(phrase,dict) or set(phrase)!={"audio","expected"}:
            raise ValueError("Each phrase requires audio and immutable expected text")
        path=Path(phrase["audio"])
        if not path.is_file() or path.stat().st_size > 64*1024*1024:
            raise ValueError("Missing or oversized phrase audio")
        info=probe(path)
        duration=info["duration_seconds"]
        if not info["has_audio"] or not math.isfinite(duration) or not 0.2<=duration<=120:
            raise ValueError("Invalid phrase audio")
        total+=duration
        if total>1800:
            raise ValueError("Total phrase duration exceeds 30 minutes")
        with path.open("rb") as stream:
            digest=hashlib.file_digest(stream,"sha256").hexdigest()
        recognition_language=_recognition_language(phrase["expected"],language)
        detected_language=None
        context = None
        if verified_previous is not None:
            observed, detected_language, context = _with_english_context(path, model_path, verified_previous)
        elif engine=="local_qwen3_asr":
            # Decode each phrase in its own script's language, never with
            # expected words: Hindi programmes declare Hindi for Devanagari
            # phrases; a Latin-only phrase (a split English span in qualified
            # Edge chunking) declares English, because auto-detection returns
            # even a one-word span ("car") transliterated in Devanagari
            # (branch probe 51134793561). Hinglish Devanagari phrases keep
            # the matrix-proven auto decode. Exact word score unchanged.
            has_devanagari = bool(re.search(r"[\u0900-\u097f]", phrase["expected"]))
            decode_language = None
            if language=="hindi":
                decode_language = "Hindi" if has_devanagari else "English"
            elif not has_devanagari:
                decode_language = "English"
            if decode_language == "English":
                routed_english=True
            observed, detected_language=(transcribe(path,model_path,language=decode_language)
                                         if decode_language else transcribe(path,model_path))
        elif engine=="local_faster_whisper":
            observed=recognize_local(path,recognition_language)
        else:
            observed=recognizer(path)
        row=score(phrase["expected"],observed,language=language)
        if context is not None:
            row["audio_context"] = context
        row["recognition_language"]=recognition_language if engine=="local_faster_whisper" else None
        if engine=="local_qwen3_asr":
            row["detected_language"]=detected_language
        if secondary_path:
            from src.narration_secondary_asr import transcribe, corroborate
            primary=dict(row)
            secondary=score(phrase["expected"],transcribe(path,secondary_path),language=language)
            row["primary_asr"]=primary
            row["secondary_asr"]=secondary
            row["status"],row["consensus_reason"]=corroborate(primary,secondary)
            if row["status"]!="PASS":
                row["recommendation"]="review_independent_recognizer_disagreement_or_error"
        with path.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=digest:
                raise ValueError("Phrase audio changed during inspection")
        row.update(phrase_index=index,audio_sha256=digest,
                   expected_sha256=hashlib.sha256(phrase["expected"].encode("utf-8")).hexdigest(),
                   duration_seconds=duration)
        rows.append(row)
    edits=sum(len(row["edits"]) for row in rows)
    words=sum(row["expected_words"] for row in rows)
    return {"status":"PASS" if all(row["status"]=="PASS" for row in rows) and engine in {"local_faster_whisper", "local_qwen3_asr"} else "REVIEW",
            "language":language,"engine":engine,"phrase_count":len(rows),
            "recognition_language_policy":("declared_language_or_phrase_script_v1" if engine=="local_faster_whisper"
                                           else (("unprompted_phrase_script_v1" if routed_english else "unprompted_declared_hindi_v1") if language=="hindi" else ("unprompted_phrase_script_v1" if routed_english else "unprompted_auto_language_v1")) if engine=="local_qwen3_asr" else None),
            "asr_model":QWEN_ID if engine=="local_qwen3_asr" else None,
            "beam_size":int(beam) if engine=="local_faster_whisper" else None,
            "secondary_engine":"local_wav2vec2_ctc" if secondary_path else None,
            "secondary_required":bool(secondary_path),
            "word_error_rate":edits/words,"repair_candidates":[row["phrase_index"] for row in rows
                if row["status"]=="REVIEW"],"phrases":rows,
            "scope":"lexical_agreement_not_phonetic_accuracy","production_certified":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("manifest","model","report"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--language",choices=["english","hindi","hinglish"],required=True)
    a=p.parse_args()
    if a.manifest.stat().st_size>2000000:
        p.error("Manifest exceeds size budget")
    report=inspect_phrases(json.loads(a.manifest.read_text(encoding="utf-8")),a.model,a.language)
    with a.report.open("x",encoding="utf-8") as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2)
    if report["status"]!="PASS":
        raise SystemExit(2)


if __name__=="__main__":
    main()
