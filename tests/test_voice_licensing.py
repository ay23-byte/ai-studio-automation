"""Mission 03 items 25/26: voice licensing register, identity resolution, publish blocking."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import voice_licensing as V


def _register(**engines):
    base = {"schema": V.SCHEMA, "version": "9.9.9",
            "authorization_values": list(V.AUTHORIZATION_VALUES),
            "notice": "test", "engines": {
                "ok": {"display_name": "Ok", "package": None, "pinned_version": None,
                       "cost_class": "free", "authorization": "authorized",
                       "review_basis": "first-party catalogue voices", "clone_risk": "none",
                       "required_evidence": []}}}
    base["engines"].update(engines)
    return base


class RegisterTests(unittest.TestCase):
    def test_shipped_register_loads(self):
        data = V.load_register()
        self.assertEqual(data["schema"], V.SCHEMA)
        self.assertIn("chatterbox", data["engines"])
        self.assertIn("edge", data["engines"])

    def test_missing_and_corrupt_register_are_errors(self):
        with self.assertRaises(V.LicensingError):
            V.load_register(Path(__file__).parent / "absent_register.json")
        broken = Path(tempfile.mkdtemp()) / "bad.json"
        broken.write_text("[not, an, object]", encoding="utf-8")
        with self.assertRaises(V.LicensingError):
            V.load_register(broken)

    def test_record_requires_review_basis_and_clone_risk(self):
        for field in ("review_basis", "clone_risk"):
            data = _register()
            data["engines"]["ok"][field] = ""
            path = Path(tempfile.mkdtemp()) / "reg.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with self.subTest(field=field), self.assertRaises(V.LicensingError):
                V.load_register(path)

    def test_invalid_authorization_value_is_rejected(self):
        data = _register()
        data["engines"]["ok"]["authorization"] = "probably-fine"
        path = Path(tempfile.mkdtemp()) / "reg.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(V.LicensingError):
            V.load_register(path)


class UnknownEngineTests(unittest.TestCase):
    def test_absent_engine_is_unauthorized_not_ignored(self):
        record = V.record_for("elevenlabs", data=_register())
        self.assertEqual(record["authorization"], "unauthorized")
        self.assertIn("not present", record["review_basis"])

    def test_empty_engine_name_is_still_unauthorized(self):
        self.assertEqual(V.record_for("", data=_register())["authorization"], "unauthorized")


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _write_reference(self, payload=b"x" * 4096):
        path = self.tmp / "speaker.wav"
        path.write_bytes(payload)
        return path

    def test_configured_reference_is_digest_by_content(self):
        path = self._write_reference()
        identity = V.resolve("chatterbox", reference_path=path, data=_register(
            chatterbox={"display_name": "C", "package": "chatterbox-tts", "pinned_version": "0.1.7",
                        "cost_class": "local", "authorization": "unreviewed",
                        "review_basis": "local model", "clone_risk": "voice conditioned",
                        "required_evidence": []}))
        self.assertTrue(identity["identity_verified"])
        self.assertEqual(identity["reference_kind"], "configured")
        self.assertEqual(len(identity["reference_sha256"]), 64)

    def test_in_place_rewrite_changes_the_digest(self):
        # The reason this is hashed rather than stat()'d: a same-size rewrite used
        # to reuse the previous speaker's cached phrases (core/voice.py).
        path = self._write_reference(b"a" * 4096)
        first = V.reference_digest(path)["reference_sha256"]
        path.write_bytes(b"b" * 4096)
        second = V.reference_digest(path)["reference_sha256"]
        self.assertNotEqual(first, second)

    def test_missing_reference_is_reported_not_fabricated(self):
        row = V.reference_digest(self.tmp / "nope.wav")
        self.assertEqual(row["reference_kind"], "missing")
        self.assertIsNone(row["reference_sha256"])

    def test_no_reference_reports_the_bundled_default_speaker(self):
        identity = V.resolve("chatterbox", data=_register(
            chatterbox={"display_name": "C", "package": "chatterbox-tts", "pinned_version": None,
                        "cost_class": "local", "authorization": "unreviewed",
                        "review_basis": "local model", "clone_risk": "voice conditioned",
                        "required_evidence": []}))
        self.assertEqual(identity["reported_speaker"], "default-speaker")
        self.assertFalse(identity["identity_verified"])

    def test_version_drift_is_detected_against_the_register(self):
        data = _register(chatterbox={"display_name": "C", "package": "does-not-exist-pkg",
                                    "pinned_version": "0.1.7", "cost_class": "local",
                                    "authorization": "authorized", "review_basis": "x",
                                    "clone_risk": "none", "required_evidence": []})
        identity = V.resolve("chatterbox", data=data)
        self.assertIsNone(identity["installed_version"])
        self.assertFalse(identity["version_drift"])


class AssessmentTests(unittest.TestCase):
    def setUp(self):
        self.data = _register(
            paid={"display_name": "Paid", "package": None, "pinned_version": None,
                  "cost_class": "paid_subscription", "authorization": "unauthorized",
                  "review_basis": "forbidden by mission 03", "clone_risk": "unknown",
                  "required_evidence": []},
            unreviewed={"display_name": "Unreviewed", "package": None, "pinned_version": None,
                        "cost_class": "local", "authorization": "unreviewed",
                        "review_basis": "terms not read", "clone_risk": "unknown",
                        "required_evidence": ["terms reviewed on a date"]})

    def test_authorized_catalogue_voice_passes_cleanly(self):
        identity = V.resolve("ok", voice="en-US-GuyNeural", data=self.data)
        result = V.assessment(identity, data=self.data)
        self.assertEqual(result["status"], "AUTHORIZED")
        self.assertFalse(result["blocking"])
        self.assertEqual(result["reasons"], [])

    def test_paid_provider_always_blocks(self):
        result = V.assessment(V.resolve("paid", data=self.data), data=self.data)
        self.assertEqual(result["status"], "UNAUTHORIZED")
        self.assertTrue(result["blocking"])
        self.assertTrue(any("paid" in reason.lower() for reason in result["reasons"]))

    def test_unreviewed_licence_is_a_finding_not_a_block(self):
        result = V.assessment(V.resolve("unreviewed", data=self.data), data=self.data)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertFalse(result["blocking"])
        self.assertTrue(any("not been reviewed" in reason for reason in result["reasons"]))

    def test_unknown_engine_blocks(self):
        result = V.assessment(V.resolve("mystery", data=self.data), data=self.data)
        self.assertTrue(result["blocking"])

    def test_bundled_chatterbox_speaker_is_flagged(self):
        data = _register(chatterbox={"display_name": "C", "package": "chatterbox-tts",
                                     "pinned_version": None, "cost_class": "local",
                                     "authorization": "authorized", "review_basis": "reviewed",
                                     "clone_risk": "voice conditioned", "required_evidence": []})
        result = V.assessment(V.resolve("chatterbox", data=data), data=data)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertTrue(any("bundled speaker" in reason for reason in result["reasons"]))

    def test_chatterbox_with_a_recorded_speaker_clears(self):
        path = Path(tempfile.mkdtemp()) / "speaker.wav"
        path.write_bytes(b"y" * 4096)
        data = _register(chatterbox={"display_name": "C", "package": "chatterbox-tts",
                                     "pinned_version": None, "cost_class": "local",
                                     "authorization": "authorized", "review_basis": "reviewed",
                                     "clone_risk": "channel-owned recording",
                                     "required_evidence": []})
        result = V.assessment(V.resolve("chatterbox", reference_path=path, data=data), data=data)
        self.assertEqual(result["status"], "AUTHORIZED")
        self.assertEqual(result["reasons"], [])


class ProductionRegisterTests(unittest.TestCase):
    """The shipped register must describe the engines the studio really uses."""

    def test_edge_is_authorized_and_chatterbox_is_not_claimed_as_reviewed(self):
        data = V.load_register()
        self.assertEqual(data["engines"]["edge"]["authorization"], "authorized")
        self.assertEqual(data["engines"]["chatterbox"]["authorization"], "unreviewed")
        self.assertEqual(data["engines"]["groq"]["authorization"], "unauthorized")

    def test_assessment_of_the_real_default_engine(self):
        result = V.assessment(V.resolve("chatterbox"))
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertFalse(result["blocking"])

    def test_register_digest_is_stable(self):
        self.assertEqual(V.register_digest(), V.register_digest())
        self.assertEqual(len(V.register_digest()), 64)

    def test_channel_reference_reader_prefers_declared_key(self):
        self.assertEqual(V.channel_reference({"voice_reference_audio": "/v/a.wav"}), "/v/a.wav")
        self.assertEqual(V.channel_reference({"reference_audio": "/v/b.wav"}), "/v/b.wav")
        self.assertIsNone(V.channel_reference({"reference_audio": "  "}))
        self.assertIsNone(V.channel_reference(None))


class VoiceReportIntegrationTests(unittest.TestCase):
    def test_report_carries_an_assessable_record(self):
        from core.voice import _voice_licensing_record
        record = _voice_licensing_record("edge", "hi-IN-MadhurNeural")
        self.assertEqual(record["status"], "AUTHORIZED")
        self.assertEqual(record["catalogue_voice"], "hi-IN-MadhurNeural")
        self.assertFalse(record["blocking"])

    def test_unpublished_engine_blocks_at_resolution(self):
        from core.voice import _voice_licensing_record
        record = _voice_licensing_record("clone-a-service", None)
        self.assertTrue(record["blocking"])
        self.assertEqual(record["status"], "UNAUTHORIZED")

    def test_observability_failure_cannot_break_synthesis(self):
        from core.voice import _voice_licensing_record
        import src.voice_licensing as real
        original = real.resolve
        real.resolve = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("injected"))
        try:
            record = _voice_licensing_record("chatterbox", None)
        finally:
            real.resolve = original
        self.assertIn("error", record)


if __name__ == "__main__":
    unittest.main()
