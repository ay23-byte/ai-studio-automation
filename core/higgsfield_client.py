"""Headless OpenHiggsfield-compatible visual generation adapter (optional, paid).

Upstream contract (wide-trace/open-higgsfield @ b16a0efe, read from source):

* Submit: ``POST {HF_API_BASE_URL}/{platform_path}`` with ``Authorization: Key <id:secret>``.
  ``platform_path`` comes from the upstream model mapper, not from the catalog id
  (for example ``kling-3-std`` maps to ``kling-video/v3.0/std/text-to-video``).
* Queued response carries ``request_id``, ``status_url`` and ``cancel_url``.
* Status: ``GET {HF_API_BASE_URL}/requests/{request_id}/status``.
* Terminal statuses: ``completed``, ``failed``, ``nsfw``, ``canceled``.
* Results: ``images[].url`` or ``video.url``.

Scope limits (deliberate):

* Only the generic body mapping is implemented. Models whose upstream mapper
  builds custom bodies (Soul, Kling 3 std/pro/4k, Seedance, Kling motion, Kling
  o1/o3) are reported as unsupported instead of guessed.
* Only text-to-media and start-frame-to-video are implemented. End frames,
  references, video and audio inputs are rejected until a verified mapping is
  captured in the catalog snapshot.
* The audited upstream defines no cancel method, so ``cancel_url`` is recorded
  but never called.
* Media must already be at an https URL that the caller is authorized to share.
  This adapter never uploads private files.

Cost safety: once a generation is accepted, no failure is retried at the
runtime level, because a retry would start a second paid job. Polling and
downloads retry inside the operation instead.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

import requests

from core import provider_runtime as pr

ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "config" / "providers" / "higgsfield_catalog.json"
UPSTREAM_COMMIT = "b16a0efe4d7e2707b56f8ccb02387fd2a9d2eddf"
UPSTREAM_REPO = "https://github.com/wide-trace/open-higgsfield"
TERMINAL_OK = frozenset({"completed"})
TERMINAL_FAILED = frozenset({"failed", "nsfw", "canceled"})
POLL_INTERVAL_SECONDS = 4.0
MAX_POLL_MISSES = 3
MAX_PROMPT_CHARACTERS = 2000
MAX_DOWNLOAD_BYTES = 800 * 1024 * 1024
GENERIC_BODY_KEYS = frozenset({"prompt", "aspect_ratio", "resolution", "duration", "image_url", "last_image_url"})
SETTING_TO_BODY = {"aspectRatio": "aspect_ratio", "resolution": "resolution", "duration": "duration"}
_MODEL_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{1,80}$")


class RequestRejected(ValueError):
    """A generation request does not match the model's verified capabilities. Nothing was sent."""


class DeadlineExceeded(pr.ProviderError):
    error_class = "deadline_exceeded"
    retryable = False


class GenerationRejected(pr.ProviderError):
    error_class = "generation_rejected"
    retryable = False


class ConnectFailure(pr.TransientFailure):
    """The request never reached the platform, so retrying cannot duplicate a job."""

    error_class = "connect_failure"


class AmbiguousSubmit(pr.ProviderError):
    """Submission may or may not have been accepted: never retried automatically."""

    error_class = "ambiguous_submit"
    retryable = False


# --------------------------------------------------------------------------- #
# Catalog and request validation (pure, no network)
# --------------------------------------------------------------------------- #
def load_catalog(path: Path | str = CATALOG_PATH) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("models"), list):
        raise ValueError("unsupported Higgsfield catalog snapshot")
    if data.get("upstream", {}).get("commit") != UPSTREAM_COMMIT:
        raise ValueError("catalog snapshot was not generated from the pinned upstream commit")
    return {"upstream": data["upstream"], "models": {m["id"]: m for m in data["models"]}}


