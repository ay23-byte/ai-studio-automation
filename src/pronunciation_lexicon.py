"""Shipped pronunciation lexicon: categorized spoken-form substitutions.

Mission 03 item 7. The mechanism for pronunciation substitution already existed
(``core.voice._apply_pronunciation_map`` driven by the flat ``TTS_PRONUNCIATION_MAP``
environment variable) but shipped no vocabulary, so every channel had to invent its
own overrides and nothing was reviewable. This module supplies the missing half: one
versioned, categorized, evidence-cited data file whose entries feed the existing
substitution engine.

Design rules, inherited from the Mission 02 contract work:

* **Profiles, not engines.** No second pronunciation pipeline is added. The substitution
  itself stays in ``core/voice.py``; this only decides *which* pairs reach it.
* **Fail closed on configuration.** A malformed or note-less lexicon raises before
  synthesis, exactly like ``parse_pronunciation_map`` -- an invalid map must never
  silently degrade to "no overrides" in the middle of a build.
* **Deterministic.** Category order is fixed by the file's ``categories`` keys, and the
  resolved mapping is a plain dict built in that order, so two runs on the same commit
  substitute identically.
* **Meaning-preserving.** Entries change how a word is *written for the voice*, never
  what the narration says. The authored script remains the reference text that
  independent ASR is compared against.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = REPO_ROOT / "config" / "pronunciation_lexicon.json"
SCHEMA = "pronunciation_lexicon_v1"
LANGUAGES = frozenset({"english", "hindi", "hinglish"})
CATEGORY_ORDER = (
    "scientific_terms", "historical_names", "geographical_locations",
    "technical_vocabulary", "acronyms", "numbers_dates",
)
# A substitution may not rewrite a token into something that still needs rewriting,
# and must not smuggle markup or a timing hint into the spoken form.
_SAFE_SPOKEN = re.compile(r"^[\w\s.\-,'ऀ-ॿaulT]*$", re.UNICODE)
# Every entry must cite something checkable: a Actions run id, a dispatch, a batch
# label, or the in-repo authority for the rule. This is what makes the
# addition_policy enforceable instead of aspirational.
_EVIDENCE = re.compile(r"(run\s+\d{6,}|dispatch|batch\s+[A-Z]\d|core/|src/|tests/)", re.IGNORECASE)


class LexiconError(ValueError):
    """Raised when the shipped lexicon is unusable. Never fall back silently."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise LexiconError(message)


def validate_lexicon(data: Any, *, source: str = "lexicon") -> dict[str, Any]:
    _require(isinstance(data, dict), f"{source}: expected a JSON object")
    _require(data.get("schema") == SCHEMA,
             f"{source}: unsupported schema {data.get('schema')!r}, expected {SCHEMA!r}")
    _require(isinstance(data.get("version"), str) and data["version"].strip(),
             f"{source}: version must be a non-empty string")
    _require(isinstance(data.get("addition_policy"), str) and data["addition_policy"].strip(),
             f"{source}: addition_policy is required, so the provenance rule travels with the data")
    categories = data.get("categories")
    _require(isinstance(categories, dict), f"{source}: categories must be an object")
    unknown = sorted(set(categories) - set(CATEGORY_ORDER))
    _require(not unknown, f"{source}: unknown categories {unknown}; known: {list(CATEGORY_ORDER)}")
    seen: dict[tuple[str, str], str] = {}
    for name in CATEGORY_ORDER:
        entries = categories.get(name, [])
        _require(isinstance(entries, list), f"{source}: category {name} must be a list")
        for position, entry in enumerate(entries):
            label = f"{source}: {name}[{position}]"
            _require(isinstance(entry, dict), f"{label}: entry must be an object")
            written = entry.get("written")
            _require(isinstance(written, str) and written.strip(), f"{label}: written is required")
            _require("spoken" in entry, f"{label}: spoken is required (use null for an exclusion)")
            spoken = entry["spoken"]
            _require(spoken is None or (isinstance(spoken, str) and spoken.strip()),
                     f"{label}: spoken must be a non-empty string or null")
            if isinstance(spoken, str):
                _require(bool(_SAFE_SPOKEN.match(spoken)),
                         f"{label}: spoken form {spoken!r} contains unsupported characters")
            languages = entry.get("languages")
            _require(isinstance(languages, list) and languages, f"{label}: languages must be a non-empty list")
            _require(set(languages) <= LANGUAGES,
                     f"{label}: unsupported languages {sorted(set(languages) - LANGUAGES)}")
            note = entry.get("note")
            _require(isinstance(note, str) and len(note.strip()) >= 12,
                     f"{label}: every entry needs a note naming the run, dispatch or authority "
                     f"behind it (see addition_policy); speculative phonetics are rejected")
            _require(bool(_EVIDENCE.search(note)),
                     f"{label}: the note must cite checkable evidence -- a run id, a dispatch, "
                     f"a batch label, or a file path -- not merely an opinion about the word")
            key = (written.casefold(),)
            for language in languages:
                pair = (written.casefold(), language)
                if pair in seen and spoken is not None and seen[pair] != spoken:
                    raise LexiconError(
                        f"{label}: {written!r} is already mapped to {seen[pair]!r} for {language!r}; "
                        "conflicting pronunciation entries must be reconciled, not shadowed")
                seen[pair] = spoken if isinstance(spoken, str) else ""
    return data


