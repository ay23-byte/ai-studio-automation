import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import build_with_recovery as bwr


class BuildWithRecoveryTests(unittest.TestCase):
    def test_run_returns_exit_code_and_tail(self):
        code, tail = bwr._run([sys.executable, "-c", "print('hello-from-build')"])
        self.assertEqual(code, 0)
        self.assertIn("hello-from-build", tail)

    def test_run_times_out_and_terminates_process(self):
        with mock.patch.dict(os.environ, {"BUILD_RECOVERY_COMMAND_TIMEOUT_SECONDS": "1"}, clear=False):
            code, tail = bwr._run([sys.executable, "-c", "import time; print('started', flush=True); time.sleep(30)"])
        self.assertEqual(code, 124)
        self.assertIn("timed out", tail.lower())

    def test_run_timeout_zero_disables_timeout(self):
        with mock.patch.dict(os.environ, {"BUILD_RECOVERY_COMMAND_TIMEOUT_SECONDS": "0"}, clear=False):
            code, tail = bwr._run([sys.executable, "-c", "print('no-timeout')"])
        self.assertEqual(code, 0)
        self.assertIn("no-timeout", tail)

    def test_main_passes_through_exit_code_3(self):
        with mock.patch.object(bwr, "_run", return_value=(3, "blocked")) as run:
            code = bwr.main(["--", "python", "fake.py"])
        self.assertEqual(code, 3)
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
