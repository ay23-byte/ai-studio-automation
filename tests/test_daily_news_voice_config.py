import unittest
from pathlib import Path


class DailyNewsVoiceConfigurationTests(unittest.TestCase):
    def test_daily_news_requires_chatterbox_multilingual(self):
        workflow = Path(".github/workflows/daily-news-auto-short.yml").read_text(encoding="utf-8")
        self.assertIn("Install Chatterbox multilingual for Hinglish narration", workflow)
        self.assertIn('TTS_ENGINE: "chatterbox"', workflow)
        self.assertIn('TTS_REQUIRE_ENGINE: "chatterbox"', workflow)
        self.assertIn('ALLOW_CHATTERBOX_ON_CI: "true"', workflow)
        self.assertIn('NVIDIA_TTS_ENABLED: "0"', workflow)
        self.assertNotIn('TTS_ENGINE: "edge"', workflow)

    def test_all_three_pipelines_block_nvidia_tts_override(self):
        for path in (
            ".github/workflows/daily-news-auto-short.yml",
            ".github/workflows/make_shorts.yml",
            ".github/workflows/make_longform.yml",
        ):
            workflow = Path(path).read_text(encoding="utf-8")
            self.assertIn('NVIDIA_TTS_ENABLED: "0"', workflow)

    def test_each_production_pipeline_has_its_own_delivery_profile(self):
        expected = {
            ".github/workflows/make_shorts.yml": ('TTS_DELIVERY_PROFILE: "general_shorts"', 'CHATTERBOX_PLAYBACK_SPEED: "1.00"'),
            ".github/workflows/daily-news-auto-short.yml": ('TTS_DELIVERY_PROFILE: "daily_news"', 'CHATTERBOX_PLAYBACK_SPEED: "1.00"'),
            ".github/workflows/make_longform.yml": ('TTS_DELIVERY_PROFILE: "longform_documentary"', 'CHATTERBOX_PLAYBACK_SPEED: "0.90"'),
        }
        for path, markers in expected.items():
            workflow = Path(path).read_text(encoding="utf-8")
            for marker in markers:
                self.assertIn(marker, workflow, f"{marker} missing from {path}")
            if path.endswith("daily-news-auto-short.yml"):
                self.assertIn('TTS_PAUSE_SCALE: "0.90"', workflow)
                self.assertEqual(workflow.count("TTS_PAUSE_SCALE:"), 1)
            self.assertIn('TTS_ENGINE: "chatterbox"', workflow)
            self.assertIn('TTS_REQUIRE_ENGINE: "chatterbox"', workflow)
        shorts = Path(".github/workflows/make_shorts.yml").read_text(encoding="utf-8")
        self.assertIn("CHATTERBOX_REFERENCE_REPO", shorts)
        self.assertIn("CHATTERBOX_REFERENCE_TOKEN", shorts)
        self.assertIn("CHATTERBOX_REFERENCE_AUDIO_PATH", shorts)
        self.assertIn('CHATTERBOX_PLAYBACK_SPEED: "1.00"', shorts)


if __name__ == "__main__":
    unittest.main()
