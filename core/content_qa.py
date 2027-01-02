"""Deterministic content QA for Shorts scripts (no model call, no network).

Root cause addressed: a Shorts script went straight from the language model to
narration and rendering. Truncated JSON, the wrong language/script, a 300-word
"Short", empty scenes or promised financial returns were only discovered by a
human after the video existed (or after it was uploaded by the schedule).
"""
from __future__ import annotations

import re

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LATIN = re.compile(r"[A-Za-z]")

# Claims an educational channel must never make, in English and Roman/Devanagari Hindi.
_RISKY_PATTERNS = [
    (r"\bguaranteed?\s+(returns?|profit|income|results?)\b", "promises guaranteed returns"),
    (r"\b(risk[- ]free|no[- ]risk|zero[- ]risk)\b", "claims an investment is risk free"),
    (r"\b(double|triple)\s+your\s+money\b", "promises to multiply money"),
    (r"\bget\s+rich\s+(quick|fast)\b", "get-rich-quick claim"),
    (r"\b(paisa|paise)\s+(double|dugna)\b", "promises to multiply money"),
    (r"\bpakka\s+(profit|munafa|return)\b", "promises guaranteed returns"),
    (r"गारंटीड\s*(रिटर्न|मुनाफ़ा|मुनाफा)", "promises guaranteed returns"),
    (r"\b(cures?|guaranteed\s+cure)\s+(cancer|diabetes|covid)\b", "unverifiable medical claim"),
    (r"\b(buy|sell)\s+(this|these)\s+(stock|share|coin)s?\s+(now|today)\b", "personal investment advice"),
]

LIMITS = {
    # A Short runs 15-90 seconds at about 2.5-3 spoken words a second, so the
    # longest legitimate script is 270 words; the old 190-word cap refused
    # everything past about 65 seconds.
    "min_scenes": 3, "max_scenes": 12,
    "min_scene_words": 4, "max_scene_words": 40,
    "min_total_words": 40, "max_total_words": 270,
    "max_title_chars": 100,
}


# ---------------------------------------------------------------------------
# Over-precise spoken numbers
# ---------------------------------------------------------------------------
# Run 52357415815 (Hinglish, this branch) authored, in one scene:
#   "… नौ अरब इक्यानवे करोड़ बानवे लाख छह सौ इक्कीस हजार सात सौ सतहत्तर बार …"
# (thirteen number words for 9,919,821,777). The narrator said it; the
# independent recognizer normalised it into a garbled digit run
# ("9 अरब 17 करोड़ 8177621777"), so the phrase could never be verified and the
# build was discarded after the sample budget — minutes of synthesis wasted on
# a figure that is also simply bad writing for a 60-second Short.
#
# Speech-facing QA cannot verify a thirteen-component cardinal reliably, and a
# Short does not need one: the same fact is stronger spoken as a rounded value
# ("about nine point nine billion times a second") with the exact figure kept in
# the caption, claims and sources. This is therefore a SCRIPT defect, caught
# deterministically before any audio exists, and repairable by the same targeted
# scene rewrite that handles language.
#
# The measurement reuses the production number grammars rather than a second
# hand-written word list: a run is measured by how many tokens the canonical
# parser actually consumes, so "nine billion" (2) is fine and the thirteen-word
# figure above is not.
MAX_SPOKEN_NUMBER_WORDS = 6


# Ordinal denominators ("one eighty-six thousand four hundredth of a day").
# Run 52510978759 authored exactly that and neither side could verify it: the
# QA grammar read the phrase as the cardinal 186,004 while the recognizer heard
# "1 86,400th", so a correctly spoken line was reported as a wrong number plus a
# dropped word, and the build was discarded after every bounded re-synthesis.
# A denominator is not a cardinal; the script has to say it the way it is
# spoken ("one part in eighty-six thousand four hundred") and keep the exact
# figure in the caption.
_ORDINAL_DENOMINATOR = re.compile(
    r"\b(?:hundred|thousand|million|billion|trillion)th\b", re.IGNORECASE)


