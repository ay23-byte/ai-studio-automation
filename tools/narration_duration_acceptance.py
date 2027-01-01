"""PN-016: real production narration duration acceptance, never a release action.

A controlled synthetic teaching corpus tests speech, not factual/media acceptance.
Each case uses core.voice.synthesise with its actual strict production gate.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
from src.narration_hindi_pronunciation import HINGLISH_POLICY, HINGLISH_VOICE, conditional_phrases
from tools.narration_hindi_qualification import qualify_qwen, valid_qwen_selection, provider_for_voice
import re
import shutil
import subprocess
import sys

LANGUAGES = ("english", "hindi", "hinglish")
MINUTES = (1, 5, 10, 15, 20, 30)
MAX_DURATION_ATTEMPTS = 3
TOPICS = (
    ("light", "प्रकाश"), ("sound", "ध्वनि"), ("motion", "गति"),
    ("heat", "ऊष्मा"), ("energy", "ऊर्जा"), ("water", "जल"),
    ("air", "वायु"), ("plants", "पौधे"), ("stars", "तारे"),
    ("gravity", "गुरुत्वाकर्षण"), ("waves", "तरंगें"), ("time", "समय"),
    ("electricity", "विद्युत"), ("magnets", "चुंबक"), ("materials", "पदार्थ"),
    ("the ocean", "महासागर"), ("the sky", "आकाश"), ("the moon", "चंद्रमा"),
    ("the Earth", "पृथ्वी"), ("the atmosphere", "वायुमंडल"),
    ("the climate", "जलवायु"), ("the Solar System", "सौरमंडल"),
    ("measurement", "मापन"), ("the laboratory", "प्रयोगशाला"),
)
PATTERNS = (
    ("To understand {t}, begin with a careful observation and write down exactly what you notice.",
     "{t} को समझने के लिए पहले ध्यान से निरीक्षण करें और अपने अनुभव को स्पष्ट शब्दों में लिखें।"),
    ("A useful question about {t} helps us distinguish an observation from a possible explanation.",
     "{t} के बारे में एक अच्छा प्रश्न हमें अवलोकन और संभावित व्याख्या में अंतर करना सिखाता है।"),
    ("When studying {t}, compare the results with earlier observations before you draw a conclusion.",
     "{t} का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।"),
    ("Keep a clear record of your observations of {t}, so that another student can review them.",
     "{t} के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।"),
    ("Imagine explaining {t} to a younger student, and choose an example that would help make the idea clear.",
     "कल्पना करें कि आप किसी छोटे विद्यार्थी को {t} समझा रहे हैं और उसकी सहायता के लिए एक उपयोगी उदाहरण चुनिए।"),
    ("Our understanding of {t} improves when we notice uncertainty and consider alternative explanations.",
     "{t} की समझ तब बेहतर होती है जब हम अनिश्चितता पहचानते हैं और दूसरी व्याख्याओं पर विचार करते हैं।"),
    ("In a lesson about {t}, a simple drawing can help connect the words to the observation.",
     "{t} के पाठ में एक सरल चित्र शब्दों को अवलोकन से जोड़ने में हमारी सहायता कर सकता है।"),
    ("A discussion about {t} should separate what we know from what we still need to investigate.",
     "{t} पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।"),
    ("Pause for a moment and consider how you would describe {t} without using unfamiliar technical words.",
     "एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप {t} का वर्णन कैसे करेंगे।"),
    ("For a study of {t}, organize your notes in a logical order and check the details again.",
     "{t} के अध्ययन में अपने नोट्स को तार्किक क्रम में रखें और सभी विवरण फिर से जाँचें।"),
    ("If a classmate asks about {t}, listen to the question before choosing an example or an explanation.",
     "यदि कोई सहपाठी {t} पर प्रश्न पूछे तो उदाहरण या व्याख्या चुनने से पहले उसका प्रश्न ध्यान से सुनें।"),
    ("As you explore {t}, explain why a prediction differs from a result that was directly observed.",
     "{t} के अध्ययन में समझाएँ कि कोई पूर्वानुमान प्रत्यक्ष रूप से देखे गए परिणाम से कैसे अलग होता है।"),
    ("A thoughtful review of {t} includes checking whether we interpreted the evidence correctly.",
     "{t} की विचारपूर्ण समीक्षा में यह जाँचना शामिल है कि हमने प्रमाण की सही व्याख्या की है या नहीं।"),
    ("For a presentation about {t}, establish the main idea before adding examples and supporting details.",
     "{t} पर प्रस्तुति में उदाहरण और सहायक विवरण जोड़ने से पहले मुख्य विचार को स्पष्ट करें।"),
    ("A learner exploring {t} can ask a precise question and then explain how evidence could answer it.",
     "{t} को समझने वाला विद्यार्थी सटीक प्रश्न पूछ सकता है और बता सकता है कि प्रमाण उसका उत्तर कैसे देंगे।"),
    ("At the end of a lesson about {t}, summarize the key ideas in your own words.",
     "{t} का पाठ पूरा करने के बाद मुख्य विचारों का सार अपने शब्दों में बताइए।"),
)
# Extra original, topic-bound sentences are used only after the initial
# corpus is exhausted. This keeps short-case sizing stable while supplying
# enough distinct words for the fastest allowed 30-minute calibration.
EXTENDED_PATTERNS = (
    ("Before presenting a conclusion about {t}, explain how your observations were collected, which details were significant, and what questions you would investigate next.",
     "{t} पर निष्कर्ष प्रस्तुत करने से पहले समझाइए कि अवलोकन कैसे किए गए, कौन से विवरण महत्वपूर्ण थे और आप आगे किन प्रश्नों की जाँच करना चाहेंगे।"),
    ("To prepare a clear explanation of {t}, arrange the ideas in a meaningful sequence, connect each example to the central question, and review the supporting evidence.",
     "{t} की स्पष्ट व्याख्या तैयार करने के लिए विचारों को उचित क्रम में रखें, हर उदाहरण को मुख्य प्रश्न से जोड़ें और सहायक प्रमाणों की समीक्षा करें।"),
    ("In a classroom discussion of {t}, ask each participant to describe one observation, explain the reasoning behind an interpretation, and consider a different point of view.",
     "{t} पर कक्षा में चर्चा करते समय हर विद्यार्थी से एक अवलोकन बताने, अपनी व्याख्या के पीछे का तर्क समझाने और किसी अलग दृष्टिकोण पर विचार करने को कहें।"),
    ("While making a diagram about {t}, choose labels carefully, explain what each part represents, and check that the illustration communicates the same meaning as your written description.",
     "{t} के बारे में चित्र बनाते समय संकेतों को सावधानी से चुनिए, हर भाग का अर्थ समझाइए और जाँचिए कि चित्र तथा लिखित विवरण एक ही विचार व्यक्त करते हैं।"),
    ("When you encounter an unfamiliar statement about {t}, identify the main claim, look for the source of its evidence, and distinguish a reliable explanation from an unsupported guess.",
     "{t} के बारे में कोई अपरिचित कथन मिलने पर उसके मुख्य दावे को पहचानें, प्रमाण का स्रोत खोजें और विश्वसनीय व्याख्या को बिना आधार के अनुमान से अलग करें।"),
    ("At the beginning of a practical lesson on {t}, record the question you want to answer and decide which observations will help you evaluate the possible explanations.",
     "{t} पर व्यावहारिक पाठ शुरू करते समय वह प्रश्न लिखें जिसका उत्तर पाना चाहते हैं और तय करें कि कौन से अवलोकन संभावित व्याख्याओं का मूल्यांकन करने में सहायक होंगे।"),
    ("An explanation of {t} becomes easier to follow when you define important terms in plain language, provide a relevant illustration, and connect the details to the original question.",
     "{t} की व्याख्या समझना आसान हो जाता है जब महत्वपूर्ण शब्दों की सरल परिभाषा दी जाती है, उचित उदाहरण प्रस्तुत किया जाता है और विवरण मूल प्रश्न से जोड़े जाते हैं।"),
    ("If you are reviewing notes about {t} after a lesson, check whether every conclusion has a clear reason and identify the questions that remain unanswered.",
     "{t} का पाठ पूरा करने के बाद नोट्स की समीक्षा करते समय जाँचिए कि हर निष्कर्ष का स्पष्ट कारण है या नहीं और उन प्रश्नों को पहचानिए जिनका उत्तर अभी नहीं मिला।"),
    ("For a collaborative investigation of {t}, agree on the terms you will use, compare explanations fairly, and document the evidence that supports or challenges each idea.",
     "{t} की सामूहिक जाँच के लिए उपयोग किए जाने वाले शब्दों पर सहमति बनाएं, व्याख्याओं की निष्पक्ष तुलना करें और प्रत्येक विचार के पक्ष या विपक्ष में प्रमाण लिखें।"),
    ("When planning a demonstration of {t}, state the purpose clearly, describe what the audience should notice, and explain how the observed result relates to the original question.",
     "{t} का प्रदर्शन तैयार करते समय उद्देश्य स्पष्ट बताइए, समझाइए कि दर्शकों को किन बातों पर ध्यान देना है और परिणाम का मूल प्रश्न से संबंध बताइए।"),
    ("To reflect on your study of {t}, consider which ideas became clearer, which observations raised new questions, and which explanations would benefit from additional evidence.",
     "{t} के अध्ययन पर विचार करते समय सोचिए कि कौन से विचार स्पष्ट हुए, किन अवलोकनों ने नए प्रश्न उठाए और किन व्याख्याओं के लिए अधिक प्रमाण चाहिए।"),
    ("A careful summary of {t} should bring together the main observations, the reasoning used to interpret them, and the limits that still apply to your conclusion.",
     "{t} के सावधानीपूर्ण सार में मुख्य अवलोकन, उनकी व्याख्या के लिए इस्तेमाल किया गया तर्क और निष्कर्ष पर लागू होने वाली सीमाएँ एक साथ स्पष्ट होनी चाहिए।"),
)
ANCHOR = {
    "english": "The natural world gives us many opportunities to learn. We can observe carefully and ask thoughtful questions about the evidence. Every discovery helps us understand the world around us.",
    "hindi": "प्रकृति हमें सीखने के अनेक अवसर देती है। हम ध्यान से निरीक्षण करते हैं और नए प्रश्न पूछते हैं। हर नई खोज हमें अपने आसपास की दुनिया समझने में सहायता करती है।",
    "hinglish": "आज हम प्रकृति से सीखने के बारे में बात करेंगे। Every observation helps us understand the world. हम ध्यान से निरीक्षण करते हैं। Scientists ask questions and examine the evidence.",
}
ENGINES = {"english": "chatterbox", "hindi": "edge", "hinglish": "edge"}


# Choose the recognizer by language before inspecting any programme audio.
# The published Hindi model is fine-tuned on Hindi speech; no reference text
# or ASR outcome is supplied to the recognizer. Other cases keep their model.
from src.narration_qwen_asr import QWEN_ID, QWEN_MODEL, QWEN_REVISION

GENERAL_ASR = "Systran/faster-whisper-large-v3"
HINDI_ASR = "ARTPARK-IISc/whisper-large-v3-vaani-hindi"
HINDI_ASR_REVISION = "63b5cc7c542373350b6be1d8f8823291dce54b26"


def primary_asr_id(language):
    return QWEN_ID if language in {"hindi","hinglish"} else GENERAL_ASR


# The live 4.9.4 converter rejected --load_as_float16. Keep only options
# supported by its actual CLI, and verify the installed interface before
# spending bandwidth/download time on the checkpoint.
_CONVERTER = "ct2-transformers-converter"
_CONVERTER_OPTIONS = {"--model", "--output_dir", "--quantization", "--copy_files"}


def check_hindi_converter():
    response = subprocess.run([_CONVERTER, "--help"], check=True, capture_output=True,
                              text=True, timeout=30)
    help_text = response.stdout + response.stderr
    flags = set(re.findall(r"--[A-Za-z][A-Za-z0-9_-]*", help_text))
    missing = sorted(_CONVERTER_OPTIONS - flags)
    if missing or not re.search(r"\bint8\b", help_text):
        raise RuntimeError(f"Installed Hindi ASR converter is incompatible: missing {missing or ['int8']}")


def provision_primary_asr(language, root, download):
    """Prepare a fixed local model; never choose the decoder by its score."""
    if language == "hinglish":
        return download(QWEN_MODEL, revision=QWEN_REVISION,
                        allow_patterns=["*.json", "*.safetensors", "merges.txt"])
    if language != "hindi":
        return download(GENERAL_ASR)
    # Convert official safetensors locally rather than trusting a third-party
    # converted binary. Use an isolated process to release conversion memory.
    check_hindi_converter()
    source = Path(download(HINDI_ASR, revision=HINDI_ASR_REVISION,
                           allow_patterns=["*.json", "*.txt", "*.safetensors"]))
    converted = Path(root)/"hindi-whisper-ct2"
    subprocess.run([_CONVERTER, "--model", str(source),
                    "--output_dir", str(converted), "--quantization", "int8",
                    "--copy_files", "preprocessor_config.json"], check=True, timeout=1800)
    # The pinned model has vocab/merges but no tokenizer.json. Serialize its
    # own fast tokenizer so faster-whisper never needs a network fallback.
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(str(source), use_fast=True,
                                               local_files_only=True, trust_remote_code=False)
    if not tokenizer.is_fast:
        raise ValueError("Hindi ASR model requires its local fast tokenizer")
    tokenizer.backend_tokenizer.save(str(converted/"tokenizer.json"))
    for name in ("model.bin", "config.json", "tokenizer.json", "preprocessor_config.json"):
        path = converted/name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing local Hindi ASR asset: {name}")
    return str(converted)


def provision_matrix_asr(language, root, download, *, qwen=None):
    if language in {"hindi","hinglish"}:
        from tools.narration_model_cache import provision_qwen
        qwen = qwen or provision_qwen
        return qwen(offline=os.environ.get("STUDIO_QWEN_CACHE_ONLY") == "1")
    return provision_primary_asr(language,root,download)


# Fixed grammar, never an ASR-conditioned choice. The English topic
# list contains five plural nouns, and Hindi uses different direct/oblique
# plural forms before a postposition (Central Hindi Directorate lesson
# 5–8, §2.1). Retain every topic, template and order; the direct plural
# remains present in the direct-object template.
# https://www.chdpublication.education.gov.in/ebook/syllabus/Hindi_Certificate_Course-2019/lesson/Hindi%20Certificate%20Course%20Lessons-05-08.pdf#page=60
_HINDI_PLURAL_OBLIQUE = {
    "पौधे":"पौधों", "तारे":"तारों", "तरंगें":"तरंगों",
    "चुंबक":"चुंबकों", "पदार्थ":"पदार्थों",
}


def corpus_sentences(language):
    """Deterministic grammatical corpus order, independent of ASR results."""
    if language not in LANGUAGES:
        raise ValueError("Unsupported corpus language")
    for bank in (PATTERNS, EXTENDED_PATTERNS):
        for row in range(len(TOPICS)):
            for index, pattern in enumerate(bank):
                topic_index = (row + index) % len(TOPICS)
                variant = int(language == "hindi" or (language == "hinglish" and (index + row) % 2 == 0))
                mixed_term = language == "hinglish" and variant == 1 and (index + topic_index) % 3 == 0
                template = pattern[variant]
                topic = TOPICS[topic_index][0 if mixed_term else variant]
                if variant == 1 and re.search(r"\{t\} (?:को|के|का|की|पर|से|में|तक)(?: |$)", template):
                    topic = _HINDI_PLURAL_OBLIQUE.get(topic, topic)
                yield template.format(t=topic)


def corpus(language, minutes, words_per_minute):
    # This is an input for duration sizing, not a professional voice score.
    # The old arbitrary 65-WPM cutoff rejected a real 63.304 effective WPM
    # calibration even though the measured reference was within its budget.
    if (language not in LANGUAGES or minutes not in MINUTES
            or type(words_per_minute) not in (int, float)
            or not math.isfinite(words_per_minute) or words_per_minute <= 0):
        raise ValueError("Invalid duration case or calibration rate")
    target = minutes * words_per_minute * .95
    if not math.isfinite(target):
        raise ValueError("Invalid calibrated word target")
    # Choose the nearest whole-sentence prefix by duration estimate only.
    # The fixed grammar-aware corpus ordering never changes at runtime; no
    # skipping a difficult sentence, padding, looping, stretching, or ASR selection.
    sentences, count = [], 0
    for text in corpus_sentences(language):
        next_count = count + len(text.split())
        if sentences and next_count >= target:
            if next_count - target < target - count:
                sentences.append(text)
            if len(sentences) > 500:
                raise ValueError("Calibrated corpus exceeds phrase inspection budget")
            return " ".join(sentences)
        sentences.append(text)
        count = next_count
        if count >= target:
            return " ".join(sentences)
        if len(sentences) >= 500:
            raise ValueError("Calibrated corpus exceeds phrase inspection budget")
    raise ValueError("Controlled corpus is too small for calibrated target")


class DurationOutOfRange(ValueError):
    """A real, otherwise fully validated programme missed its duration window."""
    def __init__(self, measured, target):
        self.measured = measured
        self.target = target
        super().__init__(f"Measured narration duration {measured:.2f}s outside acceptance for {target}s")


def resized_corpus(language, minutes, script, measured, attempted):
    """Select a different contiguous prefix using measured duration only.

    No phrase can be excluded based on lexical QA. A previous complete
    programme must already have passed the provider/content/timing and
    technical checks. Resize toward the middle of the unchanged window
    (95% for 30 minutes to leave room below the absolute 1800s cap).
    """
    target = minutes * 60
    if not math.isfinite(measured) or measured <= 0:
        raise ValueError("Invalid measured programme pace")
    if .9 * target <= measured <= min(1.1 * target, 1800):
        raise ValueError("Programme already meets duration")
    from itertools import islice
    sentences = list(islice(corpus_sentences(language), 500))
    current = len(script.split())
    desired = current * (target * (.95 if minutes == 30 else 1.0)) / measured
    short = measured < .9 * target
    count = 0
    options = []
    prefix = []
    attempted = set(attempted)
    for sentence in sentences:
        prefix.append(sentence)
        count += len(sentence.split())
        if (short and count <= current) or (not short and count >= current):
            continue
        candidate = " ".join(prefix)
        if candidate not in attempted:
            options.append((abs(count-desired), count, candidate))
    if not options:
        raise ValueError("No unused whole-sentence prefix within duration sizing budget")
    return min(options)[2]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_hinglish_voice(report):
    if (report.get("voice") != HINGLISH_VOICE or report.get("configured_voice") != HINGLISH_VOICE
            or report.get("voice_changed") is not False
            or report.get("hinglish_edge_policy") != HINGLISH_POLICY
            or report.get("hindi_pronunciation_policy") != "nasal-mark"):
        raise ValueError("Hinglish narration changed its fixed narrator or pronunciation policy")


def verify_narration_evidence(report, language, script, audio, duration, timings, *, hindi_selection=None):
    if language == "hindi" and not valid_qwen_selection(hindi_selection):
        raise ValueError("Hindi narration requires its qualified configuration")
    provider = provider_for_voice(hindi_selection["voice"]) if language == "hindi" else ENGINES[language]
    if (report.get("actual_engine") != provider
            or report.get("requested_engine") != provider
            or report.get("language") != language
            or report.get("fallback_reason") is not None
            or report.get("text_sha256") != hashlib.sha256(script.encode()).hexdigest()
            or report.get("audio_sha256") != digest(audio)):
        raise ValueError("Provider, immutable script or audio evidence mismatch")
    gate = report.get("strict_narration_qa") or {}
    if (gate.get("status"), gate.get("repair_status"), gate.get("speaker_status"),
            gate.get("mastering_status"), gate.get("audio_sha256")) != (
            "TECHNICAL_PASS", "PASS", "MATCH", "TECHNICAL_PASS", digest(audio)):
        raise ValueError("Strict production narration gates did not all pass")
    if language in {"hindi","hinglish"} and (gate.get("lexical_asr_engine"), gate.get("lexical_asr_model")) != ("local_qwen3_asr", QWEN_ID):
        raise ValueError("Hindi/Hinglish acceptance requires the pinned independent Qwen ASR")
    if language == "hinglish":
        verify_hinglish_voice(report)
        if (gate.get("reference_voice") != HINGLISH_VOICE
                or gate.get("hinglish_edge_policy") != HINGLISH_POLICY
                or gate.get("hindi_pronunciation_policy") != "nasal-mark"):
            raise ValueError("Hinglish gate must use the fixed speaker reference and policy")
    if language == "hindi":
        if (not valid_qwen_selection(hindi_selection)
                or report.get("voice") != hindi_selection["voice"]
                or report.get("configured_voice") != hindi_selection["voice"]
                or report.get("voice_changed") is not False
                or gate.get("reference_voice") != (hindi_selection["voice"] if provider == "edge" else None)
                or report.get("hindi_pronunciation_policy") != hindi_selection["pronunciation_policy"]
                or gate.get("hindi_pronunciation_policy") != hindi_selection["pronunciation_policy"]):
            raise ValueError("Hindi narration did not use its prequalified fixed voice")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid measured programme duration")
    if not timings or len(timings) != report.get("chunk_count"):
        raise ValueError("Missing repaired-phrase timing coverage")
    end = 0.0
    for start, stop, text in timings:
        if not (math.isfinite(start) and math.isfinite(stop)
                and start >= end - .001 and stop > start and text.strip()):
            raise ValueError("Non-monotonic or invalid phrase timings")
        end = stop
    if " ".join(text for _, _, text in timings) != " ".join(script.split()):
        raise ValueError("Phrase timings do not preserve the complete immutable script")
    if abs(end - duration) > max(.35, duration*.01):
        raise ValueError("Phrase timings do not cover the actual narration")
    return {"audio_sha256": digest(audio), "duration_seconds": duration,
            "lexical": "PASS", "speaker": "MATCH", "mastering": "TECHNICAL_PASS",
            "provider": provider}


def verify_case(report, language, minutes, script, audio, duration, timings, *, hindi_selection=None):
    # All full-duration cases retain precisely the original duration window.
    verified = verify_narration_evidence(report, language, script, audio, duration, timings,
                                         hindi_selection=hindi_selection)
    target = minutes * 60
    if not .9 * target <= duration <= min(1.1 * target, 1800):
        raise DurationOutOfRange(duration, target)
    return verified


# Reference length is a speaker-encoder constraint, NOT a programme duration
# constraint. Select from fixed, complete anchors using measured duration,
# broad non-pathological pace and (for Hinglish) independent exact lexical
# evidence, never by programme speaker score. Retain each actual candidate.
_SHORT_REFERENCE = {
    "english": "The natural world gives us many opportunities to learn. We can observe carefully and ask thoughtful questions about the evidence.",
    "hindi": "प्रकृति हमें सीखने के अनेक अवसर देती है। हम ध्यान से निरीक्षण करते हैं और नए प्रश्न पूछते हैं।",
    "hinglish": "आज हम प्रकृति से सीखने के बारे में बात करेंगे। Every observation helps us understand the world.",
}
_REFERENCE_EXTENSION = {
    "english": "We record each result and think carefully about what it means.",
    "hindi": "हम हर परिणाम को लिखते हैं और उसके अर्थ पर विचार करते हैं।",
    "hinglish": "हम हर परिणाम लिखते हैं। We learn by comparing the evidence.",
}
_VERY_SHORT_REFERENCE = {
    "english": "We observe the world and ask questions about what we discover.",
    "hindi": "हम ध्यान से प्रकृति का निरीक्षण करते हैं और नए प्रश्न पूछते हैं।",
    "hinglish": "आज हम प्रकृति को समझेंगे। We learn from observations.",
}


def verify_reference_lexical(audio,timings,text,language,model,evidence):
    """Independently inspect actual PCM from the selected conditioning reference."""
    import wave
    from src.narration_phrase_qa import inspect_phrases
    from src.narration_qwen_asr import QWEN_ID
    from core.voice import _chatterbox_spoken_text,_chatterbox_language_id
    if not timings or " ".join(t[2] for t in timings)!=" ".join(text.split()):
        raise ValueError("Reference timings do not preserve its entire script")
    before=digest(audio)
    evidence=Path(evidence);evidence.mkdir(parents=True,exist_ok=False)
    inputs=[]
    with wave.open(str(audio),"rb") as source:
        params=source.getparams()
        rate=params.framerate
        end=0
        for i,(start,stop,phrase) in enumerate(timings):
            if not all(math.isfinite(t) for t in (start,stop)) or start<end-.001 or stop<=start:
                raise ValueError("Invalid reference phrase timings")
            begin=round(start*rate);finish=min(params.nframes,round(stop*rate))
            if begin<0 or finish<=begin or stop>params.nframes/rate+.35:
                raise ValueError("Reference timing outside actual PCM")
            source.setpos(begin);pcm=source.readframes(finish-begin)
            target=evidence/f"{i:03d}.wav"
            with wave.open(str(target),"wb") as dest:
                dest.setparams(params);dest.writeframes(pcm)
            intended = phrase if ENGINES[language] == "edge" else _chatterbox_spoken_text(
                phrase, _chatterbox_language_id(phrase,language))
            inputs.append({"audio":str(target),"expected":intended})
            end=stop
    if abs(end-params.nframes/rate)>.35:
        raise ValueError("Reference timings do not cover its actual audio")
    report=inspect_phrases(inputs,model,language)
    write(evidence/"qa.json",report)
    rows=report.get("phrases",[])
    if (digest(audio)!=before or report.get("engine")!="local_qwen3_asr" or report.get("asr_model")!=QWEN_ID
            or len(rows)!=len(inputs)):
        raise ValueError("Wrong independent reference verification evidence")
    return (report.get("status")=="PASS" and all(
        row.get("status")=="PASS" and row.get("word_error_rate")==0 and row.get("edits")==[]
        and row.get("audio_sha256")==digest(Path(item["audio"]))
        and row.get("expected_sha256")==hashlib.sha256(item["expected"].encode()).hexdigest()
        for item,row in zip(inputs,rows)))


# Reference pace is a broad corruption/looping screen, not a naturalness
# certificate.  The real failed #548 anchor measured 42.91 WPM while the
# conditioned programme calibration was 150.32 WPM.  Do not accept that
# abnormal sample as the authorized speaker-conditioning reference.
REFERENCE_MIN_WPM=75.0
REFERENCE_MAX_WPM=240.0


def prepare_reference(language, root, evidence, provider, voice_options, synth, probe,
                      result, *, hindi_selection=None, reference_model=None):
    # First attempt the shorter bilingual anchor: the actual previous
    # 30-word Hinglish reference exceeded 30s (run 50653781063).
    text = _SHORT_REFERENCE[language] if language == "hinglish" else ANCHOR[language]
    attempted = set()
    attempts = []
    result["reference_candidates"] = attempts
    for index in range(3):
        if text in attempted:
            break
        attempted.add(text)
        folder = root / ("reference" if index == 0 else f"reference-{index+1}")
        dest = evidence / "reference-candidates" / f"{index+1:02d}"
        dest.mkdir(parents=True)
        (dest/"script.txt").write_text(text, encoding="utf-8")
        audio, timings = synth(text, folder, language=language, **voice_options)
        report_path = folder/"narration_synthesis_report.json"
        report = read(report_path)
        shutil.copyfile(audio, dest/"reference.wav")
        shutil.copyfile(report_path, dest/"narration_synthesis_report.json")
        duration = probe(audio)["duration_seconds"]
        row = {"candidate":index+1, "seconds":duration if math.isfinite(duration) else None,
               "words":len(text.split()), "text_sha256":hashlib.sha256(text.encode()).hexdigest(),
               "audio_sha256":digest(audio), "selected":False}
        attempts.append(row)
        if (report.get("actual_engine") != provider or report.get("fallback_reason") is not None
                or report.get("audio_sha256") != row["audio_sha256"]
                or report.get("text_sha256") != row["text_sha256"]
                or (language == "hindi" and (report.get("voice") != hindi_selection["voice"]
                    or report.get("voice_changed") is not False
                    or report.get("hindi_pronunciation_policy") != hindi_selection["pronunciation_policy"]))):
            raise ValueError("Calibration anchor used wrong provider, voice, text or audio")
        if language == "hinglish" and provider == "edge":
            verify_hinglish_voice(report)
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("Invalid calibration reference audio")
        wpm=60*len(text.split())/duration
        row["words_per_minute"]=wpm
        in_budget=6 <= duration <= 30 and REFERENCE_MIN_WPM <= wpm <= REFERENCE_MAX_WPM
        if in_budget and reference_model is not None:
            passed=verify_reference_lexical(audio,timings,text,language,reference_model,dest/"lexical")
            row["lexical_status"]="PASS" if passed else "REVIEW"
            row["lexical_report_sha256"]=digest(dest/"lexical"/"qa.json")
            in_budget=passed
        if in_budget:
            row["selected"]=True
            shutil.copyfile(audio, evidence/"reference.wav")
            shutil.copyfile(report_path, evidence/"reference_synthesis_report.json")
            shutil.copyfile(dest/"script.txt", evidence/"reference_script.txt")
            result.update(calibration_words_per_minute=60*len(text.split())/duration,
                          calibration_duration_seconds=duration,
                          reference_sha256=row["audio_sha256"])
            return audio
        row["rejection_reason"]=("reference_duration_outside_budget" if not 6<=duration<=30 else
                                 "reference_pace_outside_budget" if not REFERENCE_MIN_WPM<=wpm<=REFERENCE_MAX_WPM else
                                 "reference_lexical_review")
        candidates=(_SHORT_REFERENCE[language],_VERY_SHORT_REFERENCE[language],ANCHOR[language],
                    ANCHOR[language]+" "+_REFERENCE_EXTENSION[language])
        if duration>30 or wpm<REFERENCE_MIN_WPM:
            preferred=tuple(t for t in candidates if len(t.split())<len(text.split()))
        elif duration<6 or wpm>REFERENCE_MAX_WPM:
            preferred=tuple(t for t in candidates if len(t.split())>len(text.split()))
        else:
            preferred=()
        text=next((t for t in (*preferred,*candidates) if t not in attempted),text)
    raise ValueError("All bounded calibration anchors failed duration, pace or independent reference lexical verification")


def archive_gate_evidence(build, evidence):
    """Preserve the independent gate artifacts for every actual attempt."""
    for folder in build.glob("narration-qa-*"):
        for relative in ("gate.json", "speaker.json", "repair/repair_report.json",
                         "repair/accepted/manifest.json", "master/mastering_report.json"):
            path = folder/relative
            if path.is_file():
                target = evidence/folder.name/relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        rejected = folder/"repair"/"rejected"
        if rejected.is_dir():
            shutil.copytree(rejected, evidence/folder.name/"repair"/"rejected",
                            dirs_exist_ok=True)


# Fixed regression corpus from rejected five-, twenty- and thirty-minute evidence.
# It is separate from the unchanged 18 production programmes, which must
# still pass every existing duration, lexical, speaker and mastering gate.
INDIC_REGRESSION = {
    "hindi": (
        "विद्युत पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।",
        "कल्पना करें कि आप किसी छोटे विद्यार्थी को तरंगें समझा रहे हैं और उसकी सहायता के लिए एक उपयोगी उदाहरण चुनिए।",
        "विद्युत की विचारपूर्ण समीक्षा में यह जाँचना शामिल है कि हमने प्रमाण की सही व्याख्या की है या नहीं।",
        "ध्वनि को समझने के लिए पहले ध्यान से निरीक्षण करें और अपने अनुभव को स्पष्ट शब्दों में लिखें।",
        "तरंगों के अध्ययन में अपने नोट्स को तार्किक क्रम में रखें और सभी विवरण फिर से जाँचें।",
        "चुंबकों की विचारपूर्ण समीक्षा में यह जाँचना शामिल है कि हमने प्रमाण की सही व्याख्या की है या नहीं।",
        "यदि कोई सहपाठी समय पर प्रश्न पूछे तो उदाहरण या व्याख्या चुनने से पहले उसका प्रश्न ध्यान से सुनें।",
    ),
    "hinglish": (
        "विद्युत पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।",
        "कल्पना करें कि आप किसी छोटे विद्यार्थी को तरंगें समझा रहे हैं और उसकी सहायता के लिए एक उपयोगी उदाहरण चुनिए।",
        "electricity की विचारपूर्ण समीक्षा में यह जाँचना शामिल है कि हमने प्रमाण की सही व्याख्या की है या नहीं।",
        "stars पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।",
        "तरंगों के अध्ययन में अपने नोट्स को तार्किक क्रम में रखें और सभी विवरण फिर से जाँचें।",
        "materials पर प्रस्तुति में उदाहरण और सहायक विवरण जोड़ने से पहले मुख्य विचार को स्पष्ट करें।",
        "एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप waves का वर्णन कैसे करेंगे।",
        "पदार्थों की विचारपूर्ण समीक्षा में यह जाँचना शामिल है कि हमने प्रमाण की सही व्याख्या की है या नहीं।",
        "the Earth की विचारपूर्ण समीक्षा में यह जाँचना शामिल है कि हमने प्रमाण की सही व्याख्या की है या नहीं।",
        "the sky की समझ तब बेहतर होती है जब हम अनिश्चितता पहचानते हैं और दूसरी व्याख्याओं पर विचार करते हैं।",
        "energy का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें।",
        "the sky को समझने वाला विद्यार्थी सटीक प्रश्न पूछ सकता है और बता सकता है कि प्रमाण उसका उत्तर कैसे देंगे।",
    ),
}


# Keep both complete sentences from English phrase 25 (50860775101).
# Their production grouping and the initial conjunction are part of the test.
HISTORICAL_REGRESSION = {
    **INDIC_REGRESSION,
    "english": (
        "When studying water, compare the results with earlier observations before you draw a conclusion.",
        "Keep a clear record of your observations of air, so that another student can review them.",
    ),
}


def regression_key(language):
    return "english_regression" if language == "english" else "indic_regression"


class HindiHistoricalVoiceScreen:
    """Screen a fixed narrator BEFORE choosing it; not production certification.

    No stress sentence is replaced or skipped in the real matrix. The known
    failed words are screened first; a rejected candidate stops immediately.
    """
    texts=tuple(conditional_phrases(INDIC_REGRESSION["hindi"]))

    def identity(self,voice,policy):
        from src.narration_hindi_pronunciation import provider_text
        return (voice,tuple(provider_text(text,policy) for text in self.texts))

    def __call__(self,model,voice,policy,folder):
        import asyncio
        from core.voice import _synth_edge,_to_wav,_prosody
        from src.narration_phrase_repair import repair
        from src.narration_production_gate import synth_hindi_edge_candidate
        from src.narration_hindi_pronunciation import provider_text
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=False)
        attempts={}
        def sig(text,language):
            if os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY") != policy:
                raise ValueError("Historical voice-screen pronunciation policy changed")
            return hashlib.sha256(json.dumps([voice,policy,provider_text(text,policy),
                                               "shared-edge-delivery-v5"],ensure_ascii=False).encode()).hexdigest()
        def regenerate(text,language,path,*,focus=None):
            k=(text,str(path));i=attempts.get(k,0);attempts[k]=i+1
            return synth_hindi_edge_candidate(text,voice,i,path,focus=focus)
        # Construct and inspect only one sentence at a time: a failure blocks
        # this candidate, so do not synthesize the rest unnecessarily.
        history=[]
        for i,text in enumerate(self.texts):
            part=folder/f"{i:02d}";part.mkdir()
            source=part/"initial.wav";mp3=source.with_suffix(".mp3")
            # Use the same initial delivery as production. Retry zero
            # already covers the fixed -6% qualification delivery.
            rate,pitch=_prosody(i,len(self.texts),text)
            try:
                asyncio.run(_synth_edge(text,voice,rate,pitch,mp3))
                _to_wav(mp3,source)
            finally:
                mp3.unlink(missing_ok=True)
            outcome=repair([{"audio":str(source),"expected":text}],model,"hindi",part/"repair",
                           synth=regenerate,signature=sig,max_attempts=4,
                           stop_on_unresolved=True,target_repeated_errors=True)
            history.append({"expected":text,"status":outcome["status"],
                            "report_sha256":digest(part/"repair"/"repair_report.json")})
            if outcome["status"]!="PASS":
                break
        report={"status":"PASS" if len(history)==len(self.texts) and all(r["status"]=="PASS" for r in history) else "REVIEW",
                "voice":voice,"pronunciation_policy":policy,"texts":list(self.texts),"history":history}
        path=folder/"screen.json";write(path,report)
        return {"status":report["status"],"report_sha256":digest(path),"screened":len(history),"required":len(self.texts)}


def verify_regression(language, root, evidence, synth, probe, result, voice_options, *, hindi_selection=None):
    script = " ".join(HISTORICAL_REGRESSION[language])
    key = regression_key(language)
    folder = key.replace("_", "-")
    target = evidence/folder
    target.mkdir(parents=True, exist_ok=False)
    build = root/folder
    (target/"script.txt").write_text(script, encoding="utf-8")
    record = {"status": "FAIL", "text_sha256": hashlib.sha256(script.encode()).hexdigest(),
              "scope": "historical_failure_regression_not_duration_acceptance"}
    result[key] = record
    try:
        audio, timings = synth(script, build, language=language, **voice_options)
        report_path = build/"narration_synthesis_report.json"
        report=read(report_path)
        measured=probe(audio)["duration_seconds"]
        verified=verify_narration_evidence(report, language, script, audio, measured,
                                           timings, hindi_selection=hindi_selection)
        if measured > 1800:
            raise ValueError("Regression audio exceeded maximum programme duration")
        shutil.copyfile(audio,target/"voice.wav")
        shutil.copyfile(report_path,target/"narration_synthesis_report.json")
        write(target/"timings.json",timings)
        record.update(verified,status="PASS")
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"[:500]
        raise
    finally:
        archive_gate_evidence(build,target)
        write(target/"result.json",record)


def valid_regression(row, language):
    evidence = row.get(regression_key(language), {})
    return (isinstance(evidence, dict) and evidence.get("status") == "PASS"
            and evidence.get("scope") == "historical_failure_regression_not_duration_acceptance"
            and evidence.get("text_sha256") == hashlib.sha256(" ".join(HISTORICAL_REGRESSION[language]).encode()).hexdigest()
            and isinstance(evidence.get("audio_sha256"),str)
            and re.fullmatch(r"[0-9a-f]{64}",evidence["audio_sha256"]) is not None
            and evidence["audio_sha256"] != row.get("audio_sha256")
            and type(evidence.get("duration_seconds")) in {int,float}
            and 0 < evidence["duration_seconds"] <= 1800
            and (evidence.get("lexical"),evidence.get("speaker"),evidence.get("mastering")) == ("PASS","MATCH","TECHNICAL_PASS"))


def produce_duration_programme(language, minutes, root, evidence, initial_script,
                               synth, probe, result, voice_options, *, hindi_selection=None):
    """Bounded actual duration feedback; every candidate goes through strict QA."""
    script = initial_script
    attempted = []
    records = result["duration_attempts"] = []
    for number in range(1, MAX_DURATION_ATTEMPTS + 1):
        attempted.append(script)
        build = root/("production" if number == 1 else f"production-duration-{number:02d}")
        archive = evidence/"duration-attempts"/f"{number:02d}"
        archive.mkdir(parents=True)
        (archive/"script.txt").write_text(script, encoding="utf-8")
        (evidence/"script.txt").write_text(script, encoding="utf-8")
        result["script_words"] = len(script.split())
        record = {"attempt": number, "status": "FAIL", "script_words": result["script_words"],
                  "text_sha256": hashlib.sha256(script.encode()).hexdigest(),
                  "build_dir": build.name}
        records.append(record)
        try:
            audio, timings = synth(script, build, language=language, **voice_options)
            report_path = build/"narration_synthesis_report.json"
            report = read(report_path)
            measured = probe(audio)["duration_seconds"]
            if math.isfinite(measured):
                record["duration_seconds"] = measured
            record["audio_sha256"] = digest(audio)
            # Save actual report/timings even on failure; preserve rejected
            # full audio too, rather than reporting an unexplained duration.
            shutil.copyfile(report_path, archive/"narration_synthesis_report.json")
            write(archive/"timings.json", timings)
            try:
                verified = verify_case(report, language, minutes, script, audio, measured,
                                       timings, hindi_selection=hindi_selection)
            except DurationOutOfRange as exc:
                record.update(status="DURATION_MISMATCH", error=str(exc))
                shutil.copyfile(audio, archive/"voice.wav")
                print(f"Duration-only attempt {number}: {exc}", flush=True)
                if number == MAX_DURATION_ATTEMPTS:
                    raise
                script = resized_corpus(language, minutes, script, exc.measured, attempted)
                continue
            shutil.copyfile(audio, evidence/"voice.wav")
            shutil.copyfile(report_path, evidence/"narration_synthesis_report.json")
            write(evidence/"timings.json", timings)
            record["status"] = "PASS"
            result.update(verified)
            return
        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"[:500]
            raise
        finally:
            archive_gate_evidence(build, archive)
            write(archive/"attempt.json", record)
    raise ValueError("Duration sizing budget exhausted")


def execute_case(language, minutes, root, *, hindi_preflight=None, english_seed=None):
    root.mkdir(parents=True, exist_ok=False)
    evidence = root / "evidence"
    evidence.mkdir()
    result = {"language": language, "minutes": minutes, "status": "FAIL",
              "scope": "controlled_full_duration_production_narration",
              "production_certified": False, "video_sync_verified": False,
              "human_listening_review_required": True,
              "secondary_asr_verified": False,
              "primary_asr_model": primary_asr_id(language)}
    try:
        if language == "english" and english_seed is not None:
            # Each CPU matrix job used to draw a different Chatterbox
            # reference voice. Start each fresh process with the same RNG
            # state. Do not reseed individual retries or reuse accepted WAVs.
            import random
            import numpy as np
            import torch
            random.seed(english_seed)
            np.random.seed(english_seed)
            torch.manual_seed(english_seed)
            result["english_generation_seed"] = english_seed
        from huggingface_hub import snapshot_download as hub_snapshot
        from tools.narration_model_cache import retry_hub
        def snapshot_download(*args, **kwargs):
            return retry_hub(lambda: hub_snapshot(*args, **kwargs))
        from core.voice import synthesise
        from core.ffmpeg_utils import probe_streams
        os.environ.update(TTS_ENGINE=ENGINES[language], TTS_REQUIRE_ENGINE=ENGINES[language],
                          TTS_PROSODY_PROFILE="contextual", STUDIO_STRICT_NARRATION_QA="0",
                          CHATTERBOX_REFERENCE_AUDIO_PATH="", CHATTERBOX_REFERENCE_REQUIRED="0",
                          CHATTERBOX_CACHE_DIR="", NVIDIA_TTS_ENABLED="0", TTS_REJECT_ROBOTIC_FALLBACK="1")
        # Never let environmental pronunciation overrides change the
        # immutable acceptance script. The Hindi voice/decoder configuration
        # is selected before programme synthesis, and frozen across durations.
        os.environ.update(TTS_PRONUNCIATION_MAP="{}",
                          STUDIO_HINGLISH_ASR_ENGINE="qwen3" if language=="hinglish" else "",
                          STUDIO_HINDI_ASR_ENGINE="qwen3" if language=="hindi" else "",
                          STUDIO_HINGLISH_EDGE_POLICY="", STUDIO_HINDI_TTS_PRONUNCIATION_POLICY="")
        hindi_selection = None
        primary_model = None
        voice_options = {}
        provider = ENGINES[language]
        if language == "hindi":
            if minutes != 1:
                preflight = read(Path(hindi_preflight)) if hindi_preflight else {}
                if (preflight.get("language"), preflight.get("minutes"), preflight.get("status"),
                        preflight.get("primary_asr_model")) != ("hindi", 1, "PASS", primary_asr_id("hindi")):
                    raise ValueError("Successful same-run Hindi preflight is required")
                hindi_selection = preflight.get("hindi_selection")
                qualification_hash = preflight.get("hindi_qualification_sha256", "")
                if not valid_qwen_selection(hindi_selection) or not re.fullmatch(r"[0-9a-f]{64}", qualification_hash):
                    raise ValueError("Invalid Hindi preflight qualification")
                if not valid_regression(preflight,"hindi"):
                    raise ValueError("Missing real Hindi preflight historical regression evidence")
            primary_model = provision_matrix_asr(language, root, snapshot_download)
            if minutes == 1:
                if hindi_preflight is not None:
                    raise ValueError("One-minute preflight must qualify fresh audio")
                hindi_selection = qualify_qwen(primary_model, evidence/"hindi-qualification",
                                               stress_probe=HindiHistoricalVoiceScreen())
                qualification_hash = digest(evidence/"hindi-qualification"/"qualification.json")
            if not re.fullmatch(r"[0-9a-f]{64}",hindi_selection.get("historical_stress_sha256","")):
                raise ValueError("Hindi narrator missing exact historical voice screen evidence")
            result.update(hindi_selection=hindi_selection, hindi_qualification_sha256=qualification_hash)
            selected_voice = hindi_selection["voice"]
            provider = provider_for_voice(selected_voice)
            os.environ.update(TTS_ENGINE=provider, TTS_REQUIRE_ENGINE=provider,
                              TTS_VOICE=selected_voice if provider == "edge" else "",
                              STUDIO_SPEAKER_REFERENCE_VOICE=selected_voice if provider == "edge" else "",
                              STUDIO_HINDI_TTS_PRONUNCIATION_POLICY=hindi_selection["pronunciation_policy"])
            voice_options = {"gender": "female" if selected_voice == "hi-IN-SwaraNeural" else "male",
                             "sentence_chunks": True}
        # Resolve the same exact pinned Qwen files on this runner before
        # any expensive Hinglish reference/calibration synthesis, too.
        # Hindi was provisioned above before fresh voice qualification.
        if language == "hinglish":
            primary_model = provision_matrix_asr(language, root, snapshot_download)
            os.environ.update(TTS_VOICE=HINGLISH_VOICE, STUDIO_SPEAKER_REFERENCE_VOICE=HINGLISH_VOICE,
                              STUDIO_HINGLISH_EDGE_POLICY=HINGLISH_POLICY,
                              STUDIO_HINDI_TTS_PRONUNCIATION_POLICY="nasal-mark",
                              TTS_RATE="-6%", TTS_OPENING_RATE="-6%", TTS_CLOSING_RATE="-6%", TTS_PITCH="+0Hz")
            voice_options = {"gender": "male", "sentence_chunks": True}
            result.update(hinglish_voice=HINGLISH_VOICE, hinglish_edge_policy=HINGLISH_POLICY)
        reference = prepare_reference(language, root, evidence, provider, voice_options,
                                      synthesise, probe_streams, result,
                                      hindi_selection=hindi_selection,
                                      reference_model=primary_model if language=="hinglish" else None)
        # Measure pace in the same provider/reference configuration used by
        # the programme, rather than estimating from a different default
        # speaker anchor. Reuse only raw, fingerprinted Chatterbox chunks
        # inside this case; every selected chunk still gets real strict QA.
        if provider == "chatterbox" and language != "hindi":
            os.environ.update(CHATTERBOX_REFERENCE_AUDIO_PATH=str(reference.resolve()),
                              CHATTERBOX_REFERENCE_REQUIRED="1")
        if provider == "chatterbox":
            os.environ["CHATTERBOX_CACHE_DIR"] = str((root/"case-chatterbox-cache").resolve())
        from itertools import islice
        calibration_script = " ".join(islice(corpus_sentences(language), 4))
        (evidence/"production_calibration_script.txt").write_text(calibration_script, encoding="utf-8")
        calibrated, _ = synthesise(calibration_script, root/"production-calibration",
                                     language=language, **voice_options)
        cal_report_path = root/"production-calibration"/"narration_synthesis_report.json"
        cal_report = read(cal_report_path)
        shutil.copyfile(calibrated, evidence/"production_calibration.wav")
        shutil.copyfile(cal_report_path, evidence/"production_calibration_report.json")
        if (cal_report.get("actual_engine") != provider or cal_report.get("fallback_reason") is not None
                or cal_report.get("audio_sha256") != digest(calibrated)
                or cal_report.get("text_sha256") != hashlib.sha256(calibration_script.encode()).hexdigest()
                or (language == "hindi" and (cal_report.get("voice") != hindi_selection["voice"]
                    or cal_report.get("voice_changed") is not False
                    or cal_report.get("hindi_pronunciation_policy") != hindi_selection["pronunciation_policy"]))):
            raise ValueError("Production pace calibration used wrong provider, voice, script or audio")
        if language == "hinglish":
            verify_hinglish_voice(cal_report)
        cal_duration = probe_streams(calibrated)["duration_seconds"]
        if not math.isfinite(cal_duration) or not 6 <= cal_duration <= 120:
            raise ValueError("Invalid production calibration duration")
        production_rate = 60 * len(calibration_script.split()) / cal_duration
        result.update(production_calibration_words_per_minute=production_rate,
                      production_calibration_duration_seconds=cal_duration,
                      production_calibration_sha256=digest(calibrated))
        script = corpus(language, minutes, production_rate)
        (evidence/"script.txt").write_text(script, encoding="utf-8")
        result["script_words"] = len(script.split())
        model_dir = primary_model or provision_matrix_asr(language, root, snapshot_download)
        model_key = "STUDIO_LOCAL_QWEN_ASR_MODEL" if language in {"hindi","hinglish"} else "STUDIO_LOCAL_WHISPER_MODEL"
        os.environ[model_key] = model_dir
        os.environ.update(
                          STUDIO_LOCAL_SPEAKER_MODEL=snapshot_download("speechbrain/spkrec-ecapa-voxceleb"),
                          STUDIO_SPEAKER_REFERENCE=str(reference.resolve()),
                          STUDIO_SPEAKER_REFERENCE_SHA256=digest(reference),
                          STUDIO_STRICT_NARRATION_QA="1")
        if minutes == 1 and language in HISTORICAL_REGRESSION:
            verify_regression(language, root, evidence, synthesise, probe_streams,
                                    result, voice_options, hindi_selection=hindi_selection)
        produce_duration_programme(language, minutes, root, evidence, script, synthesise,
                                   probe_streams, result, voice_options, hindi_selection=hindi_selection)
        result["status"] = "PASS"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:500]
    finally:
        # Keep the selected/last attempt in the existing top-level artifact
        # layout, while retaining per-attempt evidence above.
        attempts = result.get("duration_attempts", [])
        last_build = root/(attempts[-1]["build_dir"] if attempts else "production")
        archive_gate_evidence(last_build, evidence)
        # An actual failure stays a failure, but every started case provides
        # diagnostic evidence even if no programme audio was generated.
        write(evidence/"case_diagnostic.json", result)
        write(root/"case.json", result)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return result


def aggregate(root):
    rows = []
    seen_audio = set()
    hindi_qualification = None
    for language in LANGUAGES:
        for minutes in MINUTES:
            path = root/f"pn016-summary-{language}-{minutes}"/"case.json"
            try:
                row = read(path)
                if (isinstance(row, dict) and row.get("status") == "FAIL"
                        and (row.get("language"), row.get("minutes")) == (language, minutes)):
                    raise ValueError(row.get("error") or "Narration case failed")
                target = minutes * 60
                duration = row.get("duration_seconds", 0)
                if (row.get("language") != language or row.get("minutes") != minutes
                        or row.get("status") != "PASS" or row.get("production_certified") is not False
                        or row.get("video_sync_verified") is not False
                        or (language != "hindi" and row.get("provider") != ENGINES[language])
                        or row.get("primary_asr_model") != primary_asr_id(language)
                        or (row.get("lexical"), row.get("speaker"), row.get("mastering")) !=
                           ("PASS", "MATCH", "TECHNICAL_PASS")
                        or not isinstance(duration, (int, float))
                        or not .9*target <= duration <= min(1.1*target, 1800)
                        or not re.fullmatch(r"[0-9a-f]{64}", row.get("audio_sha256", ""))):
                    raise ValueError("Case missing required live evidence")
                if minutes == 1 and language in HISTORICAL_REGRESSION and not valid_regression(row,language):
                    raise ValueError("Missing real historical narration regression evidence")
                if language == "hinglish" and (row.get("hinglish_voice"), row.get("hinglish_edge_policy")) != (
                        HINGLISH_VOICE, HINGLISH_POLICY):
                    raise ValueError("Missing fixed Hinglish narrator evidence")
                if language == "hindi":
                    selection = row.get("hindi_selection")
                    qualification_hash = row.get("hindi_qualification_sha256", "")
                    if (not valid_qwen_selection(selection) or not re.fullmatch(r"[0-9a-f]{64}", qualification_hash)
                            or not re.fullmatch(r"[0-9a-f]{64}",selection.get("historical_stress_sha256",""))):
                        raise ValueError("Missing qualified Hindi voice/decoder evidence")
                    if row.get("provider") != provider_for_voice(selection["voice"]):
                        raise ValueError("Hindi case used an unqualified provider")
                    identity = (selection, qualification_hash)
                    if minutes == 1:
                        hindi_qualification = identity
                    elif identity != hindi_qualification:
                        raise ValueError("Hindi duration changed its preflight voice/decoder")
                if row["audio_sha256"] in seen_audio:
                    raise ValueError("Duplicate programme audio across duration cases")
                seen_audio.add(row["audio_sha256"])
            except (OSError, ValueError, TypeError, KeyError) as exc:
                row = {"language": language, "minutes": minutes, "status": "FAIL", "error": str(exc)[:500]}
            rows.append(row)
    passed = sum(r["status"] == "PASS" for r in rows)
    return {"task": "PN-016", "status": "PASS" if passed == 18 else "FAIL",
            "passed": passed, "required": 18, "cases": rows,
            "production_certified": False, "video_sync_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    case = sub.add_parser("case")
    case.add_argument("--language", choices=LANGUAGES, required=True)
    case.add_argument("--minutes", type=int, choices=MINUTES, required=True)
    case.add_argument("--output", type=Path, required=True)
    case.add_argument("--hindi-preflight", type=Path)
    combine = sub.add_parser("aggregate")
    combine.add_argument("--input", type=Path, required=True)
    combine.add_argument("--output", type=Path, required=True)
    a = parser.parse_args()
    if a.command == "case":
        report = execute_case(a.language, a.minutes, a.output, hindi_preflight=a.hindi_preflight,
                              english_seed=42 if a.language == "english" else None)
    else:
        report = aggregate(a.input)
        write(a.output, report)
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
