"""Fixed, word-bounded Hindi provider input variants, never script edits.

These preserve the nasal inflection; non-nasal endings are not converted.
The selected policy must first distinguish all positive/negative real audio
controls with the fixed independent decoder. Raw output is still inspected.
"""
import re
import unicodedata

# Real Qwen controls on run 50731350777 (both alternate/conjunct
# probes) recognized समझायें with the correct nasal inflection. Keep the
# proven glide rendering for this word even in the nasal-mark policy.
POLICIES = {
    "nasal-mark": {"जाएँ": "जाएं", "आएँ": "आएं", "समझाएँ":"समझायें", "सीमाएँ":"सीमाएं"},
    "glide-nasal": {"जाएँ": "जायें", "आएँ": "आयें", "समझाएँ":"समझायें", "सीमाएँ":"सीमायें"},
}
_PATTERN = re.compile("|".join(re.escape(word) for word in sorted(POLICIES["nasal-mark"], key=len, reverse=True)))


def provider_text(text, policy):
    if not policy:
        return text
    if policy not in POLICIES:
        raise ValueError("Unknown Hindi pronunciation policy")
    def is_word(ch):
        return ch=="_" or unicodedata.category(ch)[0] in "LMN"
    def replace(m):
        left=m.start()>0 and is_word(text[m.start()-1])
        right=m.end()<len(text) and is_word(text[m.end()])
        return m[0] if left or right else POLICIES[policy][m[0]]
    return _PATTERN.sub(replace,text)


# One opt-in mixed-language narrator throughout PN-016, including repairs.
HINGLISH_VOICE = "hi-IN-MadhurNeural"
HINGLISH_POLICY = "madhur-mixed-v2"


def fixed_hinglish_voice(voice):
    import os
    return (os.getenv("STUDIO_HINGLISH_EDGE_POLICY") == HINGLISH_POLICY
            and os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY") == "nasal-mark"
            and voice == HINGLISH_VOICE == os.getenv("TTS_VOICE"))


# Provider delivery only. Both native spellings retain the final nasal,
# and ङ् before ग represents the same internal nasal. Never apply this
# table to a recognition result or to the immutable reference text.
_NASAL_DELIVERIES = {
    "तरंगें": ("तरंगें", "तरंगेँ", "तरङ्गें", "तरङ्गेँ"),
}


def isolated_nasal_delivery(text, attempt):
    spellings = _NASAL_DELIVERIES.get(text)
    return spellings[attempt] if spellings else text


def _topic_phrases(sentence):
    """Give a nasal plural before समझा its own timed, inspected recording.

    Run 50826757174 lost the inflection on every full-sentence decode,
    including the attempt that joined an isolated topic back into the WAV.
    Select the boundary before synthesis and retain both surrounding spans.
    """
    words = sentence.split(" ")
    if all(words):
        for i in range(5, len(words)-5):
            if (words[i-1] == "को" and words[i].endswith("ें")
                    and words[i+1:i+3] == ["समझा", "रहे"]
                    and re.fullmatch(r"[ऀ-ॿ]+", words[i])):
                return [" ".join(words[:i]), words[i], " ".join(words[i+1:])]
    return [sentence]


def conditional_phrases(sentences):
    """Split Hindi conditions and teaching topics for independent audio QA.

    Keep the paired यदि/अगर ... तो intact in order. Only split substantial
    clauses, before synthesis, independently of what any recognizer returns.
    """
    chunks = []
    for sentence in sentences:
        words = sentence.split(" ")
        if words[0] in {"यदि", "अगर"} and words.count("तो") == 1 and all(words):
            cut = words.index("तो")
            if cut >= 5 and len(words) - cut >= 5:
                chunks.extend((" ".join(words[:cut]), " ".join(words[cut:])))
                continue
        chunks.extend(_topic_phrases(sentence))
    return chunks


def hinglish_phrases(sentences):
    """Keep multiword English spans together and separate from Hindi clauses.

    A loanword that would otherwise need a provider spelling override is
    spoken in its original script as an independent span. Other single
    borrowed words stay in context. Each span gets its own PCM, QA and timing.
    """
    from itertools import groupby

    chunks = []
    for sentence in conditional_phrases(sentences):
        if not re.search(r"[अ-ह]", sentence):
            chunks.append(sentence)
            continue
        pending = []
        for english, group in groupby(sentence.split(), lambda word: bool(
                re.fullmatch(r"[A-Za-z]+(?:['’-][A-Za-z]+)*[.,!?]?", word))):
            words = list(group)
            # On run 50782905778, even the pronunciation override in a
            # Hindi sentence produced ईनर्जी on every attempt. Preserve
            # the Latin input and require exact English recognition.
            if english and (len(words) >= 2 or _MIXED_OVERRIDE.fullmatch(words[0].rstrip(".,!?"))):
                # Before a language switch the decoder clipped clause-final
                # आप (50781855524). Preserve and inspect the pronoun as speech.
                if len(pending) > 1 and pending[-1] == "आप":
                    chunks.extend((" ".join(pending[:-1]), pending[-1]))
                elif pending:
                    chunks.append(" ".join(pending))
                pending = []
                chunks.append(" ".join(words))
            else:
                pending.extend(words)
        if pending:
            chunks.append(" ".join(pending))
    return chunks


_MIXED_OVERRIDE = re.compile(r"(?<!\S)energy(?=[।,.!?]?(?:\s|$))", re.I)


def hinglish_provider_text(text):
    """Give the Hindi voice a pronunciation spelling only for mixed speech."""
    if not re.search(r"[अ-ह]", text):
        return text
    # The Latin input was repeatedly decoded as ईनर्जी (run 50779043056).
    # Match a standalone loanword, never an identifier, URL or English sentence.
    return _MIXED_OVERRIDE.sub("एनर्जी", text)
