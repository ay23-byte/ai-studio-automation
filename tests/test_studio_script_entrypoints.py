"""Exercise path invocation without PYTHONPATH or a checkout working directory."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ScriptEntrypoints(unittest.TestCase):
    def test_isolated_scripts(self):
        source = Path(__file__).resolve().parents[1] / "scripts"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = {"shorts": [{"id": str(i), "retention": [1.] + [.8]*10} for i in range(3)]}
            (root / "data.json").write_text(json.dumps(data), encoding="utf-8")
            subprocess.run([sys.executable, "-I", str(source / "import_retention.py"),
                            "data.json", "--output", "profile.json"],
                           check=True, cwd=root, timeout=30)
            profile = json.loads((root / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual(profile["shorts"]["median_drop"][0], .2)
            # Load the script by path and exercise the lazy import against a
            # deliberately absent report. Never inspect a real build here.
            subprocess.run([sys.executable, "-I", "-c", """
from pathlib import Path
import runpy, sys
check = runpy.run_path(sys.argv[1])["check_video"]
try:
    check(Path.cwd())
except FileNotFoundError as error:
    assert Path(error.filename).name == "run_report.json"
else:
    raise AssertionError("A missing report must block acceptance")
""", str(source / "documentary_series.py")], check=True, cwd=root, timeout=30)