def load_lexicon(path: str | Path | None = None) -> dict[str, Any]:
    """Read and validate the lexicon. Missing or malformed data is an error."""
    target = Path(path) if path else DEFAULT_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LexiconError(f"pronunciation lexicon is missing: {target}") from exc
    except (OSError, ValueError) as exc:
        raise LexiconError(f"pronunciation lexicon at {target} is unreadable: {exc}") from exc
    return validate_lexicon(data, source=target.name)


def lexicon_version(data: dict[str, Any] | None = None) -> str:
    return str((data or load_lexicon()).get("version"))


def lexicon_digest(data: dict[str, Any] | None = None) -> str:
    """Stable hash of the resolved content, for reproducibility manifests."""
    resolved = _canonical_payload(data or load_lexicon())
    return hashlib.sha256(json.dumps(resolved, ensure_ascii=False, sort_keys=True)
                          .encode("utf-8")).hexdigest()


def _canonical_payload(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for name in CATEGORY_ORDER:
        for entry in data["categories"].get(name, []):
            rows.append({"category": name, "written": entry["written"],
                         "spoken": entry["spoken"], "languages": sorted(entry["languages"])})
    return rows


def _entries_for(data: dict[str, Any], language: str,
                 categories: Iterable[str] | None) -> list[tuple[str, dict[str, Any]]]:
    wanted = set(categories) if categories else set(CATEGORY_ORDER)
    unknown = sorted(wanted - set(CATEGORY_ORDER))
    _require(not unknown, f"unknown lexicon categories {unknown}")
    rows = []
    for name in CATEGORY_ORDER:
        if name not in wanted:
            continue
        for entry in data["categories"].get(name, []):
            if language in entry["languages"]:
                rows.append((name, entry))
    return rows


def substitutions(language: str, *, categories: Iterable[str] | None = None,
                  data: dict[str, Any] | None = None) -> dict[str, str]:
    """written -> spoken pairs for one language, in deterministic category order."""
    resolved: dict[str, str] = {}
    for _name, entry in _entries_for(data or load_lexicon(), language, categories):
        if entry["spoken"] is None:
            continue
        resolved[entry["written"]] = str(entry["spoken"])
    return resolved


def exclusions(language: str, *, data: dict[str, Any] | None = None) -> dict[str, str]:
    """Written forms carrying an explicit ``spoken: null`` and the note that protects them."""
    return {entry["written"]: entry["note"]
            for _name, entry in _entries_for(data or load_lexicon(), language, None)
            if entry["spoken"] is None}


def resolve_map(language: str, *, overrides: dict[str, str] | None = None,
                categories: Iterable[str] | None = None,
                data: dict[str, Any] | None = None) -> dict[str, str]:
    """The effective mapping: shipped lexicon first, caller overrides last.

    Precedence is deliberate -- a channel or a single build may correct a word without
    editing repository data, and that correction must win.
    """
    mapping = substitutions(language, categories=categories, data=data)
    for source, spoken in (overrides or {}).items():
        if isinstance(source, str) and isinstance(spoken, str) and source.strip() and spoken.strip():
            mapping[source.strip()] = spoken.strip()
    return mapping


def applied_entries(text: str, mapping: dict[str, str]) -> list[dict[str, str]]:
    """Which substitutions actually matched, for the pronunciation report.

    Word-boundary logic mirrors ``core.voice._apply_pronunciation_map`` so the report
    cannot claim an entry fired when the engine left it alone.
    """
    import unicodedata

    source = str(text or "")
    hits = []
    for written, spoken in sorted(mapping.items(), key=lambda item: -len(item[0])):
        if not written:
            continue
        for match in re.finditer(re.escape(written), source, re.IGNORECASE):
            left = source[match.start() - 1] if match.start() else ""
            right = source[match.end()] if match.end() < len(source) else ""

            def is_word_part(char: str) -> bool:
                return bool(char) and (char == "_" or unicodedata.category(char)[0] in "LMN")

            if is_word_part(left) or is_word_part(right):
                continue
            hits.append({"written": written, "spoken": spoken})
    return hits


def summary(language: str, *, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Machine-readable snapshot to store in a narration report."""
    payload = data or load_lexicon()
    rows = _entries_for(payload, language, None)
    per_category = {}
    for name, _entry in rows:
        per_category[name] = per_category.get(name, 0) + 1
    return {
        "schema": SCHEMA,
        "version": lexicon_version(payload),
        "digest": lexicon_digest(payload),
        "language": language,
        "entries": len(rows),
        "substitutions": len(substitutions(language, data=payload)),
        "exclusions": len(exclusions(language, data=payload)),
        "per_category": per_category,
    }
