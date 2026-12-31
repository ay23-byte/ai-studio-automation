import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from core import edge_checkpoint as cache, voice


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, STUDIO_STRICT_NARRATION_QA="1", STUDIO_EDGE_CACHE=tmp.name)
        env.start()
        self.addCleanup(env.stop)

    def test_corruption_is_a_miss_and_options_isolate_records(self):
        args = ["hindi", "voice", "एक", "-4%", "+0Hz"]
        key = cache.location(*args)
        wav = self.root / "speech.wav"
        wav.write_bytes(b"x" * 300)
        cache.save(key, wav, hashlib.sha256(wav.read_bytes()).hexdigest())
        wav.unlink()
        self.assertTrue(cache.restore(key, wav))
        for i in range(len(args)):
            changed = args.copy()
            changed[i] += "2"
            self.assertNotEqual(key, cache.location(*changed))
        key.write_bytes(key.read_bytes()[:-1])
        self.assertFalse(cache.restore(key, wav))
        with patch.dict(os.environ, STUDIO_STRICT_NARRATION_QA="0"):
            self.assertIsNone(cache.location(*args))

    def test_resume_screened_audio_without_provider_request(self):
        sentence = "यह एक परीक्षण है।"
        wav = self.root / "audio.wav"
        wav.write_bytes(b"1" * 200)
        key = cache.location("hindi", "voice", sentence, *voice._prosody(0, 1, sentence))
        cache.save(key, wav, hashlib.sha256(wav.read_bytes()).hexdigest())
        with patch.object(voice, "_edge_module"), patch.object(voice, "_LAST_EDGE_VOICE"), \
             patch.object(voice, "_LAST_EDGE_FAILURES"), patch.object(voice, "_synth_edge") as provider, \
             patch.object(voice, "_edge_voice_candidates", return_value=["voice"]), \
             patch.object(voice, "_screen_narration_audio") as screen:
            result = voice._synth_all_edge([sentence], "hindi", "male", self.root)
            screen.assert_called_once()
            provider.assert_not_called()
            self.assertEqual(result[0].read_bytes(), wav.read_bytes())
