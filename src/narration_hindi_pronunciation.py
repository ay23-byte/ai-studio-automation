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
HINGLISH_POLICY = "madhur-mixed-v1"


def fixed_hinglish_voice(voice):
    import os
    return (os.getenv("STUDIO_HINGLISH_EDGE_POLICY") == HINGLISH_POLICY
            and os.getenv("STUDIO_HINDI_TTS_PRONUNCIATION_POLICY") == "nasal-mark"
            and voice == HINGLISH_VOICE == os.getenv("TTS_VOICE"))


def hinglish_phrases(sentences):
    """Keep multiword English spans together and separate from Hindi clauses.

    This is decided before synthesis. Single borrowed words stay in context.
    Each span has its own PCM, transcript check and timing in the programme.
    """
    from itertools import groupby

    chunks = []
    for sentence in sentences:
        if not re.search(r"[अ-ह]", sentence):
            chunks.append(sentence)
            continue
        pending = []
        for english, group in groupby(sentence.split(), lambda word: bool(
                re.fullmatch(r"[A-Za-z]+(?:['’-][A-Za-z]+)*[.,!?]?", word))):
            words = list(group)
            if english and len(words) >= 2:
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


def hinglish_provider_text(text):
    """Give the Hindi voice a pronunciation spelling only for mixed speech."""
    if not re.search(r"[अ-ह]", text):
        return text
    # The Latin input was repeatedly decoded as ईनर्जी (run 50779043056).
    # Match a standalone loanword, never an identifier, URL or English sentence.
    return re.sub(r"(?<!\S)energy(?=[।,.!?]?(?:\s|$))", "एनर्जी", text, flags=re.I)
