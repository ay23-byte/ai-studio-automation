import os
import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import asset_studio, config, db, projects, script_engine, script_studio, voice, workspace


def image_fixture(_request, output):
    Image.new("RGB", (240, 300), "#304069").save(output / "asset.png")
    return {"filename": "asset.png", "provider": "Openverse", "licence": "CC BY",
            "page_url": "https://example.org/item", "internal": "/server/providerfile"}


class AssetStudioTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(db, "DB_PATH", self.root / "studio.sqlite"))
        self.enterContext(patch.object(config, "BUILD_DIR", self.root / "build"))
        db.init_db()
        self.project = projects.create_project("Physics video", "Quantum", "shorts", "english")

    def test_provenance_and_playable_asset_persist_and_are_project_scoped(self):
        with patch.object(asset_studio, "_invoke", side_effect=image_fixture):
            asset_id = asset_studio.create_asset(self.project, "openverse", "Quantum physics laboratory")
        asset = asset_studio.get_asset(self.project, asset_id)
        self.assertEqual(len(asset["media"]["sha256"]), 64)
        self.assertEqual(asset["media"]["provider"], "Openverse")
        self.assertEqual(asset["media"]["licence"], "CC BY")
        self.assertEqual(asset["media"]["page_url"], "https://example.org/item")
        self.assertNotIn("internal", asset["media"])
        with Image.open(asset_studio.asset_path(self.project, asset_id)) as file:
            self.assertEqual(file.size, (240, 300))
        other = projects.create_project("Other project", "New topic", "shorts", "english")
        with self.assertRaises(projects.ProjectNotFound):
            asset_studio.asset_path(other, asset_id)

    def test_asset_can_link_to_a_scene_in_the_owning_script_revision(self):
        plan = workspace.propose(self.project, "Explain a science concept.")
        workspace.approve(self.project, plan)
        with patch.object(script_engine, "generate_shorts_script",
                          return_value={"title": "Short", "scenes": [{"say": "One scene."}]}):
            workspace.run(self.project, plan)
        version = script_studio.import_plan(self.project, plan)
        with patch.object(asset_studio, "_invoke", side_effect=image_fixture) as invoke:
            other = projects.create_project("Other project", "New topic", "shorts", "english")
            with self.assertRaises(projects.ProjectNotFound):
                asset_studio.create_asset(other, "openverse", "Laboratory", revision_id=version, unit_index=0)
            with self.assertRaisesRegex(ValueError, "storyboard entry"):
                asset_studio.create_asset(self.project, "openverse", "Laboratory", revision_id=version, unit_index=1)
            invoke.assert_not_called()
            asset_id = asset_studio.create_asset(self.project, "openverse", "Laboratory", revision_id=version, unit_index=0)
        asset = asset_studio.get_asset(self.project, asset_id)
        self.assertEqual((asset["revision_id"], asset["unit_index"]), (version, 0))

    def test_failed_request_and_traversal_output_never_expose_media(self):
        with patch.object(asset_studio, "_invoke", return_value={"filename": "../asset.png"}):
            with self.assertRaisesRegex(RuntimeError, "usable asset"):
                asset_studio.create_asset(self.project, "openverse", "Laboratory")
        failed, = asset_studio.list_assets(self.project)
        self.assertEqual(failed["status"], "failed")
        with self.assertRaises(ValueError):
            asset_studio.asset_path(self.project, failed["id"])

    def test_neural_worker_refuses_fallback_audio_and_keeps_speed_local(self):
        with (patch.dict(os.environ, {"TTS_ENGINE": "edge", "TTS_REQUIRE_ENGINE": "edge",
                                     "NVIDIA_TTS_ENABLED": "0"}),
              patch.object(voice, "_synth_all_edge", side_effect=RuntimeError("provider offline")),
              patch.object(voice, "_synth_all_espeak") as fallback):
            with self.assertRaises(voice.VoiceProviderUnavailable):
                voice.synthesise("A sample sentence.", self.root)
            fallback.assert_not_called()
        with patch.object(asset_studio.subprocess, "run") as worker:
            (self.root / "result.json").write_text('{"filename":"voice.wav"}', encoding="utf-8")
            asset_studio._invoke({"provider": "edge", "speed": 0.9}, self.root)
        self.assertEqual(worker.call_args.kwargs["env"]["TTS_RATE"], "-10%")
        self.assertEqual(worker.call_args.kwargs["env"]["NVIDIA_TTS_ENABLED"], "0")

    def test_waveform_is_measured_from_a_real_wav(self):
        path = self.root / "voice.wav"
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 8000, 8000, "NONE", ""))
            audio.writeframes(struct.pack("<8000h", *([16384, -16384] * 4000)))
        result = asset_studio._inspect("audio", path)
        self.assertEqual(result["duration_seconds"], 1)
        self.assertEqual(result["waveform"], [0.5] * 160)

    def test_audition_pronunciation_is_validated_and_persisted(self):
        entry = "GPS = जी पी एस\nHamirpur = हमीरपुर"
        overrides = {"GPS": "जी पी एस", "Hamirpur": "हमीरपुर"}
        with self.assertRaisesRegex(ValueError, "only apply"):
            asset_studio.create_asset(self.project, "openverse", "GPS", pronunciation=entry)
        for invalid in ("GPS", "GPS =", "GPS = जी\ngps = पी", "GPS = \x00"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                asset_studio.parse_pronunciation(invalid)

        def audition(request, output):
            self.assertEqual(request["pronunciation"], overrides)
            self.assertEqual(request["prompt"], "How GPS works")
            with wave.open(str(output / "voice.wav"), "wb") as wav:
                wav.setparams((1, 2, 8000, 8000, "NONE", ""))
                wav.writeframes(struct.pack("<8000h", *([2500, -2500] * 4000)))
            return {"filename": "voice.wav", "provider": "edge", "voice": "fixture"}

        with (patch.object(asset_studio, "availability", return_value={"edge": True}),
              patch.object(asset_studio, "_invoke", side_effect=audition)):
            saved = asset_studio.create_asset(self.project, "edge", "How GPS works", pronunciation=entry)
        self.assertEqual(asset_studio.get_asset(self.project, saved)["media"]["pronunciation"], overrides)

        with (patch.dict(os.environ, {"TTS_PRONUNCIATION_MAP": '{"gps":"base","API":"keep"}'}),
              patch.object(asset_studio.subprocess, "run") as worker):
            (self.root / "result.json").write_text('{}', encoding="utf-8")
            asset_studio._invoke({"provider": "edge", "speed": 1.0, "pronunciation": overrides}, self.root)
            child = worker.call_args.kwargs["env"]
            self.assertEqual(json.loads(child["TTS_PRONUNCIATION_MAP"]), {"API": "keep", **overrides})
            self.assertEqual(json.loads(os.environ["TTS_PRONUNCIATION_MAP"])["gps"], "base")

    def test_streamlit_creates_and_lists_asset(self):
        from streamlit.testing.v1 import AppTest

        page = Path(__file__).resolve().parents[1] / "pages" / "7_Asset_Studio.py"
        app = AppTest.from_file(str(page)).run()
        next(field for field in app.text_area if field.label == "Visual description").set_value("Laboratory")
        with patch.object(asset_studio, "_invoke", side_effect=image_fixture):
            next(button for button in app.button if button.label == "Request asset").click().run()
        self.assertFalse(app.exception)
        asset, = asset_studio.list_assets(self.project)
        self.assertEqual(asset["status"], "completed")


class AssetStudioLocalVideoFallbackTests(unittest.TestCase):
    def test_openvino_worker_fails_closed_when_local_generation_returns_false(self):
        """The local LTX provider must fail closed (never fall back to paid or stock)."""
        import os
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            with patch("core.openvino_video.generate_ltx_video", return_value=False), \
                    patch.dict(os.environ, {"OPENVINO_LTX_MODEL_DIR": "/nonexistent/model"}):
                with self.assertRaises(RuntimeError):
                    asset_studio._worker(
                        {"provider": "openvino", "prompt": "A cinematic laboratory scene",
                         "aspect_ratio": "9:16", "language": "english", "gender": "female"},
                        Path(tmp) / "asset.mp4")
            self.assertFalse((Path(tmp) / "asset.mp4").exists())
