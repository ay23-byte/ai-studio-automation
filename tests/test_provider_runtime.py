"""Unit tests for the shared provider contract and resilience runtime (no network, no real providers)."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from core import provider_runtime as pr


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def _spec(**overrides):
    values = dict(provider_id="test-speech", kind="speech", version="1.0", license="MIT",
                  commercial_use=True, cost_class="local", hardware="cpu", languages=frozenset({"english"}),
                  max_attempts=3, timeout_seconds=10, max_total_seconds=600, cacheable=False)
    values.update(overrides)
    return pr.ProviderSpec(**values)


class SpecContractTests(unittest.TestCase):
    def test_paid_provider_must_require_authorization(self):
        with self.assertRaisesRegex(ValueError, "must require explicit authorization"):
            _spec(provider_id="paid-thing", cost_class="paid_metered", requires_authorization=False)

    def test_rejects_unknown_kind_cost_class_and_bad_env_names(self):
        with self.assertRaises(ValueError):
            _spec(kind="telepathy")
        with self.assertRaises(ValueError):
            _spec(cost_class="cheap")
        with self.assertRaisesRegex(ValueError, "environment variable name"):
            _spec(required_env=("not a name",))

    def test_retry_bounds_and_timeouts_are_validated(self):
        with self.assertRaises(ValueError):
            _spec(max_attempts=0)
        with self.assertRaises(ValueError):
            _spec(max_attempts=9)
        with self.assertRaises(ValueError):
            _spec(timeout_seconds=50, max_total_seconds=10)

    def test_authorization_gaps_report_names_never_values(self):
        spec = _spec(provider_id="paid-thing", cost_class="paid_metered", requires_authorization=True,
                     required_env=("PAID_THING_KEY",))
        gaps = pr.authorization_gaps(spec, {"PAID_THING_KEY": "super-secret-value-123"})
        self.assertEqual(gaps, ["STUDIO_AUTHORIZE_PAID_THING"])
        self.assertNotIn("super-secret-value-123", json.dumps(gaps))
        self.assertEqual(pr.authorization_gaps(spec, {"STUDIO_AUTHORIZE_PAID_THING": "1",
                                                      "PAID_THING_KEY": "x" * 8}), [])
        # Only the literal value "1" authorizes; "true" does not.
        self.assertEqual(pr.authorization_gaps(spec, {"STUDIO_AUTHORIZE_PAID_THING": "true",
                                                      "PAID_THING_KEY": "x" * 8}),
                         ["STUDIO_AUTHORIZE_PAID_THING"])


class BackoffAndBreakerTests(unittest.TestCase):
    def test_backoff_is_exponential_jittered_and_capped(self):
        low = pr.backoff_delay(1, base=1.0, cap=30.0, rng=lambda: 0.0)
        high = pr.backoff_delay(1, base=1.0, cap=30.0, rng=lambda: 0.999)
        self.assertAlmostEqual(low, 0.5)
        self.assertLess(high, 1.0 + 1e-9)
        self.assertLessEqual(pr.backoff_delay(20, base=1.0, cap=30.0, rng=lambda: 0.999), 30.0)
        self.assertGreater(pr.backoff_delay(4, base=1.0, cap=30.0, rng=lambda: 0.999),
                           pr.backoff_delay(2, base=1.0, cap=30.0, rng=lambda: 0.999))

    def test_retry_after_raises_the_floor_but_never_beyond_cap(self):
        self.assertGreaterEqual(pr.backoff_delay(1, retry_after=12, rng=lambda: 0.0), 12)
        self.assertEqual(pr.backoff_delay(1, retry_after=10_000, cap=30, rng=lambda: 0.9), 30)

    def test_breaker_opens_then_allows_one_half_open_probe(self):
        clock = Clock()
        breaker = pr.CircuitBreaker(failure_threshold=2, reset_timeout=60, clock=clock)
        self.assertTrue(breaker.allow())
        breaker.record_failure()
        self.assertTrue(breaker.allow())
        breaker.record_failure()
        self.assertEqual(breaker.state, pr.CircuitBreaker.OPEN)
        self.assertFalse(breaker.allow())
        clock.advance(61)
        self.assertTrue(breaker.allow())             # the single recovery probe
        self.assertFalse(breaker.allow())            # no second probe while it is in flight
        breaker.record_success()
        self.assertEqual(breaker.state, pr.CircuitBreaker.CLOSED)
        self.assertTrue(breaker.allow())

    def test_failed_probe_reopens_and_released_probe_is_reusable(self):
        clock = Clock()
        breaker = pr.CircuitBreaker(failure_threshold=1, reset_timeout=10, clock=clock)
        breaker.record_failure()
        clock.advance(11)
        self.assertTrue(breaker.allow())
        breaker.record_failure()
        self.assertEqual(breaker.state, pr.CircuitBreaker.OPEN)
        clock.advance(11)
        self.assertTrue(breaker.allow())
        breaker.release_probe()                       # refused by budget, never sent
        self.assertTrue(breaker.allow())


class RuntimeCallTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sleeps: list[float] = []
        self.spec = _spec()
        self.registry = pr.ProviderRegistry([self.spec])

    def runtime(self, **kwargs):
        options = dict(env={}, clock=self.clock, sleep=self.sleeps.append, rng=lambda: 0.5)
        options.update(kwargs)
        return pr.ProviderRuntime(self.registry, **options)

    def test_success_returns_value_with_provenance_and_records_no_secrets(self):
        runtime = self.runtime()
        result = runtime.call("test-speech", {"text": "hello"}, lambda req, timeout: "ok")
        self.assertEqual(result.value, "ok")
        self.assertEqual(result.attempts, 1)
        self.assertEqual(len(result.signature), 64)
        self.assertTrue(any(e.get("outcome") == "ok" for e in runtime.diagnostics))

    def test_retryable_error_is_retried_with_backoff_then_succeeds(self):
        calls = []

        def flaky(request, timeout):
            calls.append(timeout)
            if len(calls) < 2:
                raise pr.TransientFailure("temporary")
            return "recovered"

        runtime = self.runtime()
        result = runtime.call("test-speech", {"text": "x"}, flaky)
        self.assertEqual(result.value, "recovered")
        self.assertEqual(result.attempts, 2)
        self.assertEqual(len(self.sleeps), 1)
        self.assertEqual(calls, [10, 10])  # per-attempt timeout is passed to the operation

    def test_non_retryable_error_is_not_retried(self):
        calls = []

        def rejected(request, timeout):
            calls.append(1)
            raise pr.InvalidRequest("bad input")

        with self.assertRaises(pr.ProviderFailed) as ctx:
            self.runtime().call("test-speech", {}, rejected)
        self.assertEqual(ctx.exception.error_class, "invalid_request")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.sleeps, [])

    def test_exhausted_retries_raise_and_count_one_breaker_failure(self):
        runtime = self.runtime()

        def down(request, timeout):
            raise pr.TransientFailure("down")

        with self.assertRaises(pr.ProviderFailed) as ctx:
            runtime.call("test-speech", {}, down)
        self.assertEqual(ctx.exception.attempts, 3)
        self.assertEqual(runtime.breaker("test-speech").failures, 1)
        self.assertEqual(len(self.sleeps), 2)

    def test_unknown_exception_is_terminal_never_guessed_transient(self):
        def broken(request, timeout):
            raise RuntimeError("boom")

        with self.assertRaises(pr.ProviderFailed) as ctx:
            self.runtime().call("test-speech", {}, broken)
        self.assertEqual(ctx.exception.error_class, "unexpected_error")
        self.assertEqual(ctx.exception.attempts, 1)

    def test_invalid_output_is_a_failure_never_a_success(self):
        def bad_output(request, timeout):
            return {"not": "what we expected"}

        def validate(value):
            if "text" not in value:
                raise ValueError("missing text")

        with self.assertRaises(pr.ProviderFailed) as ctx:
            self.runtime().call("test-speech", {}, bad_output, validate=validate)
        self.assertEqual(ctx.exception.error_class, "invalid_output")

    def test_max_total_seconds_stops_retries(self):
        spec = _spec(provider_id="slow-speech", max_total_seconds=20, timeout_seconds=10, max_attempts=5)
        registry = pr.ProviderRegistry([spec])
        clock = Clock()
        sleeps = []

        def slow_failure(request, timeout):
            clock.advance(15)
            raise pr.TransientFailure("slow")

        runtime = pr.ProviderRuntime(registry, env={}, clock=clock, sleep=lambda s: (sleeps.append(s), clock.advance(s)),
                                     rng=lambda: 0.0)
        with self.assertRaises(pr.ProviderFailed) as ctx:
            runtime.call("slow-speech", {}, slow_failure)
        self.assertLess(ctx.exception.attempts, 5)

    def test_unauthorized_paid_provider_never_calls_operation(self):
        paid = _spec(provider_id="paid-speech", cost_class="paid_metered", requires_authorization=True,
                     required_env=("PAID_KEY",))
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([paid]), env={"PAID_KEY": "k" * 12})
        calls = []
        with self.assertRaises(pr.ProviderUnavailable) as ctx:
            runtime.call("paid-speech", {}, lambda r, timeout: calls.append(1))
        self.assertEqual(ctx.exception.reason, "not_authorized")
        self.assertEqual(calls, [])

    def test_missing_configuration_is_reported_by_name(self):
        paid = _spec(provider_id="paid-speech", cost_class="paid_metered", requires_authorization=True,
                     required_env=("PAID_KEY",))
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([paid]),
                                     env={"STUDIO_AUTHORIZE_PAID_SPEECH": "1"})
        with self.assertRaises(pr.ProviderUnavailable) as ctx:
            runtime.call("paid-speech", {}, lambda r, timeout: "x")
        self.assertEqual(ctx.exception.reason, "missing_configuration")
        self.assertIn("PAID_KEY", ctx.exception.detail)

    def test_open_circuit_skips_the_provider(self):
        runtime = self.runtime(breaker_factory=lambda: pr.CircuitBreaker(failure_threshold=1, reset_timeout=60,
                                                                         clock=self.clock))

        def down(request, timeout):
            raise pr.InvalidRequest("nope")

        with self.assertRaises(pr.ProviderFailed):
            runtime.call("test-speech", {"a": 1}, down)
        calls = []
        with self.assertRaises(pr.ProviderUnavailable) as ctx:
            runtime.call("test-speech", {"a": 2}, lambda r, timeout: calls.append(1))
        self.assertEqual(ctx.exception.reason, "circuit_open")
        self.assertEqual(calls, [])

    def test_call_budget_is_enforced_before_the_call(self):
        runtime = self.runtime(budget=pr.RunBudget(max_calls={"test-speech": 1}))
        runtime.call("test-speech", {"a": 1}, lambda r, timeout: "one")
        calls = []
        with self.assertRaises(pr.BudgetExceeded):
            runtime.call("test-speech", {"a": 2}, lambda r, timeout: calls.append(1))
        self.assertEqual(calls, [])

    def test_cost_cap_fails_closed_for_unknown_cost(self):
        paid = _spec(provider_id="metered", cost_class="paid_metered", requires_authorization=True,
                     required_env=(), estimated_cost_usd=None)
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([paid]), env={"STUDIO_AUTHORIZE_METERED": "1"},
                                     budget=pr.RunBudget(max_cost_usd=5.0))
        with self.assertRaisesRegex(pr.BudgetExceeded, "unknown per-request cost"):
            runtime.call("metered", {}, lambda r, timeout: "x")

    def test_cost_cap_accumulates_known_costs(self):
        paid = _spec(provider_id="metered", cost_class="paid_metered", requires_authorization=True,
                     required_env=(), estimated_cost_usd=0.4)
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([paid]), env={"STUDIO_AUTHORIZE_METERED": "1"},
                                     budget=pr.RunBudget(max_cost_usd=1.0))
        runtime.call("metered", {"n": 1}, lambda r, timeout: "a")
        runtime.call("metered", {"n": 2}, lambda r, timeout: "b")
        with self.assertRaises(pr.BudgetExceeded):
            runtime.call("metered", {"n": 3}, lambda r, timeout: "c")

    def test_fallback_uses_next_capable_provider_and_reports_all_when_none(self):
        primary = _spec(provider_id="alpha-speech", priority=1)
        secondary = _spec(provider_id="beta-speech", priority=2)
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([primary, secondary]), env={}, sleep=lambda s: None)

        def down(request, timeout):
            raise pr.InvalidRequest("primary broken")

        result = runtime.call_first("speech", "english", {"t": 1}, {
            "alpha-speech": down, "beta-speech": lambda r, timeout: "from beta"})
        self.assertEqual(result.provider_id, "beta-speech")
        with self.assertRaises(pr.AllProvidersUnavailable) as ctx:
            runtime.call_first("speech", "english", {"t": 2}, {"alpha-speech": down})
        reasons = {item["provider_id"]: item["reason"] for item in ctx.exception.reasons}
        self.assertEqual(reasons["alpha-speech"], "failed")
        self.assertEqual(reasons["beta-speech"], "no_operation_bound")

    def test_optional_provider_failure_returns_none_with_diagnostic(self):
        optional = _spec(provider_id="optional-seo", kind="seo", priority=9)
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([optional]), env={})

        def down(request, timeout):
            raise pr.InvalidRequest("nope")

        self.assertIsNone(runtime.call_optional("optional-seo", {}, down))
        self.assertTrue(any(e["event"] == "optional_provider_skipped" for e in runtime.diagnostics))

    def test_language_routing_filters_candidates(self):
        english = _spec(provider_id="en-only", languages=frozenset({"english"}))
        anything = _spec(provider_id="any-lang", languages=frozenset({pr.ANY_LANGUAGE}), priority=500)
        registry = pr.ProviderRegistry([english, anything])
        self.assertEqual([s.provider_id for s in registry.route("speech", "hindi")], ["any-lang"])
        self.assertEqual([s.provider_id for s in registry.route("speech", "english")], ["en-only", "any-lang"])
        with self.assertRaises(ValueError):
            registry.route("unknown-kind")

    def test_duplicate_provider_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            pr.ProviderRegistry([_spec(), _spec()])


class SignatureRedactionCacheTests(unittest.TestCase):
    def test_signature_is_deterministic_and_version_sensitive(self):
        a = pr.request_signature("p", "1", {"x": 1, "y": [2]})
        self.assertEqual(a, pr.request_signature("p", "1", {"y": [2], "x": 1}))
        self.assertNotEqual(a, pr.request_signature("p", "2", {"x": 1, "y": [2]}))
        with self.assertRaises(ValueError):
            pr.request_signature("p", "1", {"bad": object()})

    def test_redaction_removes_credential_forms_and_known_values(self):
        text = ("Authorization: Key abc123:SECRETVALUE99 token=tok_abcdef123 "
                "Basic dXNlcjpwYXNzd29yZA== Bearer eyJhbGciOiJIUzI1NiJ9 sk-abcdefghijklmnop "
                "password: hunter2hunter2 known-secret-value")
        cleaned = pr.redact(text, secrets=["known-secret-value"])
        for leaked in ("SECRETVALUE99", "tok_abcdef123", "dXNlcjpwYXNzd29yZA", "eyJhbGciOiJIUzI1NiJ9",
                       "sk-abcdefghijklmnop", "hunter2hunter2", "known-secret-value"):
            self.assertNotIn(leaked, cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_secret_values_come_from_credential_named_variables_only(self):
        values = pr.secret_values_from_env({"HIGGSFIELD_API_KEY": "id:secretsecret", "HF_API_BASE_URL": "https://x.test",
                                            "PLAIN": "not-a-secret-name"})
        self.assertEqual(values, ["id:secretsecret"])

    def test_sanitize_url_drops_query_and_credentials(self):
        self.assertEqual(pr.sanitize_url("https://user:pw@cdn.example.test/a/b.mp4?sig=SECRET&exp=1"),
                         "https://cdn.example.test/a/b.mp4")

    def test_diagnostics_are_redacted_before_writing(self):
        spec = _spec(provider_id="leaky", required_env=())
        env = {"LEAKY_API_KEY": "leaky-secret-value-42"}
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([spec]), env=env, sleep=lambda s: None)

        def leaks(request, timeout):
            raise pr.InvalidRequest("server echoed leaky-secret-value-42 back")

        with self.assertRaises(pr.ProviderFailed):
            runtime.call("leaky", {}, leaks)
        tmp = Path(tempfile.mkdtemp())
        try:
            path = runtime.write_diagnostics(tmp / "diag.json")
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("leaky-secret-value-42", text)
            self.assertIn("[REDACTED]", text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cache_hits_skip_the_operation_and_corrupt_entries_are_evicted(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            spec = _spec(provider_id="cached", cacheable=True)
            cache = pr.ArtifactCache(tmp / "cache")
            cache.root.mkdir(parents=True)
            runtime = pr.ProviderRuntime(pr.ProviderRegistry([spec]), env={}, cache=cache)
            source = tmp / "out.bin"
            source.write_bytes(b"A" * 2048)
            calls = []

            def produce(request, timeout):
                calls.append(1)
                return source

            first = runtime.call("cached", {"q": 1}, produce)
            self.assertFalse(first.from_cache)
            second = runtime.call("cached", {"q": 1}, produce)
            self.assertTrue(second.from_cache)
            self.assertEqual(len(calls), 1)
            # Corrupt the cached bytes: the entry must be refused and removed, not served.
            first.value.write_bytes(b"B" * 2048)
            self.assertIsNone(cache.lookup(first.signature))
            self.assertFalse(first.value.exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cache_refuses_empty_or_bad_keys(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            cache = pr.ArtifactCache(tmp)
            empty = tmp / "empty.bin"
            empty.write_bytes(b"")
            with self.assertRaises(ValueError):
                cache.store("a" * 64, empty)
            with self.assertRaises(ValueError):
                cache.lookup("../../etc/passwd")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_authorization_is_checked_before_the_cache(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            paid = _spec(provider_id="gated", cost_class="paid_metered", requires_authorization=True,
                         required_env=(), cacheable=True)
            cache = pr.ArtifactCache(tmp / "cache")
            cache.root.mkdir(parents=True)
            source = tmp / "x.bin"
            source.write_bytes(b"Z" * 2048)
            signature = pr.request_signature("gated", paid.version, {"q": 1})
            cache.store(signature, source)
            runtime = pr.ProviderRuntime(pr.ProviderRegistry([paid]), env={}, cache=cache)
            with self.assertRaises(pr.ProviderUnavailable):
                runtime.call("gated", {"q": 1}, lambda r, timeout: "should not run")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ProviderRegistrationTests(unittest.TestCase):
    def test_protected_and_legacy_modules_are_not_altered_by_registration(self):
        # Registering provider specs must not change any existing module-level behaviour.
        from core import higgsfield_client, seo_signals

        for spec in (higgsfield_client.HIGGSFIELD_IMAGE, higgsfield_client.HIGGSFIELD_VIDEO,
                     seo_signals.dataforseo_spec(), seo_signals.free_editorial_spec()):
            self.assertEqual(spec.validate(), [], spec.provider_id)
        self.assertTrue(higgsfield_client.HIGGSFIELD_VIDEO.requires_authorization)
        self.assertTrue(seo_signals.dataforseo_spec().requires_authorization)
        self.assertIsNone(seo_signals.dataforseo_spec().commercial_use)


if __name__ == "__main__":
    unittest.main()
