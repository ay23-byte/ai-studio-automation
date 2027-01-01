import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core import kokoro_local, llm, local_evidence, production_speech, voice


class LocalModels(unittest.TestCase):
    def test_ollama_root_and_explicit_api_path(self):
        for base in ("http://localhost:11434", "http://localhost:11434/v1/"):
            with patch.dict(
                os.environ,
                {
                    "OLLAMA_BASE_URL": base,
                    "OLLAMA_MODEL": "qwen3:4b",
                    "LLM_PROVIDER_ORDER": "ollama",
                },
                clear=True,
            ):
                (config,) = llm.configured_providers()
                with patch.object(llm.requests, "post") as post:
                    post.return_value.status_code = 200
                    post.return_value.json.return_value = {
                        "choices": [{"message": {"content": '{"ok":true}'}}]
                    }
                    self.assertTrue(json.loads(llm.complete(config, "write"))["ok"])
                    self.assertEqual(
                        post.call_args.args[0],
                        "http://localhost:11434/v1/chat/completions",
                    )
                    self.assertEqual(post.call_args.kwargs["json"]["model"], "qwen3:4b")
                    self.assertNotIn("Authorization", post.call_args.kwargs["headers"])

    def test_missing_local_model_never_switches_silently(self):
        with (
            patch.object(
                llm,
                "_post_chat",
                side_effect=llm.LLMError("ollama", "model missing", 404, False),
            ),
            patch.object(llm, "_chat_models") as discover,
        ):
            with self.assertRaises(llm.LLMError):
                llm.complete({"name": "ollama", "model": "qwen3:4b"}, "write")
            discover.assert_not_called()

    def test_kokoro_missing_files_no_fallback(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"TTS_ENGINE": "kokoro"}, clear=True),
            patch.object(voice, "_synth_all_edge") as edge,
        ):
            with self.assertRaises(voice.VoiceProviderUnavailable):
                voice.synthesise("An echo is reflected sound.", tmp, "english")
            edge.assert_not_called()

    def test_strict_profile_refuses_review_voice(self):
        with (
            patch.dict(
                os.environ,
                {
                    "TTS_ENGINE": "kokoro",
                    "TTS_REQUIRE_ENGINE": "kokoro",
                    "STUDIO_PRODUCTION_NARRATION": "verified-v1",
                },
            ),
            self.assertRaisesRegex(ValueError, "qualified"),
            production_speech.production_session("english", "male", Mock()),
        ):
            self.fail("Unexpected production qualification")

    def test_voice_identity_changes_when_weights_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            model, voices = Path(tmp) / "m", Path(tmp) / "v"
            model.write_bytes(b"m")
            voices.write_bytes(b"a")
            with patch.dict(
                os.environ,
                {"KOKORO_MODEL_PATH": str(model), "KOKORO_VOICES_PATH": str(voices)},
            ):
                before = kokoro_local.fingerprint("english", "male")
                voices.write_bytes(b"b")
                self.assertNotEqual(before, kokoro_local.fingerprint("english", "male"))

    def test_hinglish(self):
        parts = kokoro_local.parts("ध्वनि sound waves बनाती है।", "hinglish")
        self.assertEqual([p[1] for p in parts], ["hi", "en-us", "hi"])

    def test_review_default_off_and_failure_invalidates_old_report(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {}, clear=True),
        ):
            self.assertIsNone(local_evidence.inspect("no-file", tmp, []))
            report = Path(tmp) / "local_model_review.json"
            report.write_text("{}")
            os.environ["STUDIO_REVIEW_MODELS"] = "unknown"
            with self.assertRaises(ValueError):
                local_evidence.inspect("no-file", tmp, [])
            self.assertFalse(report.exists())

    def test_ranking_does_not_cross_source_boundaries(self):
        import numpy as np

        model = Mock()
        model.encode.side_effect = [
            np.array([1, 0]),
            np.array([[0, 1], [1, 0]]),
            np.array([[1, 0]]),
        ]
        lib = Mock()
        lib.SentenceTransformer.return_value = model
        packet = [
            {"url": "a", "passages": ["two", "one"]},
            {"url": "b", "passages": ["three"]},
        ]
        with (
            patch.dict("sys.modules", {"sentence_transformers": lib}),
            patch.dict(os.environ, {"STUDIO_SENTENCE_MODEL": "local-model"}),
        ):
            local_evidence.rank_packet(packet, "topic")
        self.assertEqual(
            packet,
            [
                {"url": "a", "passages": ["one", "two"]},
                {"url": "b", "passages": ["three"]},
            ],
        )

    def test_engine_conflict(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {"TTS_ENGINE": "kokoro", "TTS_REQUIRE_ENGINE": "edge"},
                clear=True,
            ),
            self.assertRaisesRegex(voice.VoiceProviderUnavailable, "conflicts"),
        ):
            voice.synthesise("An echo is reflected sound.", tmp, "english")

    def test_ocr_uses_local_directories(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"STUDIO_OCR_DET": tmp, "STUDIO_OCR_REC": tmp}),
        ):
            paddle = Mock()
            paddle.PaddleOCR.return_value.predict.return_value = [
                {"rec_texts": ["Echo"]}
            ]
            with (
                patch.dict("sys.modules", {"paddleocr": paddle}),
                patch.object(
                    local_evidence.subprocess,
                    "run",
                    side_effect=lambda args, **kw: Path(args[-1]).touch(),
                ),
            ):
                rows = local_evidence._frames(
                    "video.mp4", [(1, 2, "Echo")], Path(tmp), {"ocr"}
                )
            self.assertEqual(rows, [{"scene": 1, "time": 2, "visible_text": ["Echo"]}])
            self.assertEqual(paddle.PaddleOCR.call_args.kwargs["device"], "cpu")

    def test_alignment_rejects_missing_word_times(self):
        import wave

        import numpy  # noqa: F401 - load outside the temporary sys.modules patch

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {"STUDIO_WHISPERX_ALIGN_MODEL": tmp, "STUDIO_WHISPERX_LANGUAGE": "hi"},
            ),
        ):
            root = Path(tmp)
            (root / "voice_timings.json").write_text(json.dumps([[0, 1, "ध्वनि"]]))
            with wave.open(str(root / "voice.wav"), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", ""))
                f.writeframes(bytes(32000))
            wx = Mock()
            wx.load_align_model.return_value = (Mock(), {})
            wx.align.return_value = {"word_segments": [{"word": "ध्वनि"}]}
            with (
                patch.dict("sys.modules", {"torch": Mock(), "whisperx": wx}),
                self.assertRaisesRegex(ValueError, "Incomplete"),
            ):
                local_evidence._speech(root / "voice.wav", root, {"whisperx"})
