"""Execution profiles: default-safe selection, and paid providers only when explicitly requested."""
import unittest

from core import execution_profiles as ep
from core import provider_runtime as pr


def _spec(pid, kind, cost, hardware, priority=100, languages=None):
    paid = cost in pr.PAID_COST_CLASSES
    kwargs = dict(provider_id=pid, kind=kind, version="1", license="MIT", commercial_use=True,
                  cost_class=cost, hardware=hardware, priority=priority,
                  requires_authorization=paid)
    if languages is not None:
        kwargs["languages"] = frozenset(languages)
    return pr.ProviderSpec(**kwargs)


class ProfileOfTests(unittest.TestCase):
    def test_classification(self):
        self.assertEqual(ep.profile_of(_spec("cls-local-cpu", "speech", "local", "cpu")), ep.LOCAL_CPU)
        self.assertEqual(ep.profile_of(_spec("cls-local-gpu", "image", "local", "gpu")), ep.LOCAL_GPU)
        self.assertEqual(ep.profile_of(_spec("cls-free-cloud", "seo", "free_quota", "remote")), ep.FREE_CLOUD)
        self.assertEqual(ep.profile_of(_spec("cls-paid-metered", "video", "paid_metered", "remote")), ep.AUTHORIZED_PAID)
        self.assertEqual(ep.profile_of(_spec("cls-paid-sub", "video", "paid_subscription", "cpu")), ep.AUTHORIZED_PAID)

    def test_free_text_hardware_fits_no_profile(self):
        self.assertIsNone(ep.profile_of(_spec("cls-free-text", "speech", "local", "A100 with 40GB")))


class ParseTests(unittest.TestCase):
    def test_missing_or_blank_is_the_safe_default(self):
        self.assertEqual(ep.parse_profiles(None), ep.DEFAULT_PROFILES)
        self.assertEqual(ep.parse_profiles(""), ep.DEFAULT_PROFILES)
        self.assertEqual(ep.parse_profiles(" , "), ep.DEFAULT_PROFILES)
        self.assertEqual(ep.DEFAULT_PROFILES, (ep.LOCAL_CPU,))

    def test_paid_is_not_a_default(self):
        self.assertNotIn(ep.AUTHORIZED_PAID, ep.DEFAULT_PROFILES)

    def test_names_are_case_insensitive_and_ordered(self):
        self.assertEqual(ep.parse_profiles("free_cloud, local_cpu"), (ep.FREE_CLOUD, ep.LOCAL_CPU))

    def test_unknown_and_repeated_names_are_rejected(self):
        with self.assertRaises(ValueError):
            ep.parse_profiles("LOCAL_CPU,CLOUD_MAGIC")
        with self.assertRaises(ValueError):
            ep.parse_profiles("LOCAL_CPU,LOCAL_CPU")

    def test_requested_profiles_reads_environment(self):
        self.assertEqual(ep.requested_profiles({}), ep.DEFAULT_PROFILES)
        self.assertEqual(ep.requested_profiles({ep.ENV_VAR: "AUTHORIZED_PAID"}), (ep.AUTHORIZED_PAID,))


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.registry = pr.ProviderRegistry([
            _spec("local-speech", "speech", "local", "cpu", priority=50),
            _spec("gpu-speech", "speech", "local", "gpu", priority=10),
            _spec("free-speech", "speech", "free", "remote", priority=20),
            _spec("paid-speech", "speech", "paid_metered", "remote", priority=1),
        ])

    def test_default_excludes_paid_and_gpu(self):
        ids = [s.provider_id for s in ep.chain("speech", ep.DEFAULT_PROFILES, self.registry)]
        self.assertEqual(ids, ["local-speech"])

    def test_paid_only_appears_when_authorized_profile_is_requested(self):
        ids = [s.provider_id for s in ep.chain("speech", (ep.LOCAL_CPU, ep.AUTHORIZED_PAID), self.registry)]
        self.assertIn("paid-speech", ids)
        self.assertFalse(ep.paid_providers_reachable(ep.DEFAULT_PROFILES))
        self.assertTrue(ep.paid_providers_reachable((ep.AUTHORIZED_PAID,)))

    def test_order_follows_profile_request_then_priority(self):
        ids = [s.provider_id for s in ep.chain("speech", (ep.FREE_CLOUD, ep.LOCAL_CPU, ep.LOCAL_GPU), self.registry)]
        self.assertEqual(ids, ["free-speech", "local-speech", "gpu-speech"])

    def test_no_provider_appears_twice(self):
        ids = [s.provider_id for s in ep.chain("speech", ep.PROFILES, self.registry)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sorted(ids), sorted(s.provider_id for s in self.registry.all()))

    def test_repeated_profile_request_is_rejected(self):
        with self.assertRaises(ValueError):
            ep.chain("speech", (ep.LOCAL_CPU, ep.LOCAL_CPU), self.registry)

    def test_language_filter_still_applies(self):
        reg = pr.ProviderRegistry([_spec("en-only", "speech", "local", "cpu", languages={"en"})])
        self.assertEqual(ep.chain("speech", ep.DEFAULT_PROFILES, reg, language="hi"), [])
        self.assertEqual([s.provider_id for s in ep.chain("speech", ep.DEFAULT_PROFILES, reg, language="en")],
                         ["en-only"])


if __name__ == "__main__":
    unittest.main()
