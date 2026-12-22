"""Test actual isolated worker IPC without downloading a model or passing QA."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.narration_qwen_asr import Decoder, QWEN_REVISION


class QwenWorkerTests(unittest.TestCase):
    def test_real_worker_ipc_is_local_and_unprompted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            model=root/QWEN_REVISION
            model.mkdir()
            fake=root/"deps"
            fake.mkdir()
            # Exercise the real subprocess and JSONL protocol. These stub
            # model dependencies never supply live acceptance evidence.
            (fake/"torch.py").write_text(
                "bfloat16='bf16'\ndef set_num_threads(n): pass\ndef set_num_interop_threads(n): pass\n")
            (fake/"qwen_asr.py").write_text("""
import os
from pathlib import Path
from types import SimpleNamespace
class Qwen3ASRModel:
    @classmethod
    def from_pretrained(cls, path, **kwargs):
        assert os.environ['HF_HUB_OFFLINE'] == '1'
        assert os.environ['TRANSFORMERS_OFFLINE'] == '1'
        assert kwargs['device_map'] == 'cpu'
        print('model log belongs on stderr')
        return cls()
    def transcribe(self, *, audio, language):
        assert language in (None,'Hindi','English')
        print('inference log belongs on stderr')
        return [SimpleNamespace(text=Path(audio).read_text(),language=language or 'auto')]
""", encoding="utf-8")
            path1=root/"a.wav"
            path2=root/"b.wav"
            path1.write_text("सके",encoding="utf-8")
            path2.write_text("सकें",encoding="utf-8")
            with patch.dict(os.environ,{"PYTHONPATH":str(fake)}):
                decoder=Decoder(sys.executable,model)
                try:
                    pid=decoder.proc.pid
                    self.assertEqual(decoder.transcribe(path1),("सके","auto"))
                    self.assertEqual(decoder.transcribe(path2),("सकें","auto"))
                    # Per-request language routing on the same worker (no respawn).
                    self.assertEqual(decoder.transcribe(path1,language="English"),("सके","English"))
                    self.assertEqual(decoder.proc.pid,pid)
                    with self.assertRaisesRegex(ValueError,"Unsupported Qwen decoder language"):
                        decoder.transcribe(path1,language="French")
                finally:
                    decoder.close()
                self.assertIsNotNone(decoder.proc.poll())
                # Separate fixed Hindi mode, never an expected reference prompt.
                hindi=Decoder(sys.executable,model,language="Hindi")
                try:
                    self.assertEqual(hindi.transcribe(path1),("सके","Hindi"))
                finally:
                    hindi.close()

    def test_unpinned_model_is_rejected_before_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,"Pinned local"):
                Decoder(sys.executable,tmp)

if __name__=="__main__":
    unittest.main()
