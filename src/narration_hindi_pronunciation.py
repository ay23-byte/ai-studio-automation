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
