"""V2 renderer -> shared review -> CLI private-release integration.

FFmpeg/FFprobe and the v2 Editor are real. The one-second tone, manually supplied
QA verdict, human decisions and YouTube adapter are TEST FIXTURES, not evidence
of human narration, production quality, an actual review or a real upload.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core import review_contract as contract
from core.uploader import description_with_marker
from src.production_v2 import cli
from src.production_v2.artifacts import ArtifactStore, sha256_file
from src.production_v2.config import V2Config
from src.production_v2.editor import Editor
from src.production_v2.licenses import AssetRecord
from src.production_v2.models import (Claim, NarrationSegment, QualityReport, ResearchDossier,
                                      Scene, Script, Source, VisualSpec)
from src.production_v2.narration import _write_tone
from src.production_v2.review import CHECKS, create_review_package
from src.production_v2.subtitles import build_ass, build_subtitles
from src.production_v2.visuals import VisualAsset
from tests.review_package_fixture import approve, have_ffmpeg


class MemoryYouTube:
    """Offline adapter; records exactly what the real CLI would ask to upload."""
    def __init__(self):
        self.calls = []
        self.snapshot = {}
        self.privacy = "public"  # emulate a bad first read-back, not a real upload

    def verify_channel(self):
        return {"verified": True, "id": "TEST-CHANNEL", "handle": "@engineeringphysics-n5g"}

    def find_private_video_by_marker(self, marker):
        return None

    def upload(self, video, title, description, tags, **kwargs):
        self.calls.append({"bytes": Path(video).read_bytes(), "title": title, "description": description,
                           "tags": tags, **kwargs})
        self.snapshot = {"found": True, "privacy_status": "private", "publish_at": None,
                         "upload_status": "processed", "channel_id": "TEST-CHANNEL",
                         "metadata": {"title": title,
                                      "description": description_with_marker(description, kwargs["marker"]),
                                      "tags": tags, "categoryId": kwargs["category_id"]},
                         "contains_synthetic": kwargs["contains_synthetic"]}
        return "TEST-VIDEO"

    def reconcile_existing(self, video, title, description, tags, *, marker, category_id,
                           contains_synthetic, expected_sha256, expected_existing_id):
        assert sha256_file(video) == expected_sha256
        assert expected_existing_id == "TEST-VIDEO"
        return expected_existing_id

    def get_video_release_snapshot(self, video_id):
        assert video_id == "TEST-VIDEO"
        return {**self.snapshot, "privacy_status": self.privacy}


@unittest.skipUnless(have_ffmpeg(), "FFmpeg and FFprobe are required")
class V2RealReviewIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        self.config = V2Config.from_env({"PV2_OUTPUT_DIR": str(self.output), "PV2_UPLOAD": "1"})
        self.store = ArtifactStore(self.output, "integration-run")
        self.run = self.store.root
        scene = Scene("scene_1", "A demonstration sentence.", VisualSpec("A conceptual graphic", duration=1.0))
        script = Script("physics_short", "Exact reviewed title", "A question?", "A hook", [scene], "Takeaway")
        dossier = ResearchDossier("Test topic", "physics_short", "Test thesis", demo_mode=False,
            sources=[Source("S1", "Example source", "Example", "https://example.org/source", "2026-01-01",
                            reliability="primary")],
            claims=[Claim("C1", "A test claim.", status="established", source_ids=["S1"], evidence="Excerpt")])
        image = self.store.path("visual_scene_1.png")
        Image.new("RGB", (180, 320), (40, 80, 120)).save(image)
        record = AssetRecord("visual_1", "generated-locally://test", "test graphic renderer", "project graphic",
                             sha256=sha256_file(image), used_in=scene.id, synthetic=True)
        visual = VisualAsset(scene.id, image, "diagram", scene.visual.description, record)
        audio = self.store.path("fixture.wav")
        _write_tone(audio, 1.0, 440)  # deliberately not speech
        segment = NarrationSegment(scene.id, scene.narration, 0.0, 1.0, str(audio), "test fixture")
        self.store.path("subs.srt").write_text(build_subtitles([segment], self.config), encoding="utf-8")
        self.store.path("subs.ass").write_text(build_ass([segment], self.config), encoding="utf-8")
        rendered = Editor().render(scenes=[scene], assets=[visual], segments=[segment], mixed_audio=audio,
                                   subtitles=self.store.path("subs.srt"), store=self.store, config=self.config,
                                   content_type="physics_short")
        self.assertTrue(Path(rendered["video"]).is_file())
        probe = contract.probe_video(rendered["video"])
        self.assertEqual((probe["width"], probe["height"], probe["video_codec"], probe["audio_codec"]),
                         (1080, 1920, "h264", "aac"))
        self.assertTrue(contract.decode_check(rendered["video"], probe["duration_seconds"])["decoded"])
        quality = QualityReport(**{name: "PASS" for name in QualityReport.FIELD_NAMES},
                                evidence={"checks": {name: "PASS" for name in CHECKS}})
        self.metadata = {"title": "Exact reviewed title", "description": "Line one.\n\nLine two.  ",
                         "tags": ["test", "physics"], "category_id": "27", "contains_synthetic": True}
        self.package = Path(create_review_package(self.run, content_type="physics_short", script=script,
                            dossier=dossier, visuals=[visual], quality=quality, metadata=self.metadata,
                            narrator="fixture-voice")["package_dir"])
        self.decisions = self.output / "decisions.json"
        self.decisions.write_text(json.dumps(approve(self.package)), encoding="utf-8")
        self.env = {"PV2_OUTPUT_DIR": str(self.output), "PV2_UPLOAD": "1", "PV2_DEMO_MODE": "0"}
        self.youtube = MemoryYouTube()

    def invoke(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, self.env), \
             patch("src.production_v2.publishing.ExistingUploaderAdapter", return_value=self.youtube), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["release-private", str(self.run), "--decisions", str(self.decisions), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_real_media_cli_refusal_tamper_readback_and_recovery(self):
        manifest = contract.read_manifest(self.package)
        self.assertEqual(manifest["publish"], self.metadata)
        self.assertEqual(manifest["scenes"][0]["assets"][0]["provenance"]["origin"], "project_graphic")
        self.assertEqual(json.loads((self.package / "qa" / "technical.json").read_text())["status"], "PASS")
        self.assertTrue(list((self.package / "preview" / "frames").glob("*.jpg")))
        self.assertEqual(json.loads((self.package / "package_summary.json").read_text())["status"], "REVIEW_REQUIRED")

        # Exercise the actual module entry point: absent confirmation must not
        # record decisions, create a ledger or contact any provider.
        env = {**os.environ, **self.env}
        result = subprocess.run([sys.executable, "-m", "src.production_v2.cli", "release-private", str(self.run),
                                 "--decisions", str(self.decisions)], env=env, capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("--confirm-private-upload", result.stderr)
        self.assertFalse((self.package / contract.DECISIONS_NAME).exists())
        self.assertFalse((self.output / "publish_ledger.json").exists())

        good_decisions = self.decisions.read_text()
        self.decisions.write_text((self.package / contract.TEMPLATE_NAME).read_text())
        code, _, err = self.invoke("--confirm-private-upload")
        self.assertEqual(code, 2)
        self.assertIn("do not authorise", err)
        self.assertFalse((self.package / contract.DECISIONS_NAME).exists())
        self.decisions.write_text(good_decisions)

        # A modified caption cannot be approved even if all checkboxes are set.
        caption = self.package / "captions.ass"
        original_caption = caption.read_bytes()
        caption.write_bytes(original_caption + b"tampered")
        code, _, err = self.invoke("--confirm-private-upload")
        self.assertEqual(code, 2)
        self.assertIn("captions file changed", err)
        self.assertEqual(self.youtube.calls, [])
        caption.write_bytes(original_caption)

        # The fake remote first reports a bad privacy state. The ID is retained;
        # a second run verifies that same ID and must not insert again.
        code, out, _ = self.invoke("--confirm-private-upload")
        self.assertEqual(code, 1, out)
        self.assertEqual(json.loads(out)["state"], "UPLOAD_FAILED")
        self.assertEqual(len(self.youtube.calls), 1)
        call = self.youtube.calls[0]
        self.assertEqual(call["bytes"], (self.package / "video.mp4").read_bytes())
        self.assertEqual(call["title"], self.metadata["title"])
        self.assertTrue(call["description"].startswith(self.metadata["description"]))
        self.assertEqual(call["tags"], self.metadata["tags"])
        self.assertIs(call["contains_synthetic"], True)
        self.assertEqual(call["privacy_status"], "private")
        self.assertTrue(call["disable_scheduling"])
        self.youtube.privacy = "private"
        code, out, _ = self.invoke("--confirm-private-upload")
        self.assertEqual(code, 0, out)
        result = json.loads(out)
        self.assertEqual(result["state"], "UPLOADED_PRIVATE")
        self.assertTrue(result["reused_existing_upload"])
        self.assertEqual(result["video_id"], "TEST-VIDEO")
        self.assertEqual(len(self.youtube.calls), 1)

        # A later remote disclosure change is a failed read-back, not success.
        self.youtube.snapshot["contains_synthetic"] = False
        code, out, _ = self.invoke("--confirm-private-upload")
        self.assertEqual(code, 1, out)
        self.assertIn("disclosure", json.loads(out)["error"])
        self.assertEqual(len(self.youtube.calls), 1)
        self.youtube.snapshot["contains_synthetic"] = True

        # The original run file must still match the reviewed package file.
        with (self.run / "final.mp4").open("ab") as handle:
            handle.write(b"changed")
        code, out, _ = self.invoke("--confirm-private-upload")
        self.assertEqual(code, 1, out)
        self.assertEqual(json.loads(out)["state"], "REVIEW_REQUIRED")
        self.assertEqual(len(self.youtube.calls), 1)


if __name__ == "__main__":
    unittest.main()
