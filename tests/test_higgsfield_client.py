"""OpenHiggsfield adapter tests.

Evidence level: UNIT. A scripted fake platform stands in for the paid service. These tests prove the
request mapping, cost-safety and asset-validation rules; they do not prove live generation.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import requests

from core import higgsfield_client as hf
from core import provider_runtime as pr

MP4_HEAD = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 4096
HTML_BYTES = b"<html>blocked</html>" + b"x" * 4096


class FakeResponse:
    def __init__(self, status=200, json_body=None, content=b"", headers=None):
        self.status_code = status
        self._json = json_body
        self._content = content
        self.headers = headers or {}

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json

    def iter_content(self, chunk_size=1024):
        for start in range(0, len(self._content), chunk_size):
            yield self._content[start:start + chunk_size]


class FakeSession:
    """Routes by (method, path-or-url prefix). Records every call so tests can assert send counts."""

    def __init__(self, routes):
        self.routes = list(routes)
        self.calls = []

    def request(self, method, url, headers=None, json=None, timeout=None, stream=False):
        self.calls.append({"method": method, "url": url, "headers": dict(headers or {}), "json": json})
        for index, (route_method, prefix, handler) in enumerate(self.routes):
            if route_method == method and url.startswith(prefix):
                result = handler() if callable(handler) else handler
                if isinstance(result, Exception):
                    raise result
                return result
        raise AssertionError(f"unexpected request {method} {url}")

    def sent(self, method, prefix):
        return [c for c in self.calls if c["method"] == method and c["url"].startswith(prefix)]


BASE = "https://platform.example.test"
KEY = "id123:secretsecret"
CATALOG = hf.load_catalog()


def _runtime(tmp: Path, env_extra=None, authorized=True, cache=True, budget=None):
    env = {"HF_API_BASE_URL": BASE, "HIGGSFIELD_API_KEY": KEY}
    if authorized:
        env["STUDIO_AUTHORIZE_HIGGSFIELD_VIDEO"] = "1"
        env["STUDIO_AUTHORIZE_HIGGSFIELD_IMAGE"] = "1"
    env.update(env_extra or {})
    # The fake HTTP platform has a fixed test tariff. Live specs stay unpriced.
    from dataclasses import replace
    specs = hf.register(pr.ProviderRegistry()).all()
    registry = pr.ProviderRegistry(replace(spec, estimated_cost_usd=0.25) for spec in specs)
    if budget is None:
        budget = pr.RunBudget(max_cost_usd=1.0)
    cache_store = pr.ArtifactCache(tmp / "cache") if cache else None
    if cache_store:
        cache_store.root.mkdir(parents=True, exist_ok=True)
    return pr.ProviderRuntime(registry, env=env, cache=cache_store, budget=budget,
                              sleep=lambda s: None, rng=lambda: 0.5)


def _platform_factory(session):
    def factory(env):
        return hf.HiggsfieldPlatform(base_url=env["HF_API_BASE_URL"], api_key=env["HIGGSFIELD_API_KEY"],
                                     session=session, sleep=lambda s: None, poll_interval=0)
    return factory


class CatalogSnapshotTests(unittest.TestCase):
    def test_snapshot_is_pinned_and_complete(self):
        self.assertEqual(CATALOG["upstream"]["commit"], hf.UPSTREAM_COMMIT)
        self.assertEqual(len(CATALOG["models"]), 38)
        self.assertTrue(CATALOG["upstream"]["license"].startswith("NONE_FOUND"))

    def test_snapshot_rejects_other_commits(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            data = json.loads((hf.CATALOG_PATH).read_text(encoding="utf-8"))
            data["upstream"]["commit"] = "0" * 40
            path = tmp / "catalog.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "pinned upstream commit"):
                hf.load_catalog(path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_supported_modes_match_documented_exclusions(self):
        # Custom-mapped models must not be claimed as supported.
        for model in ("soul-2", "kling-3-std", "seedance-2", "kling-o3", "kling-3-motion-std"):
            self.assertEqual(hf.supported_modes(CATALOG["models"][model]), {}, model)
        # LTX start frames are not routed by the upstream mapper: refused.
        ltx = hf.supported_modes(CATALOG["models"]["ltx-2.5-fast"])
        self.assertTrue(ltx["text"])
        self.assertFalse(ltx["start"])
        # kling-2.5 text requests are routed to the image-to-video path upstream: text refused.
        kling25 = hf.supported_modes(CATALOG["models"]["kling-2.5"])
        self.assertFalse(kling25["text"])
        self.assertTrue(kling25["start"])


class PlanRequestTests(unittest.TestCase):
    def test_text_request_uses_verified_path_and_only_mapped_keys(self):
        plan = hf.plan_request(CATALOG, "wan-3", surface="video", prompt="Ganga at dawn",
                               settings={"aspectRatio": "9:16", "duration": 5})
        self.assertEqual(plan["path"], "alibaba/wan-3.0/text-to-video")
        self.assertEqual(plan["body"]["aspect_ratio"], "9:16")
        self.assertNotIn("image_url", plan["body"])

    def test_start_frame_requires_https_and_privacy_authorization(self):
        with self.assertRaisesRegex(hf.RequestRejected, "https"):
            hf.plan_request(CATALOG, "wan-3", surface="video", prompt="x",
                            start_url="http://example.org/a.png", public_media_authorized=True)
        with self.assertRaisesRegex(hf.RequestRejected, "privacy gate"):
            hf.plan_request(CATALOG, "wan-3", surface="video", prompt="x",
                            start_url="https://example.org/a.png")
        plan = hf.plan_request(CATALOG, "wan-3", surface="video", prompt="x",
                               start_url="https://example.org/a.png", public_media_authorized=True)
        self.assertEqual(plan["path"], "alibaba/wan-3.0/image-to-video")
        self.assertEqual(plan["body"]["image_url"], "https://example.org/a.png")

    def test_rejects_out_of_range_unknown_and_mismatched_inputs(self):
        cases = [
            dict(model_id="wan-3", surface="video", prompt="x", settings={"duration": 99}),
            dict(model_id="wan-3", surface="video", prompt="x", settings={"aspectRatio": "21:9"}),
            dict(model_id="wan-3", surface="video", prompt="x", settings={"nope": 1}),
            dict(model_id="wan-3", surface="video", prompt="x", settings={"resolution": 720}),
            dict(model_id="flux-2", surface="video", prompt="x"),
            dict(model_id="kling-3-std", surface="video", prompt="x"),
            dict(model_id="wan-3", surface="video", prompt="   "),
            dict(model_id="wan-3", surface="video", prompt="x" * 2001),
            dict(model_id="wan-3", surface="video", prompt="x", unsupported_inputs=("end_frame",)),
            dict(model_id="../etc", surface="video", prompt="x"),
            dict(model_id="not-a-model", surface="video", prompt="x"),
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(hf.RequestRejected):
                    hf.plan_request(CATALOG, **kwargs)

    def test_boolean_settings_are_type_checked(self):
        # No generic model exposes a boolean, so this checks the validator directly.
        with self.assertRaisesRegex(hf.RequestRejected, "true or false"):
            hf._validate_setting("sound", {"type": "boolean", "default": True}, "yes")
        self.assertIs(hf._validate_setting("sound", {"type": "boolean", "default": True}, False), False)


class GenerateFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.out = self.tmp / "assets"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _happy_session(self, status_sequence=("in_progress", "completed"), asset=MP4_HEAD,
                       result_url="https://cdn.example.test/v/abc.mp4?sig=TOPSECRET"):
        statuses = list(status_sequence)

        def status_handler():
            value = statuses.pop(0) if len(statuses) > 1 else statuses[0]
            body = {"status": value, "request_id": "req-1"}
            if value == "completed":
                body["video"] = {"url": result_url}
            return FakeResponse(200, body)

        return FakeSession([
            ("POST", BASE + "/alibaba/wan-3.0/text-to-video",
             FakeResponse(200, {"request_id": "req-1", "status": "queued",
                                "status_url": "x", "cancel_url": "y"})),
            ("GET", BASE + "/requests/req-1/status", status_handler),
            ("GET", "https://cdn.example.test/", FakeResponse(200, content=asset,
                                                              headers={"Content-Length": str(len(asset))})),
        ])

    def test_end_to_end_with_fake_platform_downloads_validated_asset(self):
        runtime = _runtime(self.tmp)
        session = self._happy_session()
        result = hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="A calm river",
                             output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertTrue(result.value.is_file())
        self.assertEqual(result.value.suffix, ".mp4")
        provenance = json.loads((result.value.with_name(result.value.name + ".provenance.json")).read_text())
        self.assertEqual(provenance["request_id"], "req-1")
        self.assertEqual(provenance["asset_host"], "cdn.example.test")
        self.assertEqual(result.value.name.split(".")[-1], "mp4")
        self.assertNotIn("TOPSECRET", json.dumps(provenance))
        self.assertEqual(session.sent("POST", BASE)[0]["headers"]["Authorization"], f"Key {KEY}")

    def test_cache_hit_avoids_a_second_paid_submission(self):
        runtime = _runtime(self.tmp)
        first_session = self._happy_session()
        first = hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="Same prompt",
                            output_dir=self.out, platform_factory=_platform_factory(first_session))
        second_session = FakeSession([])
        second = hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="Same prompt",
                             output_dir=self.out, platform_factory=_platform_factory(second_session))
        self.assertTrue(second.from_cache)
        self.assertEqual(second_session.calls, [])
        self.assertEqual(first.value, second.value)

    def test_unauthorized_provider_sends_nothing(self):
        runtime = _runtime(self.tmp, authorized=False)
        session = FakeSession([])
        with self.assertRaises(pr.ProviderUnavailable) as ctx:
            hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="x",
                        output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(ctx.exception.reason, "not_authorized")
        self.assertEqual(session.calls, [])

    def test_terminal_nsfw_status_is_not_retried_and_submits_once(self):
        runtime = _runtime(self.tmp)
        session = FakeSession([
            ("POST", BASE + "/alibaba/wan-3.0/text-to-video",
             FakeResponse(200, {"request_id": "req-2", "status": "queued"})),
            ("GET", BASE + "/requests/req-2/status", FakeResponse(200, {"status": "nsfw", "request_id": "req-2"})),
        ])
        with self.assertRaises(pr.ProviderFailed) as ctx:
            hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="risky",
                        output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(ctx.exception.attempts, 1)
        self.assertEqual(len(session.sent("POST", BASE)), 1)

    def test_ambiguous_5xx_submit_is_never_retried(self):
        runtime = _runtime(self.tmp)
        session = FakeSession([
            ("POST", BASE + "/alibaba/wan-3.0/text-to-video", FakeResponse(503, {"detail": "busy"})),
        ])
        with self.assertRaises(pr.ProviderFailed):
            hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="x",
                        output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(len(session.sent("POST", BASE)), 1)

    def test_explicit_rate_limit_on_submit_is_retried(self):
        runtime = _runtime(self.tmp)
        responses = [FakeResponse(429, {"detail": "slow down"}, headers={"Retry-After": "1"}),
                     FakeResponse(200, {"request_id": "req-3", "status": "queued"})]
        session = FakeSession([
            ("POST", BASE + "/alibaba/wan-3.0/text-to-video", lambda: responses.pop(0)),
            ("GET", BASE + "/requests/req-3/status",
             FakeResponse(200, {"status": "completed", "request_id": "req-3",
                                "video": {"url": "https://cdn.example.test/a.mp4"}})),
            ("GET", "https://cdn.example.test/", FakeResponse(200, content=MP4_HEAD,
                                                              headers={"Content-Length": str(len(MP4_HEAD))})),
        ])
        result = hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="retry me",
                             output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(result.attempts, 2)
        self.assertEqual(len(session.sent("POST", BASE)), 2)

    def test_html_error_page_is_not_accepted_as_a_video(self):
        runtime = _runtime(self.tmp)
        session = self._happy_session(asset=HTML_BYTES)
        with self.assertRaises(pr.ProviderFailed) as ctx:
            hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="x",
                        output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(ctx.exception.error_class, "invalid_output")
        leftovers = [p for p in self.out.iterdir() if p.is_file()] if self.out.exists() else []
        self.assertEqual(leftovers, [], "rejected downloads must not remain on disk")

    def test_image_provider_accepts_png_and_names_by_detected_container(self):
        runtime = _runtime(self.tmp)
        session = FakeSession([
            ("POST", BASE + "/flux-2-pro", FakeResponse(200, {"request_id": "img-1", "status": "queued"})),
            ("GET", BASE + "/requests/img-1/status",
             FakeResponse(200, {"status": "completed", "request_id": "img-1",
                                "images": [{"url": "https://cdn.example.test/i.png"}]})),
            ("GET", "https://cdn.example.test/", FakeResponse(200, content=PNG_BYTES,
                                                              headers={"Content-Length": str(len(PNG_BYTES))})),
        ])
        # flux-2 is routed to the verified text path flux-2-pro in the catalog snapshot.
        result = hf.generate(runtime, provider_id="higgsfield-image", model_id="flux-2", prompt="a lamp",
                             output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(result.value.suffix, ".png")

    def test_non_https_result_url_is_refused(self):
        runtime = _runtime(self.tmp)
        session = FakeSession([
            ("POST", BASE + "/alibaba/wan-3.0/text-to-video", FakeResponse(200, {"request_id": "r4", "status": "queued"})),
            ("GET", BASE + "/requests/r4/status",
             FakeResponse(200, {"status": "completed", "request_id": "r4", "video": {"url": "http://cdn.example.test/a.mp4"}})),
        ])
        with self.assertRaises(pr.ProviderFailed):
            hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="x",
                        output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(session.sent("GET", "http://"), [])

    def test_polling_gives_up_after_consecutive_misses(self):
        runtime = _runtime(self.tmp)

        def broken():
            return requests.exceptions.ConnectionError("network down")

        session = FakeSession([
            ("POST", BASE + "/alibaba/wan-3.0/text-to-video", FakeResponse(200, {"request_id": "r5", "status": "queued"})),
            ("GET", BASE + "/requests/r5/status", broken),
        ])
        with self.assertRaises(pr.ProviderFailed) as ctx:
            hf.generate(runtime, provider_id="higgsfield-video", model_id="wan-3", prompt="x",
                        output_dir=self.out, platform_factory=_platform_factory(session))
        self.assertEqual(ctx.exception.error_class, "deadline_exceeded")
        self.assertEqual(len(session.sent("POST", BASE)), 1)

    def test_request_id_is_percent_encoded_in_status_path(self):
        platform = hf.HiggsfieldPlatform(base_url=BASE, api_key=KEY, session=FakeSession([
            ("GET", BASE + "/requests/a%2Fb/status", FakeResponse(200, {"status": "completed"})),
        ]), sleep=lambda s: None, poll_interval=0)
        self.assertEqual(platform.wait("a/b", deadline=float("inf"), timeout=5)["status"], "completed")


class PlatformConstructionTests(unittest.TestCase):
    def test_base_url_and_key_format_are_validated(self):
        with self.assertRaisesRegex(ValueError, "https"):
            hf.HiggsfieldPlatform(base_url="http://example.org", api_key=KEY)
        with self.assertRaisesRegex(ValueError, "id:secret"):
            hf.HiggsfieldPlatform(base_url=BASE, api_key="no-colon-here")

    def test_spec_declares_paid_authorization_and_unknown_license(self):
        spec = hf.HIGGSFIELD_VIDEO
        self.assertTrue(spec.requires_authorization)
        self.assertEqual(spec.cost_class, "paid_metered")
        self.assertIsNone(spec.commercial_use)
        self.assertIn("unknown", spec.license)
        self.assertEqual(spec.validate(), [])


if __name__ == "__main__":
    unittest.main()
