import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import pipeline


class VisualProviderRecoveryTests(unittest.TestCase):
    def test_provider_recovers_after_circuit_opens(self):
        state = {"ai_video_failed": True, "image_failures": 0, "image_failure_limit": 1}
        scene = {"say": "A test scene", "keywords": ["test"]}
        scenes = [scene] * 5
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict("os.environ", {"SHORTS_IMAGE_GENERATION_RETRIES": "0"}), \
                patch.object(pipeline, "fetch_clip", return_value=False), \
                patch.object(pipeline, "generate_image", side_effect=[False, True, True]) as image, \
                patch.object(pipeline, "_fallback_card", return_value=True), \
                patch.object(pipeline, "record_repair"):
            results = [pipeline._short_scene_visual(i, scene, scenes, {}, Path(tmp), set(), state)
                       for i in range(5)]
        self.assertEqual([r["provider"] for r in results],
                         ["fallback_card", "fallback_card", "fallback_card", "image", "image"])
        self.assertEqual(image.call_count, 3)
        self.assertEqual(state["image_failures"], 0)
