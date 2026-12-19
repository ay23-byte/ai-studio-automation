import os
import unittest
from unittest.mock import Mock, patch
from core.voice import _chatterbox_device, VoiceProviderUnavailable


class DeviceTests(unittest.TestCase):
    def test_selection(self):
        for requested, available, expected in [
            ("auto", True, "cuda"), ("auto", False, "cpu"),
            ("cpu", True, "cpu"), ("cuda", True, "cuda")]:
            with self.subTest(requested=requested, available=available):
                torch = Mock()
                torch.cuda.is_available.return_value = available
                with patch.dict(os.environ, {"CHATTERBOX_DEVICE": requested}):
                    self.assertEqual(_chatterbox_device(torch), expected)

    def test_explicit_cuda_unavailable(self):
        torch = Mock()
        torch.cuda.is_available.return_value = False
        with patch.dict(os.environ, {"CHATTERBOX_DEVICE": "cuda"}):
            with self.assertRaises(VoiceProviderUnavailable):
                _chatterbox_device(torch)

    def test_invalid_device(self):
        with patch.dict(os.environ, {"CHATTERBOX_DEVICE": "invalid"}):
            with self.assertRaises(ValueError):
                _chatterbox_device(Mock())