def supported_modes(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Derive which request modes the snapshot verifies for a model. Empty dict = unsupported."""
    text = entry.get("probe_text") or {}
    start = entry.get("probe_start_frame") or {}
    text_keys = set(text.get("body_keys") or [])
    start_keys = set(start.get("body_keys") or [])
    text_path = text.get("path")
    start_path = start.get("path")
    if not text_path or "error" in text:
        return {}
    text_mode = (text_keys <= GENERIC_BODY_KEYS and "prompt" in text_keys
                 and not re.search(r"image-to-video|first-last", text_path))
    start_mode = bool(start_path and start_keys <= GENERIC_BODY_KEYS and "image_url" in start_keys
                      and not (start_path == text_path and text_mode))
    if not (text_mode or start_mode):
        return {}
    return {"text": text_mode, "start": start_mode, "text_path": text_path if text_mode else None,
            "start_path": start_path if start_mode else None,
            "text_keys": sorted(text_keys), "start_keys": sorted(start_keys)}


def _validate_setting(key: str, field: Mapping[str, Any], value: Any) -> Any:
    kind = field.get("type")
    if kind == "enum":
        if value not in field["values"]:
            raise RequestRejected(f"{key} must be one of {field['values']}")
        return value
    if kind == "range":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RequestRejected(f"{key} must be a number")
        if not field["min"] <= value <= field["max"]:
            raise RequestRejected(f"{key} must be between {field['min']} and {field['max']}")
        return value
    if kind == "boolean":
        if not isinstance(value, bool):
            raise RequestRejected(f"{key} must be true or false")
        return value
    raise RequestRejected(f"{key} has an unknown setting type")


def plan_request(catalog: Mapping[str, Any], model_id: str, *, surface: str, prompt: str,
                 settings: Mapping[str, Any] | None = None, start_url: str | None = None,
                 public_media_authorized: bool = False, unsupported_inputs: tuple[str, ...] = ()) -> dict:
    """Validate a generation request against the verified snapshot. Returns the exact submit plan."""
    if not _MODEL_ID.fullmatch(model_id or ""):
        raise RequestRejected("invalid model id")
    entry = catalog["models"].get(model_id)
    if entry is None:
        raise RequestRejected(f"model {model_id!r} is not in the pinned catalog snapshot")
    if entry["surface"] != surface:
        raise RequestRejected(f"model {model_id!r} produces {entry['surface']}, not {surface}")
    if unsupported_inputs:
        raise RequestRejected(f"inputs not supported by this adapter: {sorted(unsupported_inputs)}")
    if not isinstance(prompt, str) or not prompt.strip():
        raise RequestRejected("prompt is required")
    if len(prompt) > MAX_PROMPT_CHARACTERS:
        raise RequestRejected(f"prompt exceeds {MAX_PROMPT_CHARACTERS} characters")
    modes = supported_modes(entry)
    if not modes:
        raise RequestRejected(f"model {model_id!r} has no verified generic mapping in the snapshot")

    if start_url:
        if not modes["start"]:
            raise RequestRejected(f"model {model_id!r} has no verified start-frame mapping")
        if entry.get("role_caps", {}).get("start", 0) < 1:
            raise RequestRejected(f"model {model_id!r} does not accept a start frame")
        if not str(start_url).startswith("https://"):
            raise RequestRejected("start frame must be an https URL")
        if not public_media_authorized:
            raise RequestRejected("media URLs require public_media_authorized=True (privacy gate)")
        path, body_keys = modes["start_path"], modes["start_keys"]
    else:
        if not modes["text"]:
            raise RequestRejected(f"model {model_id!r} has no verified text-only mapping")
        path, body_keys = modes["text_path"], modes["text_keys"]

    settings = dict(settings or {})
    unknown = sorted(set(settings) - set(SETTING_TO_BODY) - set(entry["settings"]))
    if unknown:
        raise RequestRejected(f"unknown settings: {unknown}")
    body: dict[str, Any] = {"prompt": prompt.strip()}
    for setting, body_key in SETTING_TO_BODY.items():
        if setting not in entry["settings"]:
            if setting in settings:
                raise RequestRejected(f"{setting} is not a setting of {model_id!r}")
            continue
        if setting in settings:
            value = _validate_setting(setting, entry["settings"][setting], settings[setting])
        else:
            value = entry["settings"][setting]["default"]
        if body_key in body_keys:
            body[body_key] = value
        elif setting in settings:
            raise RequestRejected(f"{setting} is not sent by the verified mapping for {model_id!r}")
    if start_url:
        body["image_url"] = str(start_url)
    if set(body) - set(body_keys):
        raise RequestRejected("internal mapping mismatch")  # defensive: never send unverified keys
    return {"model": model_id, "surface": surface, "path": path, "body": body,
            "upstream_commit": UPSTREAM_COMMIT, "mapping": "generic"}


# --------------------------------------------------------------------------- #
# HTTP platform (transport is injectable for tests)
# --------------------------------------------------------------------------- #
def _classify_response(response: Any) -> None:
    status = response.status_code
    if 200 <= status < 300:
        return
    try:
        payload = response.json()
    except ValueError:
        payload = None
    detail = payload.get("detail") if isinstance(payload, dict) else None
    message = str(detail) if isinstance(detail, str) and detail else f"platform returned HTTP {status}"
    retry_after = None
    raw = response.headers.get("Retry-After") if getattr(response, "headers", None) else None
    if raw and raw.strip().isdigit():
        retry_after = float(raw.strip())
    if status == 429:
        raise pr.RateLimited(message, retry_after=retry_after, status=status)
    if status in (408, 500, 502, 503, 504):
        raise pr.TransientFailure(message, retry_after=retry_after, status=status)
    if status in (401, 403):
        raise pr.AuthenticationFailure(message, status=status)
    raise pr.InvalidRequest(message, status=status)


class HiggsfieldPlatform:
    def __init__(self, *, base_url: str, api_key: str, session: Any | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 poll_interval: float = POLL_INTERVAL_SECONDS):
        if not base_url.startswith("https://") and not base_url.startswith("http://127.0.0.1"):
            raise ValueError("HF_API_BASE_URL must be an https URL")
        if api_key.count(":") != 1:
            raise ValueError("platform key must be in id:secret form")
        self.base_url = base_url.rstrip("/")
        self._auth = f"Key {api_key}"
        self._session = session or requests.Session()
        self._sleep = sleep
        self._clock = clock
        self._poll_interval = poll_interval

    def _request(self, method: str, path: str, *, body: Mapping[str, Any] | None = None,
                 timeout: float = 30.0, stream: bool = False) -> Any:
        url = f"{self.base_url}{path}"
        headers = {"Authorization": self._auth}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            response = self._session.request(method, url, headers=headers, json=body, timeout=timeout,
                                             stream=stream)
        except requests.exceptions.ConnectionError as exc:
            raise ConnectFailure(f"connection failed before sending: {type(exc).__name__}") from exc
        except requests.exceptions.RequestException as exc:
            # Timeouts after sending are ambiguous; callers decide whether that is retryable.
            raise pr.ProviderError(f"request failed: {type(exc).__name__}", retryable=False) from exc
        _classify_response(response)
        if stream:
            return response
        try:
            return response.json()
        except ValueError as exc:
            raise pr.InvalidOutput("platform returned a non-JSON body") from exc

    def submit(self, plan: Mapping[str, Any], *, timeout: float) -> dict:
        try:
            payload = self._request("POST", f"/{plan['path']}", body=plan["body"], timeout=timeout)
        except ConnectFailure:
            raise  # never sent: the runtime may retry safely
        except pr.ProviderError as exc:
            if exc.status is not None and exc.status < 500:
                raise  # explicit rejection (4xx, including 429): nothing was queued
            raise AmbiguousSubmit(f"submission outcome unknown: {exc}", status=exc.status) from exc
        request_id = payload.get("request_id") if isinstance(payload, dict) else None
        if not isinstance(request_id, str) or not request_id:
            raise AmbiguousSubmit("accepted submission returned no request_id")
        return {"request_id": request_id, "status": str(payload.get("status") or "queued"),
                "status_url": str(payload.get("status_url") or ""), "cancel_url": str(payload.get("cancel_url") or "")}

    def wait(self, request_id: str, *, deadline: float, timeout: float) -> dict:
        misses = 0
        path = f"/requests/{requests.utils.quote(request_id, safe='')}/status"
        while True:
            if self._clock() >= deadline:
                raise DeadlineExceeded(f"no terminal status before the deadline (request {request_id[:12]})")
            try:
                payload = self._request("GET", path, timeout=timeout)
                misses = 0
            except pr.ProviderError as exc:
                misses += 1
                if misses >= MAX_POLL_MISSES:
                    raise DeadlineExceeded(f"status polling failed {misses} times: {exc.error_class}") from exc
                self._sleep(self._poll_interval)
                continue
            status = str(payload.get("status") or "unknown") if isinstance(payload, dict) else "unknown"
            if status in TERMINAL_OK or status in TERMINAL_FAILED:
                return payload
            self._sleep(self._poll_interval)

    @staticmethod
    def result_urls(status_payload: Mapping[str, Any]) -> list[str]:
        urls: list[str] = []
        for item in status_payload.get("images") or []:
            if isinstance(item, dict) and isinstance(item.get("url"), str):
                urls.append(item["url"])
        video = status_payload.get("video")
        if isinstance(video, dict) and isinstance(video.get("url"), str):
            urls.append(video["url"])
        return urls


def detect_kind(head: bytes) -> str | None:
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def validate_asset(path: Path, allowed_kinds: tuple[str, ...]) -> dict:
    """Confirm a file is a plausible media asset of an allowed container. Returns its metadata."""
    size = path.stat().st_size if path.is_file() else 0
    if size < 1024:
        raise pr.InvalidOutput("asset is missing or implausibly small")
    with path.open("rb") as handle:
        kind = detect_kind(handle.read(16))
    if kind is None or kind not in allowed_kinds:
        raise pr.InvalidOutput(f"asset is not one of {allowed_kinds}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"bytes": size, "sha256": digest.hexdigest(), "kind": kind}


def download_asset(platform: HiggsfieldPlatform, url: str, destination_stem: Path, *,
                   allowed_kinds: tuple[str, ...], attempts: int = 3, timeout: float = 60.0,
                   sleep: Callable[[float], None] = time.sleep) -> tuple[Path, dict]:
    """Stream a result to disk, validate it, and name it by its detected container."""
    if not url.startswith("https://"):
        raise pr.InvalidOutput("result URL is not https")
    destination_stem.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        temporary: Path | None = None
        try:
            response = platform._session.request("GET", url, timeout=timeout, stream=True)
            if response.status_code != 200:
                raise pr.TransientFailure(f"asset download returned HTTP {response.status_code}",
                                          status=response.status_code)
            declared = int(response.headers.get("Content-Length") or 0)
            if declared > MAX_DOWNLOAD_BYTES:
                raise pr.InvalidOutput("asset exceeds the download size limit")
            with tempfile.NamedTemporaryFile(dir=destination_stem.parent, prefix=".download-",
                                             delete=False) as handle:
                temporary = Path(handle.name)
                written = 0
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    written += len(chunk)
                    if written > MAX_DOWNLOAD_BYTES:
                        raise pr.InvalidOutput("asset exceeds the download size limit")
                    handle.write(chunk)
            info = validate_asset(temporary, allowed_kinds)
            final = destination_stem.with_suffix("." + info["kind"])
            os.replace(temporary, final)
            return final, info
        except pr.ProviderError:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            raise
        except requests.exceptions.RequestException as exc:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            last = exc
        if attempt < attempts:
            sleep(pr.backoff_delay(attempt))
    raise pr.TransientFailure(f"asset download failed after {attempts} attempts: {type(last).__name__}")


# --------------------------------------------------------------------------- #
# Provider registration
# --------------------------------------------------------------------------- #
def _spec(provider_id: str, kind: str, priority: int) -> pr.ProviderSpec:
    return pr.ProviderSpec(
        provider_id=provider_id,
        kind=kind,
        version=f"openhiggsfield@{UPSTREAM_COMMIT[:8]}",
        license=("unknown: upstream has no LICENSE file at the pinned commit; platform terms apply; "
                 "generated-output rights are not established"),
        commercial_use=None,
        cost_class="paid_metered",
        hardware="remote",
        media_formats=frozenset({"png", "jpg", "webp"} if kind == "image" else {"mp4"}),
        required_env=("HF_API_BASE_URL", "HIGGSFIELD_API_KEY"),
        requires_authorization=True,
        timeout_seconds=30.0,
        max_attempts=2,
        max_total_seconds=900.0,
        priority=priority,
        cacheable=True,
        estimated_cost_usd=None,
        upstream=f"{UPSTREAM_REPO}@{UPSTREAM_COMMIT[:8]}",
    )


HIGGSFIELD_IMAGE = _spec("higgsfield-image", "image", priority=60)
HIGGSFIELD_VIDEO = _spec("higgsfield-video", "video", priority=60)


def register(registry: pr.ProviderRegistry) -> pr.ProviderRegistry:
    for spec in (HIGGSFIELD_IMAGE, HIGGSFIELD_VIDEO):
        if spec.provider_id not in {s.provider_id for s in registry.all()}:
            registry.register(spec)
    return registry


def generate(runtime: pr.ProviderRuntime, *, provider_id: str, model_id: str, prompt: str,
             output_dir: Path, settings: Mapping[str, Any] | None = None, start_url: str | None = None,
             public_media_authorized: bool = False, catalog: Mapping[str, Any] | None = None,
             platform_factory: Callable[[Mapping[str, str]], HiggsfieldPlatform] | None = None,
             sleep: Callable[[float], None] = time.sleep) -> pr.CallResult:
    """Run one generation through the shared runtime.

    Raises ``ProviderUnavailable`` (not authorized, not configured, breaker open, budget spent) or
    ``ProviderFailed``. On success the returned ``CallResult.value`` is a validated file under
    ``output_dir`` named by request signature, with a ``.provenance.json`` sidecar.
    """
    spec = runtime.registry.get(provider_id)
    allowed = ("png", "jpg", "webp") if spec.kind == "image" else ("mp4",)
    catalog = catalog or load_catalog()
    plan = plan_request(catalog, model_id, surface=spec.kind, prompt=prompt, settings=settings,
                        start_url=start_url, public_media_authorized=public_media_authorized)
    captured: dict[str, Any] = {}
    staging = output_dir / f".staging-{hashlib.sha256(repr(plan).encode()).hexdigest()[:16]}"

    def make_platform() -> HiggsfieldPlatform:
        if platform_factory is not None:
            return platform_factory(runtime.env)
        return HiggsfieldPlatform(base_url=runtime.env["HF_API_BASE_URL"],
                                  api_key=runtime.env["HIGGSFIELD_API_KEY"], sleep=sleep)

    def operation(request: Mapping[str, Any], *, timeout: float) -> Path:
        platform = make_platform()
        queued = platform.submit(request, timeout=timeout)
        captured["request_id"] = queued["request_id"]
        # From here on a retry would create a second paid job, so every failure is terminal.
        try:
            status = platform.wait(queued["request_id"], deadline=time.monotonic() + spec.max_total_seconds,
                                   timeout=timeout)
            if str(status.get("status")) in TERMINAL_FAILED:
                raise GenerationRejected(f"generation ended with status {status.get('status')}")
            urls = HiggsfieldPlatform.result_urls(status)
            if not urls:
                raise pr.InvalidOutput("completed generation returned no asset URL")
            captured["asset_host"] = _host(urls[0])
            path, _info = download_asset(platform, urls[0], staging / "asset", allowed_kinds=allowed,
                                         timeout=timeout, sleep=sleep)
            return path
        except pr.ProviderError as exc:
            exc.retryable = False  # post-submission failures are never retried by the runtime
            raise

    try:
        result = runtime.call(provider_id, plan, operation,
                              validate=lambda path: validate_asset(Path(path), allowed))
        output_dir.mkdir(parents=True, exist_ok=True)
        source = Path(result.value)
        final = output_dir / f"{provider_id}-{result.signature[:16]}{source.suffix}"
        temporary = final.with_name(final.name + ".partial")
        shutil.copyfile(source, temporary)
        os.replace(temporary, final)
        info = validate_asset(final, allowed)
        _write_provenance(final, {
            "provider_id": provider_id, "model_id": model_id, "platform_path": plan["path"],
            "signature": result.signature, "from_cache": result.from_cache, "attempts": result.attempts,
            "request_id": captured.get("request_id"), "asset_host": captured.get("asset_host"),
            "upstream_commit": UPSTREAM_COMMIT, "start_frame_used": bool(start_url), **info,
        })
        result.value = final
        return result
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _write_provenance(asset: Path, record: Mapping[str, Any]) -> None:
    payload = {**record, "retrieved_at_epoch": int(time.time())}
    pr._atomic_write_text(asset.with_name(asset.name + ".provenance.json"), json.dumps(payload, indent=2, sort_keys=True))
