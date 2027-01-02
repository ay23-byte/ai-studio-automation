"""Best-effort phrase recovery. Cached audio always goes through fresh QA."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

_MAX = 24 * 1024 * 1024


def location(language, voice, text, rate, pitch):
    root = os.environ.get("STUDIO_EDGE_CACHE", "").strip()
    if not root or os.getenv("STUDIO_STRICT_NARRATION_QA") != "1" or not voice:
        return None
    key = [1, language, voice, text, rate, pitch, *(
        os.getenv(name, "") for name in (
            "STUDIO_HINDI_TTS_PRONUNCIATION_POLICY", "STUDIO_HINGLISH_EDGE_POLICY",
            "TTS_DELIVERY_PROFILE", "TTS_PRONUNCIATION_MAP", "STUDIO_EDGE_MODEL_TAG"))]
    return Path(root) / hashlib.sha256(json.dumps(key).encode()).hexdigest()


def save(key, wav, verified_hash):
    if key is None:
        return
    try:
        if not 44 < wav.stat().st_size <= _MAX:
            return
        data = wav.read_bytes()
        if hashlib.sha256(data).hexdigest() != verified_hash:
            return
        key.parent.mkdir(parents=True, exist_ok=True)
        # A single atomic record avoids pairing new metadata with old audio.
        with tempfile.TemporaryDirectory(dir=key.parent) as folder:
            tmp = Path(folder) / "record"
            tmp.write_bytes(hashlib.sha256(key.name.encode() + data).digest() + data)
            tmp.replace(key)
    except OSError:
        print("Edge checkpoint unavailable. Continuing with verified audio.")


def restore(key, wav):
    if key is None:
        return False
    try:
        if key.is_symlink() or not 76 < key.stat().st_size <= _MAX + 32:
            return False
        record = key.read_bytes()
        data = record[32:]
        if record[:32] != hashlib.sha256(key.name.encode() + data).digest():
            return False
        wav.write_bytes(data)
        return True
    except OSError:
        return False