_NUMBER_WORDS_BEFORE_ORDINAL = frozenset(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety "
    "hundred thousand million billion trillion".split())


def unverifiable_ordinal_phrases(text) -> list:
    """Return each *numeral* ordinal denominator the narrated QA cannot compare.

    Only an ordinal attached to a numeral is a problem: "a hundredth of a second"
    is spoken and transcribed as words and verifies normally, while "one
    eighty-six thousand four hundredth" is a compound ordinal the QA grammar
    reads as the cardinal 186,004.
    """
    value = str(text or "")
    found = []
    for match in _ORDINAL_DENOMINATOR.finditer(value):
        before = value[:match.start()].replace("-", " ").split()
        if not before or before[-1].lower() not in _NUMBER_WORDS_BEFORE_ORDINAL:
            continue
        start = max(0, match.start() - 80)
        found.append(" ".join(value[start:match.end()].split()[-8:]))
    return found


def over_precise_number_phrases(text) -> list:
    """Return the spoken phrases that carry an unverifiably long number.

    Only a *contiguous run* of number words is measured, so ordinary prose with
    several separate values is untouched.
    """
    value = str(text or "")
    if not value.strip():
        return []
    from src.narration_phrase_qa import spoken_number_span  # local: keeps content_qa importable alone
    span, words = spoken_number_span(value)
    if span <= MAX_SPOKEN_NUMBER_WORDS:
        return []
    return [" ".join(words)]


def _words(text) -> int:
    return len(str(text or "").split())


def _script_mix(text):
    value = str(text or "")
    return len(_DEVANAGARI.findall(value)), len(_LATIN.findall(value))


def _word_script(word):
    if _DEVANAGARI.search(word):
        return "hi"
    if _LATIN.search(word):
        return "en"
    return None


def _isolated_latin_words(text) -> list:
    """Return the lone Latin-script word(s) sitting outside a Latin phrase.

    Same criterion as :func:`_has_isolated_latin_word`, but it names the tokens
    so a repair prompt can say *which word* to respell. Run 52409056749 sent
    six daily news runs to "skipped" behind a message that never named the word.
    """
    words = [w for w in str(text or "").split()]
    runs = []
    current = []
    for word in words:
        script = _word_script(word)
        if script == "en":
            current.append(word)
        else:
            if current:
                runs.append(current)
            current = []
    if current:
        runs.append(current)
    return [run[0] for run in runs if len(run) == 1]


def _has_isolated_latin_word(text) -> bool:
    """True when a lone Latin-script word sits outside a Latin phrase.

    Single embedded Latin words are outside the qualified narration
    envelope (decoded transliterated or misheard); embedded loanwords belong
    in Devanagari spelling, Latin is for phrases of two or more words.
    """
    scripts = [s for s in (_word_script(w) for w in str(text or "").split()) if s]
    run = 0
    for script in scripts + [None]:
        if script == "en":
            run += 1
        else:
            if run == 1:
                return True
            run = 0
    return False



