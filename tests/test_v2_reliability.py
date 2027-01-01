"""Milestone 2: dependency checks, retries, logging, checkpoints, notifications."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.production_v2.artifacts import ArtifactStore, sha256_file, validate_file
from src.production_v2.checkpoints import CheckpointStore
from src.production_v2.config import V2Config
from src.production_v2.deps import check_dependencies
from src.production_v2.logging import JsonLogger, redact
from src.production_v2.notify import send_failure_notification
from src.production_v2.retry import RetryPolicy, retry


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = V2Config.from_env({})

    def tearDown(self):
        self.tmp.cleanup()

    def test_retry_succeeds_after_transient_failure(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("temporary")
            return "ok"

        self.assertEqual(retry(flaky, policy=RetryPolicy(3, 0, 0, jitter=False)), "ok")
        self.assertEqual(calls["n"], 3)

    def test_retry_stops_after_limit(self):
        calls = {"n": 0}

        def always_fails():
            calls["n"] += 1
            raise TimeoutError("down")

        with self.assertRaises(TimeoutError):
            retry(always_fails, policy=RetryPolicy(2, 0, 0, jitter=False))
        self.assertEqual(calls["n"], 2)

    def test_json_log_redacts_credentials(self):
        path = self.root / "events.jsonl"
        logger = JsonLogger(path, run_id="test")
        logger.info("upload", access_token="super-secret", note="safe")
        record = json.loads(path.read_text(encoding="utf-8").strip())
        self.assertEqual(record["fields"]["access_token"], "***REDACTED***")
        self.assertEqual(record["fields"]["note"], "safe")
        self.assertEqual(redact({"api_key": "x", "nested": {"client_secret": "y"}}),
                         {"api_key": "***REDACTED***", "nested": {"client_secret": "***REDACTED***"}})

    def test_dependency_report_has_ffmpeg_and_optional_modules(self):
        report = check_dependencies(self.config)
        self.assertIn("checks", report.as_dict())
        names = {c["name"] for c in report.checks}
        self.assertIn(self.config.ffmpeg_binary, names)
        self.assertIn("python:PIL", names)
        self.assertIn("python:edge_tts", names)

    def test_dependency_report_includes_disk_space_and_renderer_availability(self):
        report = check_dependencies(self.config)
        names = {c["name"] for c in report.checks}
        self.assertIn("disk_space", names)
        self.assertIn("renderer:manim", names)
        self.assertIn("renderer:blender", names)
        self.assertIn("renderer:cairosvg", names)
        disk = next(c for c in report.checks if c["name"] == "disk_space")
        self.assertIn(disk["status"], {"PASS", "WARN", "FAIL"})
        self.assertIn("GB free", disk["detail"])

    def test_checkpoint_resume_stage(self):
        store = CheckpointStore(self.root / "checkpoint.json")
        self.assertEqual(store.resume_stage(), "research")
        store.done("research", {"sources": 3})
        self.assertTrue(store.is_done("research"))
        self.assertEqual(store.resume_stage(), "script")
        store.failed("script", "bad script")
        self.assertIn("script", store.data["failed"])

    def test_artifact_manifest_contains_checksums(self):
        store = ArtifactStore(self.root, "run-1")
        store.write_text("a.txt", "hello")
        store.write_json("b.json", {"ok": True})
        manifest = store.finalize_manifest()
        data = json.loads(manifest.read_text(encoding="utf-8"))
        paths = {f["path"] for f in data["files"]}
        self.assertEqual(paths, {"a.txt", "b.json"})
        digest = sha256_file(store.path("a.txt"))
        self.assertTrue(any(f["sha256"] == digest for f in data["files"]))
        self.assertEqual(validate_file(store.path("a.txt"), min_bytes=1)["size_bytes"], 5)
        with self.assertRaises(Exception):
            validate_file(store.path("missing.txt"))

    def test_notification_uses_injected_transport_and_never_leaks_token(self):
        sent = []
        config = V2Config.from_env({"PV2_FAILURE_WEBHOOK": "https://example.invalid/hook"})
        config.failure_webhook = "https://example.invalid/hook"
        ok = send_failure_notification("FAILED", {"run_id": "r1", "access_token": "secret"},
                                       config, transport=lambda url, data: sent.append((url, data)))
        self.assertTrue(ok)
        self.assertNotIn(b"secret", sent[0][1])


if __name__ == "__main__":
    unittest.main()

def test_v2_failure_report_contains_checkpoint_and_action(tmp_path):
    from src.production_v2.pipeline import _failure_report
    from src.production_v2.errors import RenderError
    from src.production_v2.checkpoints import CheckpointStore
    store = CheckpointStore(tmp_path / "cp.json")
    store.done("research")
    store.done("script")
    report = _failure_report(RenderError("boom"), checkpoints=store, content_type="documentary", run_id="r1")
    assert report["failed_stage"] == "narration"
    assert report["last_valid_checkpoint"] == "script"
    assert report["completed_stages"] == ["research", "script"]
    assert report["error_category"] == "render"
    assert report["recoverable"] is True
    assert "checkpoint" in report["suggested_action"].lower()
    assert report["error_type"] == "RenderError"

def test_v2_pipeline_records_checkpoint_failure_on_dependency_error(tmp_path, monkeypatch):
    from src.production_v2.pipeline import run_pipeline, dossier_from_dict
    from src.production_v2.cli import DEMO_DOSSIERS
    from src.production_v2.config import V2Config
    from src.production_v2 import deps
    import json

    def boom(*a, **k):
        from src.production_v2.errors import DependencyError
        raise DependencyError("ffmpeg missing")
    monkeypatch.setattr(deps, "require_dependencies", boom)
    env = {"PV2_OUTPUT_DIR": str(tmp_path), "PV2_DEMO_MODE": "1", "PV2_UPLOAD": "0"}
    config = V2Config.from_env(env)
    data = DEMO_DOSSIERS["documentary"]
    result = run_pipeline("documentary", data["topic"], dossier_from_dict(data), config)
    assert result["state"] == "FAILED"
    assert result["error_code"] == "DEPENDENCY_MISSING"
    fr = result["failure_report"]
    assert fr["failed_stage"] == "research"
    assert fr["error_category"] == "dependency"
    assert fr["last_valid_checkpoint"] is None
    cp = json.loads((tmp_path / result["run_id"] / "checkpoints.json").read_text(encoding="utf-8"))
    assert "research" in cp.get("failed", {})
    assert cp["failed"]["research"] == "DEPENDENCY_MISSING"

def test_v2_pipeline_resumes_narration_from_checkpoint(tmp_path, monkeypatch):
    from src.production_v2.pipeline import run_pipeline, dossier_from_dict
    from src.production_v2.cli import DEMO_DOSSIERS
    from src.production_v2.config import V2Config
    from src.production_v2 import pipeline as pl
    from src.production_v2.checkpoints import CheckpointStore
    import json, wave

    def make_wav(path, seconds=1.0):
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), 'wb') as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
            wf.writeframes(b'\x00\x00' * int(16000 * seconds))

    env = {"PV2_OUTPUT_DIR": str(tmp_path), "PV2_DEMO_MODE": "1", "PV2_UPLOAD": "0"}
    config = V2Config.from_env(env)
    data = DEMO_DOSSIERS["documentary"]
    dossier = dossier_from_dict(data)
    run_id = "resume-test-run"
    run_dir = tmp_path / run_id
    (run_dir / "audio").mkdir(parents=True)
    seg_path = run_dir / "audio" / "seg1.wav"
    make_wav(seg_path)
    make_wav(run_dir / "narration_mix.wav")
    make_wav(run_dir / "narration_master.wav")
    (run_dir / "narration_segments.json").write_text(json.dumps([
        {"id": "s1", "text": "hello world", "start": 0.0, "end": 1.0, "audio_path": str(seg_path), "voice": "realvoice"}
    ]))
    (run_dir / "audio_processing.json").write_text(json.dumps({"ok": True}))
    cp = CheckpointStore(run_dir / "checkpoints.json")
    cp.done("narration", {"narrator": "realvoice"})

    class FakeDeps:
        status = "ok"
        def as_dict(self): return {"status": "ok"}
    import src.production_v2.deps as deps_mod
    monkeypatch.setattr(deps_mod, "require_dependencies", lambda config: FakeDeps())
    monkeypatch.setattr(pl, "send_failure_notification", lambda *a, **k: None)
    monkeypatch.setattr(pl, "select_narrator", lambda config: (_ for _ in ()).throw(AssertionError("select_narrator should not be called on resume")))

    class FakeRecord:
        license = "demo"; sha256 = "abc"
        def as_dict(self): return {"license": "demo", "sha256": "abc"}
    class FakeAsset:
        scene_id = "s1"; kind = "diagram"; description = "d"; record = FakeRecord()
    class FakeLibrary:
        def write_licenses_csv(self, p): Path(p).write_text("a,b\n")
        def write_credits(self, p): Path(p).write_text("credits\n")
    monkeypatch.setattr(pl, "AssetLibrary", FakeLibrary)
    monkeypatch.setattr(pl, "plan_visuals", lambda *a, **k: [FakeAsset()])
    monkeypatch.setattr(pl, "build_subtitles", lambda *a, **k: "1\n00:00:00,000 --> 00:00:01,000\nhello\n")
    monkeypatch.setattr(pl, "build_ass", lambda *a, **k: "[Script Info]\n")
    monkeypatch.setattr(pl.qa, "subtitles", lambda *a, **k: {"status": "PASS", "issues": []})

    class FakeEditor:
        def render(self, **kw):
            out = kw["store"].path("final.mp4")
            out.write_bytes(b"fakevideo")
            return {"video": str(out), "warnings": []}
    monkeypatch.setattr(pl, "Editor", FakeEditor)
    monkeypatch.setattr(pl.qa, "technical", lambda *a, **k: {"status": "PASS", "issues": [], "evidence": {"probe": {"format": {"duration": "1.0"}}}})
    monkeypatch.setattr(pl.qa, "visual", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "audio", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "research", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "content", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "copyright", lambda *a, **k: {"status": "PASS", "issues": []})
    class FakeReport:
        issues = []; warnings = []; upload_eligibility = "FAIL"
        def decision(self): return {"technical_quality": "PASS"}
    monkeypatch.setattr(pl.qa, "build_report", lambda *a, **k: FakeReport())
    class FakeUpload:
        state = "SKIPPED"
        def __init__(self):
            self.__dict__ = {"state": "SKIPPED", "video_id": "", "privacy": "", "uploaded_at": "", "marker": "", "content_hash": "", "version": "", "reused_existing_upload": False, "error": "", "evidence": {}}
    class FakePublisher:
        def __init__(self, *a, **k): pass
        def publish(self, **kw): return FakeUpload()
    monkeypatch.setattr(pl, "PrivatePublisher", FakePublisher)

    result = run_pipeline("documentary", data["topic"], dossier, config, run_id=run_id)
    assert result["state"] == "SKIPPED"
    # narration checkpoint preserved, render/qa completed by this run
    cp2 = CheckpointStore(run_dir / "checkpoints.json")
    assert cp2.is_done("narration")
    assert cp2.is_done("render")
    assert cp2.is_done("qa")

def test_v2_pipeline_clears_invalid_narration_checkpoint(tmp_path, monkeypatch):
    from src.production_v2.pipeline import run_pipeline, dossier_from_dict
    from src.production_v2.cli import DEMO_DOSSIERS
    from src.production_v2.config import V2Config
    from src.production_v2 import pipeline as pl
    from src.production_v2.checkpoints import CheckpointStore
    import json

    env = {"PV2_OUTPUT_DIR": str(tmp_path), "PV2_DEMO_MODE": "1", "PV2_UPLOAD": "0"}
    config = V2Config.from_env(env)
    data = DEMO_DOSSIERS["documentary"]
    dossier = dossier_from_dict(data)
    run_id = "resume-bad-run"
    run_dir = tmp_path / run_id
    run_dir.mkdir(parents=True)
    # checkpoint says narration done, but artifacts are missing
    cp = CheckpointStore(run_dir / "checkpoints.json")
    cp.done("narration", {"narrator": "realvoice"})

    class FakeDeps:
        status = "ok"
        def as_dict(self): return {"status": "ok"}
    import src.production_v2.deps as deps_mod
    monkeypatch.setattr(deps_mod, "require_dependencies", lambda config: FakeDeps())
    monkeypatch.setattr(pl, "send_failure_notification", lambda *a, **k: None)

    called = {"synth": 0}
    class FakeNarrator:
        backend = "realvoice"
        def synthesize(self, script, out, config):
            called["synth"] += 1
            # write minimal artifacts so the pipeline can continue
            out.mkdir(parents=True, exist_ok=True)
            import wave
            seg = out / "seg1.wav"
            with wave.open(str(seg), 'wb') as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
                wf.writeframes(b'\x00\x00'*16000)
            from src.production_v2.models import NarrationSegment
            return [NarrationSegment(id="s1", text="hello", start=0.0, end=1.0, audio_path=str(seg), voice="realvoice")]
    monkeypatch.setattr(pl, "select_narrator", lambda config: [FakeNarrator()])

    def fake_concat(segments, mixed, min_duration=0.0):
        import wave
        mixed.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(mixed), 'wb') as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
            wf.writeframes(b'\x00\x00'*16000)
    def fake_loudnorm(src, dst, config):
        import wave, shutil
        shutil.copyfile(src, dst)
        return {"ok": True}
    monkeypatch.setattr(pl, "concat_segments", fake_concat)
    monkeypatch.setattr(pl, "loudness_normalize", fake_loudnorm)
    monkeypatch.setattr(pl, "analyze_wav", lambda *a, **k: {})

    class FakeRecord:
        license = "demo"; sha256 = "abc"
        def as_dict(self): return {"license": "demo", "sha256": "abc"}
    class FakeAsset:
        scene_id = "s1"; kind = "diagram"; description = "d"; record = FakeRecord()
    class FakeLibrary:
        def write_licenses_csv(self, p): Path(p).write_text("a,b\n")
        def write_credits(self, p): Path(p).write_text("credits\n")
    monkeypatch.setattr(pl, "AssetLibrary", FakeLibrary)
    monkeypatch.setattr(pl, "plan_visuals", lambda *a, **k: [FakeAsset()])
    monkeypatch.setattr(pl, "build_subtitles", lambda *a, **k: "1\n00:00:00,000 --> 00:00:01,000\nhello\n")
    monkeypatch.setattr(pl, "build_ass", lambda *a, **k: "[Script Info]\n")
    monkeypatch.setattr(pl.qa, "subtitles", lambda *a, **k: {"status": "PASS", "issues": []})
    class FakeEditor:
        def render(self, **kw):
            out = kw["store"].path("final.mp4")
            out.write_bytes(b"fakevideo")
            return {"video": str(out), "warnings": []}
    monkeypatch.setattr(pl, "Editor", FakeEditor)
    monkeypatch.setattr(pl.qa, "technical", lambda *a, **k: {"status": "PASS", "issues": [], "evidence": {"probe": {"format": {"duration": "1.0"}}}})
    monkeypatch.setattr(pl.qa, "visual", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "audio", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "research", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "content", lambda *a, **k: {"status": "PASS", "issues": []})
    monkeypatch.setattr(pl.qa, "copyright", lambda *a, **k: {"status": "PASS", "issues": []})
    class FakeReport:
        issues = []; warnings = []; upload_eligibility = "FAIL"
        def decision(self): return {"technical_quality": "PASS"}
    monkeypatch.setattr(pl.qa, "build_report", lambda *a, **k: FakeReport())
    class FakeUpload:
        state = "SKIPPED"
        def __init__(self):
            self.__dict__ = {"state": "SKIPPED", "video_id": "", "privacy": "", "uploaded_at": "", "marker": "", "content_hash": "", "version": "", "reused_existing_upload": False, "error": "", "evidence": {}}
    class FakePublisher:
        def __init__(self, *a, **k): pass
        def publish(self, **kw): return FakeUpload()
    monkeypatch.setattr(pl, "PrivatePublisher", FakePublisher)

    result = run_pipeline("documentary", data["topic"], dossier, config, run_id=run_id)
    assert called["synth"] == 1  # fell back to real synthesis
    assert result["state"] == "SKIPPED"
    cp2 = CheckpointStore(run_dir / "checkpoints.json")
    assert cp2.is_done("narration")

def test_v2_checkpoint_clear_and_payload(tmp_path):
    from src.production_v2.checkpoints import CheckpointStore
    cp = CheckpointStore(tmp_path / "cp.json")
    cp.done("research", {"k": "v"})
    assert cp.is_done("research")
    assert cp.payload("research") == {"k": "v"}
    cp.failed("script", "boom")
    assert cp.data["failed"]["script"] == "boom"
    cp.clear("research")
    assert not cp.is_done("research")
    assert cp.payload("research") == {}
    cp.clear("script")
    assert "script" not in cp.data.get("failed", {})
