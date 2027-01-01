"""Shared provider contract, routing and resilience runtime.

Every external or optional capability (speech, image, video, animation,
research, SEO, transcription) is described by a :class:`ProviderSpec` and
invoked through :class:`ProviderRuntime`. The runtime provides:

* capability-based routing (kind, language, priority, availability);
* authorization and configuration checks that report environment-variable
  *names* only, never values;
* bounded retries with exponential backoff and jitter, retrying only errors
  that declare themselves retryable;
* a per-provider circuit breaker with a single half-open recovery probe;
* a per-run budget (call counts and an optional cost cap that fails closed when
  the provider's cost is unknown);
* a content-addressed artifact cache keyed by a deterministic request signature;
* structured, redacted diagnostics.

Invariants:

* A failed provider is never reported as a success. ``call`` either returns a
  validated value or raises ``ProviderUnavailable`` / ``ProviderFailed``.
* ``call_optional`` converts unavailability into ``None`` plus a diagnostic so an
  optional provider cannot stop an otherwise valid run; it never fabricates a
  result.
* Hard network timeouts belong to the operation (it receives ``timeout``). The
  runtime enforces the overall ``max_total_seconds`` deadline between attempts.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import tempfile
import threading
import math
from decimal import Decimal
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit, urlunsplit

KINDS = frozenset({"speech", "image", "video", "animation", "research", "seo", "transcription"})
COST_CLASSES = frozenset({"local", "free", "free_quota", "paid_metered", "paid_subscription"})
PAID_COST_CLASSES = frozenset({"paid_metered", "paid_subscription"})
ANY_LANGUAGE = "*"
_CONFIG_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,80}$")
_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH)", re.I)


# --------------------------------------------------------------------------- #
# Contract
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ProviderSpec:
    provider_id: str
    kind: str
    version: str
    license: str
    commercial_use: bool | None  # None = not reviewed; never treated as permission
    cost_class: str
    hardware: str  # "cpu", "gpu", "remote" or a free-text requirement
    languages: frozenset[str] = frozenset({ANY_LANGUAGE})
    media_formats: frozenset[str] = frozenset()
    required_env: tuple[str, ...] = ()
    requires_authorization: bool = False
    timeout_seconds: float = 30.0
    max_attempts: int = 3
    max_total_seconds: float = 600.0
    priority: int = 100
    cacheable: bool = False
    estimated_cost_usd: float | None = None
    upstream: str = ""

    def __post_init__(self) -> None:
        problems = self.validate()
        if problems:
            raise ValueError(f"invalid provider spec {self.provider_id!r}: {'; '.join(problems)}")

    def validate(self) -> list[str]:
        problems: list[str] = []
        if not re.fullmatch(r"[a-z][a-z0-9-]{2,60}", self.provider_id or ""):
            problems.append("provider_id must be lowercase kebab-case")
        if self.kind not in KINDS:
            problems.append(f"kind must be one of {sorted(KINDS)}")
        if not self.version or len(self.version) > 80:
            problems.append("version is required")
        if not self.license:
            problems.append("license must be recorded (use 'unknown' when not reviewed)")
        if self.commercial_use not in (True, False, None):
            problems.append("commercial_use must be True, False or None")
        if self.cost_class not in COST_CLASSES:
            problems.append(f"cost_class must be one of {sorted(COST_CLASSES)}")
        if self.cost_class in PAID_COST_CLASSES and not self.requires_authorization:
            problems.append("paid providers must require explicit authorization")
        if not 0 < self.timeout_seconds <= 3600:
            problems.append("timeout_seconds must be in (0, 3600]")
        if not 1 <= self.max_attempts <= 5:
            problems.append("max_attempts must be between 1 and 5")
        if not self.timeout_seconds <= self.max_total_seconds <= 7200:
            problems.append("max_total_seconds must be >= timeout_seconds and <= 7200")
        if self.estimated_cost_usd is not None and self.estimated_cost_usd < 0:
            problems.append("estimated_cost_usd cannot be negative")
        for name in self.required_env:
            if not _CONFIG_NAME.fullmatch(name):
                problems.append(f"required_env entry is not an environment variable name: {name!r}")
        if not self.languages:
            problems.append("languages cannot be empty")
        return problems

    @property
    def authorization_variable(self) -> str:
        return "STUDIO_AUTHORIZE_" + self.provider_id.upper().replace("-", "_")

    def supports_language(self, language: str | None) -> bool:
        return language is None or ANY_LANGUAGE in self.languages or language in self.languages


def authorization_gaps(spec: ProviderSpec, env: Mapping[str, str]) -> list[str]:
    """Return the *names* of missing authorization flags and configuration. Never values."""
    gaps: list[str] = []
    if spec.requires_authorization and env.get(spec.authorization_variable, "").strip() != "1":
        gaps.append(spec.authorization_variable)
    for name in spec.required_env:
        if not env.get(name, "").strip():
            gaps.append(name)
    return gaps


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class ProviderError(Exception):
    """A provider call failed. ``retryable`` decides whether the runtime may retry."""

    error_class = "provider_error"
    retryable = False

    def __init__(self, message: str, *, retryable: bool | None = None,
                 retry_after: float | None = None, status: int | None = None):
        super().__init__(message)
        if retryable is not None:
            self.retryable = retryable
        self.retry_after = retry_after
        self.status = status


class RateLimited(ProviderError):
    error_class = "rate_limited"
    retryable = True


class TransientFailure(ProviderError):
    error_class = "transient"
    retryable = True


class AuthenticationFailure(ProviderError):
    error_class = "authentication"
    retryable = False


class InvalidRequest(ProviderError):
    error_class = "invalid_request"
    retryable = False


class InvalidOutput(ProviderError):
    error_class = "invalid_output"
    retryable = False


class ProviderUnavailable(Exception):
    """The provider was not attempted: not authorized, not configured, breaker open or budget spent."""

    def __init__(self, provider_id: str, reason: str, detail: str = ""):
        super().__init__(f"{provider_id}: {reason}" + (f" ({detail})" if detail else ""))
        self.provider_id = provider_id
        self.reason = reason
        self.detail = detail


class ProviderFailed(Exception):
    """The provider was attempted and did not produce a valid result."""

    def __init__(self, provider_id: str, error_class: str, attempts: int, message: str):
        super().__init__(f"{provider_id} failed after {attempts} attempt(s): {error_class}")
        self.provider_id = provider_id
        self.error_class = error_class
        self.attempts = attempts
        self.message = message


class AllProvidersUnavailable(Exception):
    def __init__(self, kind: str, language: str | None, reasons: list[dict]):
        super().__init__(f"no {kind} provider produced a valid result for {language or 'any language'}")
        self.kind = kind
        self.language = language
        self.reasons = reasons


class BudgetExceeded(ProviderUnavailable):
    def __init__(self, provider_id: str, detail: str):
        super().__init__(provider_id, "budget_exhausted", detail)


# --------------------------------------------------------------------------- #
# Retry and circuit breaking
# --------------------------------------------------------------------------- #
def backoff_delay(attempt: int, *, base: float = 1.0, cap: float = 30.0,
                  retry_after: float | None = None, rng: Callable[[], float] = random.random) -> float:
    """Exponential backoff with jitter, bounded by ``cap``.

    ``attempt`` is 1 for the wait after the first failure. The jitter factor is
    drawn from [0.5, 1.0) so concurrent runs do not retry in lock-step. A
    provider ``Retry-After`` hint raises the floor but never exceeds ``cap``.
    """
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    raw = min(cap, base * (2 ** (attempt - 1)))
    delay = raw * (0.5 + 0.5 * rng())
    if retry_after is not None and retry_after > 0:
        delay = max(delay, min(float(retry_after), cap))
    return min(cap, delay)


class CircuitBreaker:
    """Closed → open after ``failure_threshold`` failed calls; half-open probe after ``reset_timeout``."""

    CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"

    def __init__(self, *, failure_threshold: int = 3, reset_timeout: float = 300.0,
                 clock: Callable[[], float] = time.monotonic):
        if failure_threshold < 1 or reset_timeout <= 0:
            raise ValueError("failure_threshold must be >= 1 and reset_timeout > 0")
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self._clock = clock
        self.state = self.CLOSED
        self.failures = 0
        self._opened_at = 0.0
        self._probe_in_flight = False

    def allow(self) -> bool:
        if self.state == self.CLOSED:
            return True
        if self.state == self.OPEN:
            if self._clock() - self._opened_at < self.reset_timeout:
                return False
            self.state = self.HALF_OPEN
            self._probe_in_flight = False
        # HALF_OPEN: exactly one recovery probe at a time.
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def would_allow(self) -> bool:
        """Read-only: whether the next ``allow()`` would succeed. Health reporting must not consume a probe."""
        if self.state == self.CLOSED:
            return True
        if self.state == self.OPEN:
            return self._clock() - self._opened_at >= self.reset_timeout
        return not self._probe_in_flight

    def record_success(self) -> None:
        self.state = self.CLOSED
        self.failures = 0
        self._probe_in_flight = False

    def release_probe(self) -> None:
        """Give back a reserved half-open probe that was never sent (e.g. refused by budget)."""
        self._probe_in_flight = False

    def record_failure(self) -> None:
        self._probe_in_flight = False
        if self.state == self.HALF_OPEN:
            self._trip()
            return
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self._trip()

    def _trip(self) -> None:
        self.state = self.OPEN
        self._opened_at = self._clock()

    def snapshot(self) -> dict:
        return {"state": self.state, "failures": self.failures,
                "failure_threshold": self.failure_threshold, "reset_timeout_seconds": self.reset_timeout}


# --------------------------------------------------------------------------- #
# Budgets, cache, signatures
# --------------------------------------------------------------------------- #
class RunBudget:
    """Per-run call budget. A cost cap fails closed when a provider's cost is unknown."""

    def __init__(self, *, max_calls: Mapping[str, int] | None = None, max_cost_usd: float | None = None,
                 default_max_calls: int | None = None):
        self._max_calls = dict(max_calls or {})
        self._default = default_max_calls
        self.max_cost_usd = max_cost_usd
        self.calls: dict[str, int] = {}
        self._lock = threading.Lock()
        self._reserved = Decimal(0)
        self.cost_usd = 0.0

    def charge(self, spec: ProviderSpec) -> None:
        with self._lock:
            self._reserve(spec)

    def _reserve(self, spec: ProviderSpec) -> None:
        paid = spec.cost_class in PAID_COST_CLASSES
        if paid and (self.max_cost_usd is None or self.max_cost_usd <= 0):
            raise BudgetExceeded(spec.provider_id, "paid requests need a positive USD cap")
        if self.max_cost_usd is not None and not math.isfinite(self.max_cost_usd):
            raise BudgetExceeded(spec.provider_id, "invalid USD cap")
        cost = spec.estimated_cost_usd
        if cost is not None and (not math.isfinite(cost) or (paid and cost <= 0)):
            raise BudgetExceeded(spec.provider_id, "invalid provider cost")
        total = self._reserved + Decimal(str(cost or 0))
        limit = self._max_calls.get(spec.provider_id, self._default)
        used = self.calls.get(spec.provider_id, 0)
        if limit is not None and used >= limit:
            raise BudgetExceeded(spec.provider_id, f"call limit {limit} reached")
        if self.max_cost_usd is not None:
            if spec.estimated_cost_usd is None:
                raise BudgetExceeded(spec.provider_id, "unknown per-request cost under a cost cap")
            if total > Decimal(str(self.max_cost_usd)):
                raise BudgetExceeded(spec.provider_id, f"cost cap {self.max_cost_usd:.4f} USD would be exceeded")
        self.calls[spec.provider_id] = used + 1
        self._reserved = total
        self.cost_usd = float(total)

    def snapshot(self) -> dict:
        return {"calls": dict(self.calls), "estimated_cost_usd": round(self.cost_usd, 6),
                "max_cost_usd": self.max_cost_usd}