def validate_shorts_script(script, language: str = "english") -> dict:
    """Return ``{"status": PASS|REVIEW|FAIL, "issues": [...], "warnings": [...], "metrics": {...}}``."""
    issues, warnings = [], []
    if not isinstance(script, dict):
        return {"status": "FAIL", "issues": ["Script is not a JSON object."], "warnings": [], "metrics": {}}
    scenes = script.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        return {"status": "FAIL", "issues": ["Script has no scenes."], "warnings": [], "metrics": {}}
    title = str(script.get("title") or "").strip()
    if not title:
        issues.append("Title is missing.")
    elif len(title) > LIMITS["max_title_chars"]:
        warnings.append(f"Title is {len(title)} characters; YouTube truncates beyond 100.")

    if not LIMITS["min_scenes"] <= len(scenes) <= LIMITS["max_scenes"]:
        issues.append(f"Script has {len(scenes)} scenes; expected {LIMITS['min_scenes']}-{LIMITS['max_scenes']}.")
    scene_words, spoken = [], []
    for number, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            issues.append(f"Scene {number} is not an object.")
            continue
        say = str(scene.get("say") or "").strip()
        count = _words(say)
        scene_words.append(count)
        spoken.append(say)
        if not say:
            issues.append(f"Scene {number} has no narration.")
        elif count < LIMITS["min_scene_words"]:
            warnings.append(f"Scene {number} narration is only {count} words.")
        elif count > LIMITS["max_scene_words"]:
            issues.append(f"Scene {number} narration is {count} words; a Shorts scene must stay under "
                          f"{LIMITS['max_scene_words']}.")
        for run in unverifiable_ordinal_phrases(say):
            issues.append(
                f"Scene {number} speaks an ordinal denominator ({run[-40:]}); narrated QA compares "
                "numbers as cardinals, so this can never be verified. Say it the way it is spoken "
                "(for example \"one part in eighty-six thousand four hundred\") and keep the exact "
                "figure in the caption, claims and sources."
            )
        for run in over_precise_number_phrases(say):
            issues.append(
                f"Scene {number} speaks a {len(run.split())}-word number ({run[:60]}…); "
                "narrated QA cannot verify a cardinal that long. Speak a rounded value "
                "in at most "
                f"{MAX_SPOKEN_NUMBER_WORDS} number words (for example \"about nine point "
                "nine billion times a second\") and keep the exact figure in the caption, "
                "claims and sources."
            )
        if not str(scene.get("image") or "").strip() and not scene.get("keywords"):
            warnings.append(f"Scene {number} has neither a visual prompt nor footage keywords.")
        label = str(scene.get("label") or "")
        if len(label) > 28:
            warnings.append(f"Scene {number} label is {len(label)} characters and may overflow the frame.")
    total_words = sum(scene_words)
    if total_words < LIMITS["min_total_words"]:
        issues.append(f"Narration is only {total_words} words; too short for a Short.")
    elif total_words > LIMITS["max_total_words"]:
        issues.append(f"Narration is {total_words} words (about {total_words / 2.5:.0f}s); "
                      "it would not fit a Short.")

    normalised = [re.sub(r"\W+", " ", text.lower()).strip() for text in spoken if text]
    if len(set(normalised)) < len(normalised):
        issues.append("Two scenes contain identical narration.")

    # Language/script consistency: the voice and caption font follow the language.
    devanagari, latin = _script_mix(" ".join(spoken))
    selected = str(language or "english").strip().lower()
    if selected == "hindi" and devanagari < max(10, latin // 4):
        issues.append("Language is Hindi but the narration is not written in Devanagari.")
    if selected == "hindi":
        for number, say in enumerate(spoken, start=1):
            if _has_isolated_latin_word(say):
                issues.append(
                    f"Hindi scene {number} drops the single Latin-script word(s) "
                    f"{', '.join(repr(w) for w in _isolated_latin_words(say)[:4])} into a "
                    "Hindi sentence; spell embedded terms and names in Devanagari or use a "
                    "complete English phrase or sentence."
                )
            if re.search(r"[0-9\u0966-\u096F]", say):
                issues.append(
                    f"Hindi scene {number} contains digits; write numbers in words "
                    "(the narrator speaks them as words)."
                )
    if selected == "english" and devanagari > 0:
        issues.append("Language is English but the narration contains Devanagari text.")
    if selected == "hinglish":
        if devanagari < 8 or latin < 8:
            issues.append(
                "Hinglish narration must genuinely mix Hindi in Devanagari with English in Latin script."
            )
        for number, say in enumerate(spoken, start=1):
            hindi_words = re.findall(r"[\u0900-\u097F]+", say)
            english_words = re.findall(r"[A-Za-z]+", say)
            if len(hindi_words) < 2 or len(english_words) < 2:
                # Scene-level mixing is guidance (the prompt asks for it), not a
                # hard gate: a scene may legitimately be one complete Hindi or
                # English passage. Script-level floors above still FAIL a
                # monolingual script, and the span/digit rules below still
                # FAIL forms the narration QA cannot verify.
                warnings.append(
                    f"Hinglish scene {number} should contain at least two Hindi words in Devanagari "
                    "and two English words in Latin script."
                )
            if _has_isolated_latin_word(say):
                issues.append(
                    f"Hinglish scene {number} drops the single Latin-script word(s) "
                    f"{', '.join(repr(w) for w in _isolated_latin_words(say)[:4])} into a "
                    "Hindi sentence; spell embedded loanwords and names in Devanagari or use a "
                    "complete English phrase or sentence."
                )
            if any(_DEVANAGARI.search(sentence)
                   and re.search(r"[0-9\u0966-\u096F]", sentence)
                   for sentence in re.split(r"(?<=[।.!?])\s+", say)):
                issues.append(
                    f"Hinglish scene {number} contains digits inside a Hindi sentence; "
                    "write numbers in words (the narrator speaks them as words)."
                )

    everything = " ".join([title, str(script.get("hook") or ""), *spoken]).lower()
    for pattern, description in _RISKY_PATTERNS:
        if re.search(pattern, everything, flags=re.IGNORECASE):
            issues.append(f"Unsafe claim: {description}.")
    category = str(script.get("category") or "").lower()
    if category in {"finance", "markets", "money"} and not re.search(
            r"(not\s+(investment|financial)\s+advice|educational?|education|shiksha|jaankari|"
            r"salah\s+nahi|advice\s+nahi|शैक्षणिक|सलाह\s+नहीं|जानकारी)", everything, flags=re.IGNORECASE):
        warnings.append("Finance script has no spoken educational disclaimer; the on-screen one is still shown.")

    # §9.4: provably wrong scientific constants fail; relations the checker
    # cannot prove are escalated to human review, never silently passed.
    from core.scientific_verification import verify_science
    science = verify_science(everything)
    issues.extend(f"Scientific error: {entry}" for entry in science.issues)
    warnings.extend(f"Science review: {entry}" for entry in science.review)

    status = "FAIL" if issues else ("REVIEW" if warnings else "PASS")
    return {
        "status": status, "issues": issues, "warnings": warnings,
        "metrics": {"scene_count": len(scenes), "total_words": total_words,
                    "scene_words": scene_words, "language": selected,
                    "estimated_seconds": round(total_words / 2.5, 1),
                    "science_status": science.status,
                    "science_verified": len(science.verified)},
    }


def assert_shorts_script(script, language: str = "english") -> dict:
    report = validate_shorts_script(script, language)
    if report["status"] == "FAIL":
        raise ValueError("Shorts script failed content QA: " + "; ".join(report["issues"]))
    return report


def shorts_language_diagnostics(script, language: str = "english") -> dict:
    """Deterministic, per-scene language diagnosis for targeted repair.

    The whole-script language gate in :func:`validate_shorts_script` answers
    "may this script be produced?". This answers the different, actionable
    question a repair loop needs: *which scenes* are wrong, and how. Valid
    scenes are never re-sent to the model, so a repair cannot silently rewrite
    narration that already passed (run 52350392506 burned both attempts on a
    full-script rewrite of an otherwise acceptable topic).
    """
    selected = str(language or "english").strip().lower()
    scenes = script.get("scenes") if isinstance(script, dict) else None
    scenes = scenes if isinstance(scenes, list) else []
    spoken = [str(scene.get("say") or "") if isinstance(scene, dict) else "" for scene in scenes]
    reasons = {}
    per_scene = []
    for number, say in enumerate(spoken, start=1):
        hindi_words = len(re.findall(r"[\u0900-\u097F]+", say))
        english_words = len(re.findall(r"[A-Za-z]+", say))
        reason = None
        if not say.strip():
            reason = "narration is empty"
        elif selected == "hindi":
            if hindi_words == 0:
                reason = "narration has no Devanagari Hindi"
            elif _isolated_latin_words(say):
                words = ", ".join(repr(word) for word in _isolated_latin_words(say)[:4])
                reason = (f"the Latin word(s) {words} sit inside a Hindi sentence; spell them "
                          "in Devanagari or use a complete English phrase of two or more words")
            elif re.search(r"[0-9\u0966-\u096F]", say):
                reason = "a Hindi sentence contains digits; write the number in words"
        elif selected == "hinglish":
            if hindi_words < 2 or english_words < 2:
                reason = ("needs at least two Hindi words in Devanagari and at least two "
                          "English words in Latin script")
            elif _isolated_latin_words(say):
                words = ", ".join(repr(word) for word in _isolated_latin_words(say)[:4])
                reason = (f"the Latin word(s) {words} sit inside a Hindi sentence; spell them "
                          "in Devanagari or use a complete English phrase of two or more words")
            elif any(_DEVANAGARI.search(sentence) and re.search(r"[0-9\u0966-\u096F]", sentence)
                     for sentence in re.split(r"(?<=[।.!?])\s+", say)):
                reason = "a Hindi sentence contains digits; write the number in words"
        elif selected == "english":
            if re.search(r"[\u0900-\u097F]", say):
                reason = "English narration contains Devanagari text"
        # An over-precise number is an independent defect: a scene can be
        # perfectly mixed-language and still carry a cardinal narrated QA
        # cannot verify, so this reason is appended rather than only used when
        # the language rule passed (run 52357415815 was exactly that case).
        number_runs = over_precise_number_phrases(say)
        if number_runs:
            number_reason = (f"a {len(number_runs[0].split())}-word spoken number is too long "
                             "for narrated QA; speak a rounded value in at most "
                             f"{MAX_SPOKEN_NUMBER_WORDS} number words and keep the exact "
                             "figure in the caption and claims")
            reason = f"{reason}; {number_reason}" if reason else number_reason
        if reason:
            reasons[number - 1] = reason
        per_scene.append({"scene": number, "hindi_words": hindi_words,
                          "english_words": english_words, "problem": reason})
    devanagari, latin = _script_mix(" ".join(spoken))
    return {
        "language": selected,
        "devanagari_chars": devanagari,
        "latin_chars": latin,
        "monolingual": bool(selected == "hinglish" and (devanagari < 8 or latin < 8)),
        "script_floor_ok": not (selected == "hinglish" and (devanagari < 8 or latin < 8)),
        "invalid_scenes": sorted(reasons),
        "reasons": reasons,
        "scenes": per_scene,
    }


def describe_shorts_language_failure(diagnostics: dict) -> str:
    """Actionable one-paragraph explanation for a failed language gate."""
    selected = diagnostics.get("language", "")
    reasons = diagnostics.get("reasons") or {}
    scenes = ", ".join(str(index + 1) for index in sorted(reasons)) or "none"
    # GitHub annotations are truncated (~1 KB) and a truncated tail hides the
    # provider/repair channel entirely (run 52362021132 lost everything after
    # "scene 3"). Name at most three scenes and count the rest.
    shown = sorted(reasons)[:3]
    detail = "; ".join(f"scene {index + 1}: {reasons[index]}" for index in shown)
    if len(reasons) > len(shown):
        detail += f"; … and {len(reasons) - len(shown)} more"
    return (f"{selected} language gate: {diagnostics.get('devanagari_chars', 0)} Devanagari "
            f"characters and {diagnostics.get('latin_chars', 0)} Latin characters across the "
            f"whole script; invalid scenes: {scenes}"
            + (f" ({detail})" if detail else "")
            + ("; the script is monolingual" if diagnostics.get("monolingual") else ""))
