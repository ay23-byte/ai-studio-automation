"""SEO signal and topic-ranking tests.

Evidence level: UNIT. The DataForSEO transport is a scripted fake. No paid request is made.
"""
from __future__ import annotations

import json
import unittest

from core import provider_runtime as pr
from core import seo_signals as seo


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeSession:
    def __init__(self, response=None):
        self.response = response
        self.calls = []

    def request(self, method, url, headers=None, json=None, timeout=None, stream=False):
        self.calls.append({"method": method, "url": url, "headers": dict(headers or {}), "json": json})
        return self.response


def _ok_payload(items, task_status=20000):
    return {"status_code": 20000, "status_message": "Ok.",
            "tasks": [{"status_code": task_status, "status_message": "Ok.", "result": items}]}


def _runtime(env=None):
    # Only the fake endpoint has a known price. Exercise the real budget on retries.
    from dataclasses import replace
    priced = replace(seo.dataforseo_spec(), estimated_cost_usd=0.25)
    return pr.ProviderRuntime(pr.ProviderRegistry([priced, seo.free_editorial_spec()]),
                              budget=pr.RunBudget(max_cost_usd=1.0), env=env or {}, sleep=lambda s: None)


class KeywordRulesTests(unittest.TestCase):
    def test_keyword_rules_mirror_upstream_batch_failures(self):
        self.assertIsNone(seo.keyword_problem("Japan economic miracle"))
        self.assertIn("80", seo.keyword_problem("x" * 81))
        self.assertIn("10 words", seo.keyword_problem(" ".join(["w"] * 11)))
        self.assertIn("rejects", seo.keyword_problem("chandrayaan; launch"))
        self.assertIn("empty", seo.keyword_problem("   "))

    def test_request_body_is_india_english_and_deduplicated(self):
        accepted, body, rejected = seo.search_volume_request(
            ["Chandrayaan 3", "chandrayaan 3", "bad; keyword", "Lucknow metro"])
        self.assertEqual(accepted, ["Chandrayaan 3", "Lucknow metro"])
        self.assertEqual(body, [{"keywords": ["Chandrayaan 3", "Lucknow metro"], "location_code": 2356,
                                 "language_code": "en"}])
        self.assertEqual(len(rejected), 1)

    def test_batch_cap_is_applied(self):
        accepted, _, _ = seo.search_volume_request([f"topic {i}" for i in range(seo.MAX_KEYWORDS_PER_REQUEST + 25)])
        self.assertEqual(len(accepted), seo.MAX_KEYWORDS_PER_REQUEST)


class ParseTests(unittest.TestCase):
    def test_missing_volume_is_unmeasured_never_zero(self):
        payload = _ok_payload([{"keyword": "solar eclipse", "search_volume": 1900, "competition": "LOW", "cpc": 0.4}])
        records = seo.parse_search_volume(payload, ["solar eclipse", "unknown topic"])
        self.assertTrue(records["solar eclipse"]["measured"])
        self.assertEqual(records["solar eclipse"]["search_volume"], 1900)
        self.assertFalse(records["unknown topic"]["measured"])
        self.assertIsNone(records["unknown topic"]["search_volume"])
        self.assertTrue(records["solar eclipse"]["web_search_volume_not_youtube"])

    def test_null_volume_is_unmeasured(self):
        payload = _ok_payload([{"keyword": "k", "search_volume": None}])
        self.assertFalse(seo.parse_search_volume(payload, ["k"])["k"]["measured"])

    def test_failed_envelope_or_task_is_rejected(self):
        with self.assertRaises(pr.InvalidOutput):
            seo.parse_search_volume({"status_code": 40101, "status_message": "auth"}, ["k"])
        with self.assertRaises(pr.InvalidOutput):
            seo.parse_search_volume(_ok_payload([], task_status=40501), ["k"])
        with self.assertRaises(pr.InvalidOutput):
            seo.parse_search_volume({"status_code": 20000, "tasks": []}, ["k"])


