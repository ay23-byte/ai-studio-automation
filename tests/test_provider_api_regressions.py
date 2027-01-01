"""End-to-end regressions for the Reverse API Engineer provider requirements (API-005 to API-009).

These drive ``ProviderRuntime.call`` with an injected clock and sleep, so they exercise the real
routing, retry, breaker and failover paths rather than the helpers alone.
"""
import unittest

from core import provider_runtime as pr


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _spec(pid, *, priority=100, max_attempts=3, cost="free", hardware="remote", auth=False):
    return pr.ProviderSpec(provider_id=pid, kind="research", version="1", license="MIT", commercial_use=True,
                           cost_class=cost, hardware=hardware, priority=priority, max_attempts=max_attempts,
                           requires_authorization=auth, max_total_seconds=600.0)


def _runtime(specs, clock, env=None, **kwargs):
    sleeps = []
    runtime = pr.ProviderRuntime(pr.ProviderRegistry(specs), env=env if env is not None else {},
                                 clock=clock, sleep=sleeps.append, rng=lambda: 0.5,
                                 breaker_factory=lambda: pr.CircuitBreaker(failure_threshold=2, reset_timeout=60,
                                                                           clock=clock),
                                 **kwargs)
    return runtime, sleeps


class HealthMonitoringTests(unittest.TestCase):  # API-005
    def test_each_health_state_is_reported(self):
        clock = FakeClock()
        specs = [_spec("ready-free"), _spec("needs-key", cost="free", auth=False)]
        paid = _spec("paid-one", cost="paid_metered", auth=True, hardware="remote")
        runtime, _ = _runtime(specs + [paid], clock, env={})
        states = {s.provider_id: runtime.availability(s)["status"] for s in specs + [paid]}
        self.assertEqual(states["ready-free"], "ready")
        self.assertEqual(states["paid-one"], "not_authorized")

    def test_open_circuit_is_reported_and_recovers_after_reset_timeout(self):
        clock = FakeClock()
        spec = _spec("flaky", max_attempts=1)
        runtime, _ = _runtime([spec], clock)

        def down(request, timeout):
            raise pr.TransientFailure("down")

        for _ in range(2):
            with self.assertRaises(pr.ProviderFailed):
                runtime.call("flaky", {"q": 1}, down)
        self.assertEqual(runtime.availability(spec)["status"], "circuit_open")
        clock.now += 61
        self.assertEqual(runtime.availability(spec)["status"], "ready")

    def test_health_reporting_never_consumes_the_recovery_probe(self):
        clock = FakeClock()
        spec = _spec("probe-safe", max_attempts=1)
        runtime, _ = _runtime([spec], clock)

        def down(request, timeout):
            raise pr.TransientFailure("down")

        for _ in range(2):
            with self.assertRaises(pr.ProviderFailed):
                runtime.call("probe-safe", {"q": 1}, down)
        clock.now += 61
        for _ in range(3):
            runtime.availability(spec)
        self.assertEqual(runtime.breaker("probe-safe").state, pr.CircuitBreaker.OPEN)
        self.assertEqual(runtime.call("probe-safe", {"q": 2}, lambda r, timeout: "back").value, "back")


class RateLimitTests(unittest.TestCase):  # API-007
    def test_retry_after_from_provider_is_honored_before_retrying(self):
        clock = FakeClock()
        runtime, sleeps = _runtime([_spec("limited", max_attempts=3)], clock)
        attempts = []

        def limited_then_ok(request, timeout):
            attempts.append(1)
            if len(attempts) == 1:
                raise pr.RateLimited("slow down", retry_after=12.0)
            return "ok"

        result = runtime.call("limited", {"q": 1}, limited_then_ok)
        self.assertEqual(result.value, "ok")
        self.assertEqual(len(attempts), 2)
        self.assertGreaterEqual(sleeps[0], 12.0)

    def test_rate_limit_retries_are_bounded(self):
        clock = FakeClock()
        runtime, sleeps = _runtime([_spec("limited", max_attempts=2)], clock)

        def always_limited(request, timeout):
            raise pr.RateLimited("slow down", retry_after=1.0)

        with self.assertRaises(pr.ProviderFailed) as ctx:
            runtime.call("limited", {"q": 1}, always_limited)
        self.assertEqual(ctx.exception.error_class, "rate_limited")
        self.assertEqual(ctx.exception.attempts, 2)
        self.assertEqual(len(sleeps), 1)


class FailoverTests(unittest.TestCase):  # API-006
    def test_open_primary_is_skipped_and_fallback_serves(self):
        clock = FakeClock()
        primary = _spec("primary", priority=10, max_attempts=1)
        backup = _spec("backup", priority=20)
        runtime, _ = _runtime([primary, backup], clock)

        def primary_down(request, timeout):
            raise pr.TransientFailure("down")

        for _ in range(2):
            with self.assertRaises(pr.ProviderFailed):
                runtime.call("primary", {"q": 1}, primary_down)

        result = runtime.call_first("research", None, {"q": 2},
                                    {"primary": primary_down, "backup": lambda r, timeout: "from-backup"})
        self.assertEqual(result.provider_id, "backup")
        self.assertEqual(result.value, "from-backup")

    def test_all_unavailable_reports_every_reason(self):
        clock = FakeClock()
        runtime, _ = _runtime([_spec("a-one", priority=1, max_attempts=1),
                               _spec("b-two", priority=2, cost="paid_metered", auth=True)], clock, env={})

        def a_down(request, timeout):
            raise pr.TransientFailure("down")

        with self.assertRaises(pr.AllProvidersUnavailable) as ctx:
            runtime.call_first("research", None, {"q": 1},
                               {"a-one": a_down, "b-two": lambda r, timeout: "must-not-run"})
        reasons = {row["provider_id"]: row["reason"] for row in ctx.exception.reasons}
        self.assertEqual(reasons, {"a-one": "failed", "b-two": "not_authorized"})


class BreakerRecoveryTests(unittest.TestCase):  # API-009
    def test_half_open_probe_success_closes_the_circuit(self):
        clock = FakeClock()
        spec = _spec("recover", max_attempts=1)
        runtime, _ = _runtime([spec], clock)
        mode = {"down": True}

        def op(request, timeout):
            if mode["down"]:
                raise pr.TransientFailure("down")
            return "back"

        for _ in range(2):
            with self.assertRaises(pr.ProviderFailed):
                runtime.call("recover", {"q": 1}, op)
        clock.now += 61
        mode["down"] = False
        self.assertEqual(runtime.call("recover", {"q": 2}, op).value, "back")
        self.assertEqual(runtime.breaker("recover").state, pr.CircuitBreaker.CLOSED)

    def test_failed_probe_reopens_the_circuit(self):
        clock = FakeClock()
        spec = _spec("stays-down", max_attempts=1)
        runtime, _ = _runtime([spec], clock)

        def op(request, timeout):
            raise pr.TransientFailure("down")

        for _ in range(2):
            with self.assertRaises(pr.ProviderFailed):
                runtime.call("stays-down", {"q": 1}, op)
        clock.now += 61
        with self.assertRaises(pr.ProviderFailed):
            runtime.call("stays-down", {"q": 2}, op)
        self.assertEqual(runtime.availability(spec)["status"], "circuit_open")


if __name__ == "__main__":
    unittest.main()
