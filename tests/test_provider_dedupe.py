"""Single-flight request deduplication in the provider runtime (Phase 1 requirement)."""
import threading
import time
import unittest

from core import provider_runtime as pr


def _spec(pid="speech-local", cost="local", hardware="cpu", auth=False):
    return pr.ProviderSpec(provider_id=pid, kind="speech", version="1", license="MIT",
                           commercial_use=True, cost_class=cost, hardware=hardware,
                           requires_authorization=auth)


class DeduplicationTests(unittest.TestCase):
    def test_concurrent_identical_requests_run_the_operation_once(self):
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([_spec()]), env={})
        started, release = threading.Event(), threading.Event()
        calls = []

        def operation(request, timeout):
            calls.append(request)
            started.set()
            release.wait(timeout=5)
            return "audio-ref"

        results = {}
        leader = threading.Thread(target=lambda: results.setdefault("a", runtime.call(
            "speech-local", {"text": "hello"}, operation)))
        leader.start()
        self.assertTrue(started.wait(timeout=5))
        joiner = threading.Thread(target=lambda: results.setdefault("b", runtime.call(
            "speech-local", {"text": "hello"}, operation)))
        joiner.start()
        time.sleep(0.3)  # let the joiner reach the in-flight wait before the leader finishes
        release.set()
        leader.join(5)
        joiner.join(5)

        self.assertEqual(len(calls), 1)
        self.assertEqual(results["a"].value, "audio-ref")
        self.assertEqual(results["b"].value, "audio-ref")
        self.assertTrue(results["b"].provenance.get("deduplicated"))
        self.assertFalse(results["a"].provenance.get("deduplicated", False))
        self.assertEqual(results["b"].attempts, 0)

    def test_failure_is_shared_with_joiners(self):
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([_spec()]), env={})
        started, release = threading.Event(), threading.Event()
        calls = []

        def operation(request, timeout):
            calls.append(1)
            started.set()
            release.wait(timeout=5)
            raise pr.InvalidRequest("bad input")

        errors = []

        def run():
            try:
                runtime.call("speech-local", {"text": "x"}, operation)
            except pr.ProviderFailed as exc:
                errors.append(exc.error_class)

        threads = [threading.Thread(target=run) for _ in range(2)]
        threads[0].start()
        self.assertTrue(started.wait(timeout=5))
        threads[1].start()
        time.sleep(0.3)
        release.set()
        for t in threads:
            t.join(5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(errors, ["invalid_request", "invalid_request"])

    def test_different_requests_are_not_joined(self):
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([_spec()]), env={})
        calls = []

        def operation(request, timeout):
            calls.append(request["text"])
            return request["text"]

        runtime.call("speech-local", {"text": "one"}, operation)
        runtime.call("speech-local", {"text": "two"}, operation)
        self.assertEqual(calls, ["one", "two"])

    def test_sequential_identical_requests_are_not_coalesced(self):
        """Deduplication is for concurrent calls only. Reuse across time is the artifact cache's job."""
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([_spec()]), env={})
        calls = []

        def operation(request, timeout):
            calls.append(1)
            return "ok"

        runtime.call("speech-local", {"text": "same"}, operation)
        second = runtime.call("speech-local", {"text": "same"}, operation)
        self.assertEqual(len(calls), 2)
        self.assertFalse(second.provenance.get("deduplicated", False))

    def test_joined_call_charges_no_budget(self):
        budget = pr.RunBudget(max_calls={"speech-local": 1})
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([_spec()]), env={}, budget=budget)
        started, release = threading.Event(), threading.Event()

        def operation(request, timeout):
            started.set()
            release.wait(timeout=5)
            return "ok"

        results = []
        leader = threading.Thread(target=lambda: results.append(runtime.call("speech-local", {"t": 1}, operation)))
        leader.start()
        self.assertTrue(started.wait(timeout=5))
        joiner = threading.Thread(target=lambda: results.append(runtime.call("speech-local", {"t": 1}, operation)))
        joiner.start()
        time.sleep(0.3)
        release.set()
        leader.join(5)
        joiner.join(5)
        self.assertEqual(len(results), 2)  # the one-call budget was not exceeded by the joiner

    def test_joiner_cannot_bypass_authorization_gate(self):
        spec = _spec(pid="paid-video", cost="paid_metered", auth=True)
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([spec]), env={})
        calls = []

        def operation(request, timeout):
            calls.append(1)
            return "should-not-run"

        for _ in range(2):
            with self.assertRaises(pr.ProviderUnavailable):
                runtime.call("paid-video", {"prompt": "x"}, operation)
        self.assertEqual(calls, [])

    def test_flight_is_cleared_after_failure_so_retries_can_proceed(self):
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([_spec()]), env={})
        attempts = []

        def flaky(request, timeout):
            attempts.append(1)
            if len(attempts) == 1:
                raise pr.InvalidRequest("first fails")
            return "recovered"

        with self.assertRaises(pr.ProviderFailed):
            runtime.call("speech-local", {"t": "r"}, flaky)
        self.assertEqual(runtime.call("speech-local", {"t": "r"}, flaky).value, "recovered")
        self.assertEqual(runtime._flights, {})


if __name__ == "__main__":
    unittest.main()