def request_signature(provider_id: str, version: str, request: Mapping[str, Any]) -> str:
    """Deterministic SHA-256 over the provider identity, version and canonical request."""
    try:
        canonical = json.dumps({"provider": provider_id, "version": version, "request": request},
                               sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("provider request must be JSON-serialisable for signing") from exc
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ArtifactCache:
    """Content-addressed cache of file artifacts. Corrupt entries are evicted, never served.

    The original file suffix is kept, so a cached video is still a ``.mp4`` for downstream tools.
    """

    _SUFFIX = re.compile(r"^\.[a-z0-9]{1,8}$")

    def __init__(self, root: Path | str):
        self.root = Path(root)

    def _meta(self, signature: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", signature):
            raise ValueError("cache key must be a SHA-256 hex digest")
        return self.root / f"{signature}.json"

    def lookup(self, signature: str) -> Path | None:
        meta = self._meta(signature)
        try:
            recorded = json.loads(meta.read_text(encoding="utf-8"))
            data = self.root / f"{signature}{recorded['suffix']}"
            valid = (data.is_file() and data.stat().st_size > 0
                     and recorded.get("sha256") == _sha256_file(data)
                     and recorded.get("bytes") == data.stat().st_size)
        except (OSError, ValueError, KeyError, TypeError):
            if not meta.exists():
                return None
            valid = False
            data = None
        if not valid:
            for stale in [meta, *(self.root.glob(f"{signature}.*") if signature else [])]:
                Path(stale).unlink(missing_ok=True)
            return None
        return data

    def store(self, signature: str, source: Path | str, *, metadata: Mapping[str, Any] | None = None) -> Path:
        source = Path(source)
        if not source.is_file() or source.stat().st_size == 0:
            raise ValueError("only non-empty files can be cached")
        suffix = source.suffix.lower() or ".bin"
        if not self._SUFFIX.fullmatch(suffix):
            raise ValueError("unsupported artifact suffix")
        meta = self._meta(signature)
        self.root.mkdir(parents=True, exist_ok=True)
        data = self.root / f"{signature}{suffix}"
        with tempfile.NamedTemporaryFile(dir=self.root, prefix=".writing-", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            shutil.copyfile(source, temporary)
            os.replace(temporary, data)
        finally:
            temporary.unlink(missing_ok=True)
        record = {"suffix": suffix, "sha256": _sha256_file(data), "bytes": data.stat().st_size,
                  "metadata": redact_mapping(dict(metadata or {}))}
        _atomic_write_text(meta, json.dumps(record, indent=2, sort_keys=True))
        return data


# --------------------------------------------------------------------------- #
# Redaction and diagnostics
# --------------------------------------------------------------------------- #
_AUTH_HEADER = re.compile(r"(?i)\b(authorization)\s*[:=]\s*(?:(?:Key|Basic|Bearer)\s+)?\S+")
_KEY_VALUE_SECRET = re.compile(r"(?i)\b(api[_-]?key|token|secret|password|credential)(\s*[=:]\s*)[^\s,;&\"']+")
_TOKEN_FORMS = (
    re.compile(r"\bKey\s+[A-Za-z0-9_\-]{2,}:[A-Za-z0-9_\-]{4,}"),  # Higgsfield-style "Key id:secret"
    re.compile(r"\bBasic\s+[A-Za-z0-9+/=]{8,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"),
)


def secret_values_from_env(env: Mapping[str, str]) -> list[str]:
    """Values of credential-named variables; used to scrub exact occurrences from diagnostics."""
    return sorted({value.strip() for name, value in env.items()
                   if _SECRET_NAME.search(name) and len(value.strip()) >= 6}, key=len, reverse=True)


def redact(text: Any, secrets: Iterable[str] = ()) -> str:
    """Remove credential material from text. Best effort: known forms plus exact known values."""
    result = str(text if text is not None else "")
    for value in secrets:
        if value:
            result = result.replace(value, "[REDACTED]")
    result = _AUTH_HEADER.sub(r"\1=[REDACTED]", result)
    result = _KEY_VALUE_SECRET.sub(r"\1\2[REDACTED]", result)
    for pattern in _TOKEN_FORMS:
        result = pattern.sub("[REDACTED]", result)
    return result


def sanitize_url(url: str) -> str:
    """Keep scheme, host and path. Drop query strings, fragments and credentials, which are often signed."""
    parts = urlsplit(str(url))
    host = parts.hostname or ""
    netloc = host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def redact_mapping(value: Any, secrets: Iterable[str] = ()) -> Any:
    secrets = list(secrets)
    if isinstance(value, Mapping):
        out = {}
        for key, item in value.items():
            if _SECRET_NAME.search(str(key)):
                out[key] = "[REDACTED]"
            else:
                out[key] = redact_mapping(item, secrets)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_mapping(item, secrets) for item in value]
    if isinstance(value, str):
        return redact(value, secrets)
    return value


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".writing-",
                                     delete=False) as handle:
        handle.write(text + "\n")
        temporary = Path(handle.name)
    os.replace(temporary, path)


# --------------------------------------------------------------------------- #
# Registry and runtime
# --------------------------------------------------------------------------- #
class ProviderRegistry:
    def __init__(self, specs: Iterable[ProviderSpec] = ()):
        self._specs: dict[str, ProviderSpec] = {}
        for spec in specs:
            self.register(spec)

    def register(self, spec: ProviderSpec) -> None:
        if spec.provider_id in self._specs:
            raise ValueError(f"duplicate provider id {spec.provider_id!r}")
        self._specs[spec.provider_id] = spec

    def get(self, provider_id: str) -> ProviderSpec:
        try:
            return self._specs[provider_id]
        except KeyError as exc:
            raise KeyError(f"unknown provider {provider_id!r}") from exc

    def all(self) -> list[ProviderSpec]:
        return sorted(self._specs.values(), key=lambda s: (s.priority, s.provider_id))

    def route(self, kind: str, language: str | None = None) -> list[ProviderSpec]:
        """Candidates for a capability, best first. Availability is checked by the runtime."""
        if kind not in KINDS:
            raise ValueError(f"unknown capability kind {kind!r}")
        return [s for s in self.all() if s.kind == kind and s.supports_language(language)]


@dataclass
class CallResult:
    provider_id: str
    version: str
    signature: str
    value: Any
    attempts: int
    elapsed_seconds: float
    from_cache: bool = False
    provenance: dict = field(default_factory=dict)


class _Flight:
    """One in-flight provider call that concurrent identical requests can join."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: CallResult | None = None
        self.error: BaseException | None = None


class ProviderRuntime:
    def __init__(self, registry: ProviderRegistry, *, env: Mapping[str, str] | None = None,
                 cache: ArtifactCache | None = None, budget: RunBudget | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 rng: Callable[[], float] = random.random, breaker_factory: Callable[[], CircuitBreaker] | None = None):
        self.registry = registry
        self.env = dict(os.environ if env is None else env)
        self.cache = cache
        self.budget = budget or RunBudget()
        self._clock = clock
        self._sleep = sleep
        self._rng = rng
        self._breaker_factory = breaker_factory or (lambda: CircuitBreaker(clock=clock))
        self._breakers: dict[str, CircuitBreaker] = {}
        self.diagnostics: list[dict] = []
        self._secrets = secret_values_from_env(self.env)
        self._flight_lock = threading.Lock()
        self._flights: dict[str, _Flight] = {}

    # -- helpers ---------------------------------------------------------- #
    def breaker(self, provider_id: str) -> CircuitBreaker:
        if provider_id not in self._breakers:
            self._breakers[provider_id] = self._breaker_factory()
        return self._breakers[provider_id]

    def availability(self, spec: ProviderSpec) -> dict:
        gaps = authorization_gaps(spec, self.env)
        if any(gap.startswith("STUDIO_AUTHORIZE_") for gap in gaps):
            status = "not_authorized"
        elif gaps:
            status = "missing_configuration"
        elif not self.breaker(spec.provider_id).would_allow():
            status = "circuit_open"
        else:
            status = "ready"
        return {"provider_id": spec.provider_id, "status": status, "missing": gaps,
                "breaker": self.breaker(spec.provider_id).snapshot()}

    def _record(self, **event: Any) -> None:
        entry = {"at": round(time.time(), 3), **event}
        self.diagnostics.append(redact_mapping(entry, self._secrets))

    # -- invocation ------------------------------------------------------- #
    def call(self, provider_id: str, request: Mapping[str, Any],
             operation: Callable[..., Any], *, validate: Callable[[Any], None] | None = None,
             cacheable: bool | None = None) -> CallResult:
        """Single-flight wrapper: a concurrent identical request joins the call already in progress.

        The signature includes the provider id and version, and both callers share this runtime's
        gates, so a joining caller receives only what it could have obtained itself. A joined call
        charges no budget and sends no request. Failures are shared with every joiner.
        """
        spec = self.registry.get(provider_id)
        signature = request_signature(spec.provider_id, spec.version, request)
        with self._flight_lock:
            flight = self._flights.get(signature)
            leader = flight is None
            if leader:
                flight = _Flight()
                self._flights[signature] = flight
        if not leader:
            bound = spec.max_total_seconds + 5.0
            if not flight.done.wait(timeout=bound):
                raise ProviderUnavailable(spec.provider_id, "timeout", "joined in-flight call did not finish")
            self._record(event="provider_call", provider_id=spec.provider_id, outcome="deduplicated",
                         signature=signature[:16])
            if flight.error is not None:
                raise flight.error
            return replace(flight.result, from_cache=False, attempts=0, elapsed_seconds=0.0,
                           provenance={**flight.result.provenance, "deduplicated": True})
        try:
            result = self._execute(spec, signature, request, operation, validate=validate, cacheable=cacheable)
            flight.result = result
            return result
        except BaseException as exc:
            flight.error = exc
            raise
        finally:
            with self._flight_lock:
                self._flights.pop(signature, None)
            flight.done.set()

    def _execute(self, spec: ProviderSpec, signature: str, request: Mapping[str, Any],
                 operation: Callable[..., Any], *, validate: Callable[[Any], None] | None,
                 cacheable: bool | None) -> CallResult:
        use_cache = (spec.cacheable if cacheable is None else cacheable) and self.cache is not None
        started = self._clock()

        gaps = authorization_gaps(spec, self.env)
        if gaps:
            reason = "not_authorized" if any(g.startswith("STUDIO_AUTHORIZE_") for g in gaps) else "missing_configuration"
            self._record(event="provider_call", provider_id=spec.provider_id, outcome=reason, missing=gaps)
            raise ProviderUnavailable(spec.provider_id, reason, ", ".join(gaps))

        # Authorization is checked before the cache: a cached artifact must not bypass a gate.
        if use_cache:
            cached = self.cache.lookup(signature)
            if cached is not None:
                self._record(event="provider_call", provider_id=spec.provider_id, outcome="from_cache",
                             signature=signature[:16])
                return CallResult(spec.provider_id, spec.version, signature, cached, 0, 0.0, from_cache=True,
                                  provenance={"cache": "hit", "signature": signature})

        breaker = self.breaker(spec.provider_id)
        if not breaker.allow():
            self._record(event="provider_call", provider_id=spec.provider_id, outcome="circuit_open",
                         breaker=breaker.snapshot())
            raise ProviderUnavailable(spec.provider_id, "circuit_open", "recovery probe not due")

        last_class, last_message = "unknown", ""
        attempt = 0
        for attempt in range(1, spec.max_attempts + 1):
            try:
                self.budget.charge(spec)
            except BudgetExceeded as exc:
                # A budget refusal is not a provider failure: free any half-open probe we reserved.
                breaker.release_probe()
                self._record(event="provider_call", provider_id=spec.provider_id, outcome="budget_exhausted",
                             detail=exc.detail)
                raise

            attempt_started = self._clock()
            try:
                value = operation(dict(request), timeout=spec.timeout_seconds)
                if validate is not None:
                    try:
                        validate(value)
                    except ProviderError:
                        raise
                    except Exception as exc:
                        raise InvalidOutput(f"output validation failed: {type(exc).__name__}: {exc}") from exc
            except ProviderError as exc:
                last_class, last_message = exc.error_class, str(exc)
                retryable = bool(exc.retryable)
                self._record(event="provider_attempt", provider_id=spec.provider_id, attempt=attempt,
                             outcome="retry" if retryable and attempt < spec.max_attempts else "failed",
                             error_class=last_class, message=last_message[:500], status=exc.status,
                             elapsed_seconds=round(self._clock() - attempt_started, 3))
                elapsed = self._clock() - started
                if not retryable or attempt >= spec.max_attempts or elapsed >= spec.max_total_seconds:
                    break
                delay = backoff_delay(attempt, retry_after=exc.retry_after, rng=self._rng)
                if elapsed + delay >= spec.max_total_seconds:
                    break
                self._sleep(delay)
                continue
            except Exception as exc:  # unknown failures are terminal: never guess they are transient
                last_class, last_message = "unexpected_error", f"{type(exc).__name__}: {exc}"
                self._record(event="provider_attempt", provider_id=spec.provider_id, attempt=attempt,
                             outcome="failed", error_class=last_class, message=last_message[:500])
                break

            elapsed = self._clock() - started
            self._record(event="provider_attempt", provider_id=spec.provider_id, attempt=attempt,
                         outcome="ok", elapsed_seconds=round(elapsed, 3))
            breaker.record_success()
            if use_cache and isinstance(value, (str, Path)) and Path(value).is_file():
                value = self.cache.store(signature, value, metadata={"provider": spec.provider_id,
                                                                     "version": spec.version})
            return CallResult(spec.provider_id, spec.version, signature, value, attempt,
                              round(elapsed, 3), provenance={"cache": "miss" if use_cache else "disabled",
                                                             "signature": signature})

        breaker.record_failure()
        self._record(event="provider_call", provider_id=spec.provider_id, outcome="failed",
                     error_class=last_class, attempts=attempt, breaker=breaker.snapshot())
        raise ProviderFailed(spec.provider_id, last_class, attempt, redact(last_message, self._secrets))

    def call_first(self, kind: str, language: str | None, request: Mapping[str, Any],
                   operations: Mapping[str, Callable[..., Any]], *,
                   validate: Callable[[Any], None] | None = None) -> CallResult:
        """Try capable providers in priority order; raise only when every candidate is unavailable."""
        reasons: list[dict] = []
        for spec in self.registry.route(kind, language):
            operation = operations.get(spec.provider_id)
            if operation is None:
                reasons.append({"provider_id": spec.provider_id, "reason": "no_operation_bound"})
                continue
            try:
                return self.call(spec.provider_id, request, operation, validate=validate)
            except ProviderUnavailable as exc:
                reasons.append({"provider_id": spec.provider_id, "reason": exc.reason, "detail": exc.detail})
            except ProviderFailed as exc:
                reasons.append({"provider_id": spec.provider_id, "reason": "failed",
                                "error_class": exc.error_class, "attempts": exc.attempts})
        raise AllProvidersUnavailable(kind, language, reasons)

    def call_optional(self, provider_id: str, request: Mapping[str, Any],
                      operation: Callable[..., Any], *, validate: Callable[[Any], None] | None = None
                      ) -> CallResult | None:
        """Return the result, or ``None`` with a diagnostic when the optional provider is unusable."""
        try:
            return self.call(provider_id, request, operation, validate=validate)
        except (ProviderUnavailable, ProviderFailed) as exc:
            self._record(event="optional_provider_skipped", provider_id=provider_id,
                         reason=getattr(exc, "reason", getattr(exc, "error_class", "failed")))
            return None

    def write_diagnostics(self, path: Path | str) -> Path:
        payload = {"schema_version": 1, "availability": [self.availability(s) for s in self.registry.all()],
                   "budget": self.budget.snapshot(), "events": self.diagnostics}
        target = Path(path)
        _atomic_write_text(target, json.dumps(redact_mapping(payload, self._secrets), indent=2, sort_keys=True))
        return target
