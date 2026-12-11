"""Localize Docuframe narration without changing the research ledger."""
import copy
import hashlib
import json
import re
import unicodedata

def script_digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def localize(data, review, language):
    if language not in ("hi","hinglish"):
        raise ValueError("Unsupported localization language")
    if review.get("approved") is not True or review.get("script_sha256")!=script_digest(data):
        raise ValueError("Localization review must approve the exact original script")
    reviewer=review.get("reviewer")
    if review.get("language")!=language or not isinstance(reviewer,str) or not reviewer.strip():
        raise ValueError("Localization language and reviewer required")
    result=copy.deepcopy(data)
    lines=[line for take in result["script.json"]["takes"] for line in take["lines"]]
    translations=review["lines"]
    if len({line["id"] for line in lines})!=len(lines) or set(translations)!={line["id"] for line in lines}:
        raise ValueError("Translation must cover each original line exactly")
    for line in lines:
        row=translations[line["id"]]
        if set(row)!={"text","spoken"}:
            raise ValueError("Translation may only replace text and spoken fields")
        for field in ("text","spoken"):
            value=row[field]
            if not isinstance(value,str) or not value.strip() or len(value)>1000:
                raise ValueError("Invalid translated line")
            if language == "hi" and not re.search(r"[\u0900-\u097f]", value):
                raise ValueError("Hindi narration must use Devanagari")
            # A human-reviewed Hinglish line can be Roman Hindi, English
            # technical terminology, or mixed Devanagari and Latin script.
            # Character checks cannot establish linguistic fluency or that a
            # real TTS voice pronounces transliterated words correctly.
            if language == "hinglish" and not any(
                    unicodedata.category(char).startswith("L") for char in value):
                raise ValueError("Hinglish narration must contain letters")
            line[field]=value.strip()
    result["script.json"]["lang"]="hi"
    return result
