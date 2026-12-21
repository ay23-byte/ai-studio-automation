"""Provision the pinned public speech models without a Hub metadata storm.

Each Indic CI runner provisions the exact pinned Qwen files locally.
A GitHub cache hit is not proof that multi-GB model shards were restored.
This is model provisioning, never acceptance.
"""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import re
import time

from src.narration_qwen_asr import QWEN_MODEL, QWEN_REVISION

# Exact files in the official pinned model revision. Do not fetch an
# unversioned model, browse the recursive tree for every job, or substitute
# a smaller model after a rate limit.
# https://huggingface.co/Qwen/Qwen3-ASR-1.7B/tree/7278e1e70fe206f11671096ffdd38061171dd6e5
QWEN_FILES = (
    "chat_template.json", "config.json", "generation_config.json", "merges.txt",
    "model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors",
    "model.safetensors.index.json", "preprocessor_config.json",
    "tokenizer_config.json", "vocab.json",
)
# Official SHA256 values from the two pinned Hugging Face file pages.
QWEN_SHARD_SHA256 = {
    "model-00001-of-00002.safetensors": "a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6",
    "model-00002-of-00002.safetensors": "6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc",
}
_TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


def _retry_after(headers, now=None):
    value = headers.get("Retry-After", "")
    if value:
        try:
            return max(0, int(value))
        except (ValueError, TypeError):
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                return max(0, (date - (now or datetime.now(timezone.utc))).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    # Hub rate-limit header reports seconds remaining in the rate window.
    # Honor it rather than immediately retrying the same quota-limited API.
    reset = re.search(r"(?:^|[;,]\s*)t=(\d+)", headers.get("RateLimit", ""), re.I)
    return int(reset.group(1)) if reset else 0


def retry_hub(operation, *, sleep=time.sleep, attempts=5, wait_budget=900):
    """Retry only documented transient transport/status failures, bounded.

    Respect Retry-After/server reset. Authentication, missing assets, checksum
    errors and invalid revisions never become retries or model substitutions.
    """
    from httpx import TransportError
    waited = 0
    for attempt in range(attempts):
        try:
            return operation()
        except Exception as exc:
            # Hub wrappers can surface a LocalEntryNotFoundError with an
            # HTTP exception as its cause. Inspect the bounded cause chain
            # rather than retrying all local missing-file errors.
            cause = exc
            response = None
            transient_transport = False
            for _ in range(4):
                if cause is None:
                    break
                candidate = getattr(cause, "response", None)
                if candidate is not None:
                    response = candidate
                    break
                transient_transport |= isinstance(cause, (TransportError, TimeoutError, ConnectionError))
                cause = cause.__cause__
            status = getattr(response, "status_code", None)
            transient = status in _TRANSIENT_STATUS if status is not None else transient_transport
            if not transient or attempt + 1 == attempts:
                raise
            headers = getattr(response, "headers", {}) if response is not None else {}
            delay = max(30 * (2 ** attempt), _retry_after(headers))
            if waited + delay > wait_budget:
                raise RuntimeError("Hub retry wait budget exhausted; no model was substituted") from exc
            print(f"Transient model download failure ({status or type(exc).__name__}); "
                  f"respecting retry delay {delay:.0f}s ({attempt+1}/{attempts-1}).", flush=True)
            sleep(delay)
            waited += delay


def verify_qwen_snapshot(directory, *, shard_hashes=QWEN_SHARD_SHA256):
    root = Path(directory)
    if root.name != QWEN_REVISION or not root.is_dir():
        raise ValueError("Exact pinned Qwen snapshot directory required")
    for filename in QWEN_FILES:
        path = root / filename
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Pinned Qwen snapshot missing {filename}")
    index = json.loads((root/"model.safetensors.index.json").read_text(encoding="utf-8"))
    if set(index.get("weight_map", {}).values()) != set(QWEN_SHARD_SHA256):
        raise ValueError("Qwen shard index does not match the official pinned checkpoint")
    for filename, expected in shard_hashes.items():
        with (root/filename).open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"Pinned Qwen shard fingerprint mismatch: {filename}")
    return str(root.resolve())


def provision_qwen(*, offline=False, download=None, verify=verify_qwen_snapshot, retry=retry_hub):
    """Get only exact pinned files, from local cache first; no recursive tree request."""
    from huggingface_hub.errors import LocalEntryNotFoundError
    if download is None:
        from huggingface_hub import hf_hub_download
        download = hf_hub_download
    root = None
    for filename in QWEN_FILES:
        def fetch(local):
            return Path(download(repo_id=QWEN_MODEL, filename=filename,
                                 revision=QWEN_REVISION, local_files_only=local))
        try:
            path = fetch(True)
        except (LocalEntryNotFoundError, FileNotFoundError):
            if offline:
                raise RuntimeError(f"Shared pinned Qwen cache is incomplete: {filename}") from None
            print(f"Fetching missing pinned Qwen asset: {filename}", flush=True)
            path = retry(lambda: fetch(False))
        if path.name != filename or path.parent.name != QWEN_REVISION:
            raise ValueError("Unexpected model file location or revision")
        if root is None:
            root = path.parent
        elif root != path.parent:
            raise ValueError("Model files did not resolve to one pinned snapshot")
    verified = verify(root)
    print(f"Verified all {len(QWEN_FILES)} pinned Qwen assets on this runner: {QWEN_REVISION}", flush=True)
    return verified


if __name__ == "__main__":
    print(provision_qwen(offline=os.environ.get("STUDIO_QWEN_CACHE_ONLY") == "1"), flush=True)
