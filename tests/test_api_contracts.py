"""Offline API contract tools: sanitized captures, response validation, contract-change detection."""
import json
import unittest

from core import api_contracts as ac
from core import provider_runtime as pr

SECRET_TOKEN = "tok_live_9f8e7d6c5b4a"
SECRET_COOKIE = "sess=abc123secretcookie"
PRIVATE_EMAIL = "private.person@example.com"


def _har():
    body = {"id": "job-42", "status": "done", "owner": PRIVATE_EMAIL, "outputs": [{"url": "https://cdn.example.com/a.mp4", "width": 1920}]}
    return {"log": {"entries": [
        {"request": {"method": "POST", "url": f"https://api.example.com/v1/jobs?api_key={SECRET_TOKEN}&prompt=calm%20sea",
                     "headers": [{"name": "Authorization", "value": f"Bearer {SECRET_TOKEN}"},
                                 {"name": "Cookie", "value": SECRET_COOKIE},
                                 {"name": "Content-Type", "value": "application/json"}],
                     "postData": {"mimeType": "application/json", "text": json.dumps({"prompt": "calm sea", "seed": 7})}},
         "response": {"status": 200, "content": {"mimeType": "application/json", "text": json.dumps(body)}}},
        {"request": {"method": "GET", "url": f"https://api.example.com/v1/jobs/job-42?token={SECRET_TOKEN}",
                     "headers": [{"name": "x-api-key", "value": SECRET_TOKEN}]},
         "response": {"status": 404, "content": {"mimeType": "text/plain", "text": "not found"}}},
    ]}}


class SanitizeTests(unittest.TestCase):
    def setUp(self):
        self.clean = ac.sanitize_har(_har())
        self.text = json.dumps(self.clean)

    def test_no_secret_or_private_value_survives(self):
        # Path segments are kept on purpose (the endpoint inventory needs them); values in bodies are not.
        for secret in (SECRET_TOKEN, SECRET_COOKIE, PRIVATE_EMAIL, "calm sea", "cdn.example.com/a.mp4"):
            self.assertNotIn(secret, self.text, secret)

    def test_sensitive_headers_and_query_values_are_redacted(self):
        first = self.clean["entries"][0]
        headers = {h["name"]: h["value"] for h in first["request_headers"]}
        self.assertEqual(headers["Authorization"], ac.REDACTED)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertIn("api_key=%5BREDACTED%5D", first["url"])
        self.assertIn("prompt=calm", first["url"])

    def test_response_body_is_kept_as_shape_only(self):
        shape = self.clean["entries"][0]["response_body_shape"]
        self.assertEqual(shape["type"], "object")
        self.assertEqual(shape["properties"]["status"], {"type": "string"})
        self.assertEqual(shape["properties"]["outputs"]["items"]["properties"]["width"], {"type": "integer"})

    def test_non_json_bodies_have_no_shape(self):
        self.assertIsNone(self.clean["entries"][1]["response_body_shape"])

    def test_rejects_non_har_input(self):
        with self.assertRaises(ac.ContractError):
            ac.sanitize_har({"nope": 1})

    def test_url_userinfo_is_stripped(self):
        self.assertEqual(ac.sanitize_url("https://user:pw@api.example.com/x?q=1"), "https://api.example.com/x?q=1")


class InventoryTests(unittest.TestCase):
    def test_inventory_groups_by_method_and_path(self):
        rows = ac.endpoint_inventory(ac.sanitize_har(_har()))
        self.assertEqual([(r["method"], r["path"]) for r in rows],
                         [("GET", "/v1/jobs/job-42"), ("POST", "/v1/jobs")])
        self.assertEqual(rows[1]["statuses"], [200])
        self.assertEqual(rows[0]["statuses"], [404])


class ShapeTests(unittest.TestCase):
    def test_fingerprint_ignores_values_but_sees_structure(self):
        a = ac.json_shape({"id": "x", "n": 1})
        b = ac.json_shape({"id": "completely different", "n": 99})
        c = ac.json_shape({"id": "x", "n": "1"})
        self.assertEqual(ac.shape_fingerprint(a), ac.shape_fingerprint(b))
        self.assertNotEqual(ac.shape_fingerprint(a), ac.shape_fingerprint(c))

    def test_contract_changes_report_added_removed_and_retyped(self):
        old = ac.json_shape({"id": "x", "n": 1, "gone": True})
        new = ac.json_shape({"id": "x", "n": "1", "extra": []})
        changes = ac.contract_changes(old, new)
        self.assertEqual(changes["added"], ["$.extra"])
        self.assertEqual(changes["removed"], ["$.gone"])
        self.assertEqual(changes["retyped"], ["$.n"])

    def test_identical_contracts_have_no_changes(self):
        shape = ac.json_shape({"a": [{"b": 1}]})
        self.assertEqual(ac.contract_changes(shape, shape), {"added": [], "removed": [], "retyped": []})


class ValidationTests(unittest.TestCase):
    SCHEMA = {"type": "object", "required": ["id", "status"],
              "properties": {"id": {"type": "string"}, "status": {"enum": ["queued", "done"]},
                             "outputs": {"type": "array", "items": {"type": "object", "required": ["url"]}}}}

    def test_valid_response_passes(self):
        ac.validate_response({"id": "a", "status": "done", "outputs": [{"url": "u"}]}, self.SCHEMA)

    def test_missing_field_wrong_type_and_bad_enum_are_rejected(self):
        for bad in ({"status": "done"}, {"id": 5, "status": "done"}, {"id": "a", "status": "lost"},
                    {"id": "a", "status": "done", "outputs": [{}]}):
            with self.assertRaises(ac.ContractError, msg=str(bad)):
                ac.validate_response(bad, self.SCHEMA)

    def test_bool_is_not_an_integer_or_number(self):
        with self.assertRaises(ac.ContractError):
            ac.validate_response(True, {"type": "integer"})
        with self.assertRaises(ac.ContractError):
            ac.validate_response(False, {"type": "number"})

    def test_unsupported_keywords_fail_closed(self):
        with self.assertRaises(ac.ContractError):
            ac.validate_response({}, {"type": "object", "pattern": "x"})

    def test_contract_breach_is_an_invalid_output_and_is_not_retried(self):
        spec = pr.ProviderSpec(provider_id="contract-check", kind="research", version="1", license="MIT",
                               commercial_use=True, cost_class="free", hardware="remote")
        calls = []

        def operation(request, timeout):
            calls.append(1)
            return {"id": 1, "status": "done"}

        runtime = pr.ProviderRuntime(pr.ProviderRegistry([spec]), env={})
        with self.assertRaises(pr.ProviderFailed) as ctx:
            runtime.call("contract-check", {"q": 1}, operation,
                         validate=lambda v: ac.validate_provider_response("contract-check", v, self.SCHEMA))
        self.assertEqual(ctx.exception.error_class, "invalid_output")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