class FetchTests(unittest.TestCase):
    def test_disabled_by_default_and_no_request_is_sent(self):
        session = FakeSession(FakeResponse(200, _ok_payload([])))
        with self.assertRaises(pr.ProviderUnavailable) as ctx:
            seo.fetch_search_volume(_runtime(env={"DATAFORSEO_API_KEY": "dXNlcjpwYXNzd29yZA=="}), ["topic"],
                                    session=session)
        self.assertEqual(ctx.exception.reason, "not_authorized")
        self.assertEqual(session.calls, [])

    def test_authorized_request_uses_documented_endpoint_and_basic_auth(self):
        credential = "dXNlcjpwYXNzd29yZA=="
        env = {"STUDIO_AUTHORIZE_DATAFORSEO_KEYWORD_VOLUME": "1", "DATAFORSEO_API_KEY": credential}
        session = FakeSession(FakeResponse(200, _ok_payload([{"keyword": "lunar eclipse", "search_volume": 880}])))
        result = seo.fetch_search_volume(_runtime(env=env), ["lunar eclipse"], session=session)
        call = session.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["url"], "https://api.dataforseo.com/v3/keywords_data/google_ads/search_volume/live")
        self.assertEqual(call["headers"]["Authorization"], f"Basic {credential}")
        self.assertEqual(call["json"][0]["location_code"], 2356)
        self.assertEqual(result["records"]["lunar eclipse"]["search_volume"], 880)
        self.assertNotIn(credential, json.dumps(result))

    def test_rate_limit_is_classified_retryable_and_bounded(self):
        env = {"STUDIO_AUTHORIZE_DATAFORSEO_KEYWORD_VOLUME": "1", "DATAFORSEO_API_KEY": "dXNlcjpwYXNzd29yZA=="}
        session = FakeSession(FakeResponse(429, None))
        with self.assertRaises(pr.ProviderFailed) as ctx:
            seo.fetch_search_volume(_runtime(env=env), ["topic"], session=session)
        self.assertEqual(ctx.exception.error_class, "rate_limited")
        self.assertEqual(len(session.calls), 2)  # spec max_attempts

    def test_authentication_failure_is_not_retried(self):
        env = {"STUDIO_AUTHORIZE_DATAFORSEO_KEYWORD_VOLUME": "1", "DATAFORSEO_API_KEY": "dXNlcjpwYXNzd29yZA=="}
        session = FakeSession(FakeResponse(401, None))
        with self.assertRaises(pr.ProviderFailed) as ctx:
            seo.fetch_search_volume(_runtime(env=env), ["topic"], session=session)
        self.assertEqual(ctx.exception.error_class, "authentication")
        self.assertEqual(len(session.calls), 1)

    def test_cost_cap_refuses_because_cost_is_unpublished(self):
        env = {"STUDIO_AUTHORIZE_DATAFORSEO_KEYWORD_VOLUME": "1", "DATAFORSEO_API_KEY": "dXNlcjpwYXNzd29yZA=="}
        runtime = pr.ProviderRuntime(pr.ProviderRegistry([seo.dataforseo_spec()]), env=env,
                                     budget=pr.RunBudget(max_cost_usd=2.0), sleep=lambda s: None)
        session = FakeSession(FakeResponse(200, _ok_payload([])))
        with self.assertRaisesRegex(pr.BudgetExceeded, "unknown per-request cost"):
            seo.fetch_search_volume(runtime, ["topic"], session=session)
        self.assertEqual(session.calls, [])

    def test_only_invalid_keywords_means_no_request(self):
        env = {"STUDIO_AUTHORIZE_DATAFORSEO_KEYWORD_VOLUME": "1", "DATAFORSEO_API_KEY": "dXNlcjpwYXNzd29yZA=="}
        session = FakeSession(FakeResponse(200, _ok_payload([])))
        result = seo.fetch_search_volume(_runtime(env=env), ["bad; x"], session=session)
        self.assertEqual(result["records"], {})
        self.assertEqual(session.calls, [])


class RankingTests(unittest.TestCase):
    def test_measured_demand_raises_rank_but_unmeasured_is_not_zero(self):
        candidates = [
            {"title": "Measured topic", "keyword": "solar eclipse", "audience_relevance": 0.6,
             "educational_value": 0.6, "timeliness": 0.5, "novelty": 0.5, "channel_relevance": 0.6,
             "source_availability": 0.6, "visual_potential": 0.6, "research_feasibility": 0.6},
            {"title": "Unmeasured topic", "keyword": "obscure thing", "audience_relevance": 0.6,
             "educational_value": 0.6, "timeliness": 0.5, "novelty": 0.5, "channel_relevance": 0.6,
             "source_availability": 0.6, "visual_potential": 0.6, "research_feasibility": 0.6},
        ]
        demand = {"solar eclipse": {"measured": True, "search_volume": 90000, "competition_bucket": "LOW",
                                    "source": "dataforseo:google_ads:search_volume"}}
        ranked = seo.rank_topics(candidates, demand=demand)
        self.assertEqual(ranked[0]["title"], "Measured topic")
        unmeasured = next(r for r in ranked if r["title"] == "Unmeasured topic")
        self.assertIn("search_demand", unmeasured["missing_signals"])
        self.assertEqual(unmeasured["score_basis"], "editorial_only")
        self.assertEqual(unmeasured["signals"]["search_demand"], None)
        # Renormalization: the unmeasured topic is not dragged down by a phantom zero.
        self.assertGreater(unmeasured["score"], 0.5)
        self.assertLess(unmeasured["confidence"], 1.0)

    def test_demand_score_is_monotonic_capped_and_none_when_unknown(self):
        self.assertIsNone(seo.demand_score(None))
        self.assertEqual(seo.demand_score(0), 0.0)
        self.assertLess(seo.demand_score(100), seo.demand_score(10_000))
        self.assertEqual(seo.demand_score(10_000_000), 1.0)

    def test_editorial_signals_must_be_unit_interval(self):
        with self.assertRaises(ValueError):
            seo.rank_topics([{"title": "t", "audience_relevance": 1.5}])
        with self.assertRaises(ValueError):
            seo.rank_topics([{"title": "t", "novelty": float("nan")}])
        with self.assertRaises(ValueError):
            seo.rank_topics([{"audience_relevance": 0.5}])

    def test_ranking_is_deterministic_for_ties(self):
        candidates = [{"title": "b topic", "novelty": 0.5}, {"title": "a topic", "novelty": 0.5}]
        self.assertEqual([r["title"] for r in seo.rank_topics(candidates)], ["a topic", "b topic"])

    def test_no_signals_gives_zero_with_zero_confidence(self):
        ranked = seo.rank_topics([{"title": "empty"}])
        self.assertEqual(ranked[0]["score"], 0.0)
        self.assertEqual(ranked[0]["confidence"], 0.0)

    def test_registry_keeps_paid_provider_disabled_and_free_fallback_available(self):
        registry = seo.build_seo_registry()
        runtime = pr.ProviderRuntime(registry, env={})
        statuses = {s["provider_id"]: s["status"] for s in (runtime.availability(x) for x in registry.all())}
        self.assertEqual(statuses["dataforseo-keyword-volume"], "not_authorized")
        self.assertEqual(statuses["editorial-topic-scoring"], "ready")


if __name__ == "__main__":
    unittest.main()
