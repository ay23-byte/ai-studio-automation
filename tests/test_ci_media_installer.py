"""The CI installer fails closed and is independent of apt (no network needed)."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nset -eu\n" + body + "\n", encoding="utf-8")
    path.chmod(0o755)


class MediaInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        scripts = self.root / "checkout/scripts/ci"
        scripts.mkdir(parents=True)
        shutil.copyfile(ROOT / "scripts/ci/install_media_tools.sh", scripts / "install_media_tools.sh")
        shutil.copytree(ROOT / "scripts/ci/media-tools", scripts / "media-tools",
                        ignore=shutil.ignore_patterns("node_modules"))
        self.fake = self.root / "fake-bin"
        self.fake.mkdir()
        self.media = self.root / "fake-ffmpeg"
        executable(self.media, 'echo "ffmpeg test binary"')
        executable(self.fake / "python", 'if [ "$1" = "-c" ]; then echo "$FAKE_MEDIA"; fi')
        self.npm = self.fake / "npm"
        executable(self.npm, '''
for arg in "$@"; do
  if [ "$prev" = "--prefix" ]; then dest="$arg"; break; fi
  prev="$arg"
done
mkdir -p "$dest/node_modules/@ffprobe-installer/linux-x64"
printf '#!/bin/sh\\necho "ffprobe test binary"\\n' > "$dest/node_modules/@ffprobe-installer/linux-x64/ffprobe"
'''.replace('for arg in "$@";', 'prev=""; for arg in "$@";'))
        self.env = {**os.environ, "PATH": f"{self.fake}:/usr/bin:/bin", "FAKE_MEDIA": str(self.media),
                    "RUNNER_TEMP": str(self.root / "runner"), "GITHUB_PATH": str(self.root / "path"),
                    "CI_MEDIA_FORCE_INSTALL": "1"}

    def run_installer(self):
        return subprocess.run(["bash", str(self.root / "checkout/scripts/ci/install_media_tools.sh")],
                              env=self.env, text=True, capture_output=True, timeout=20)

    def test_forced_fallback_installs_both_and_exports_path(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        installed = self.root / "runner/studio-ci-media/bin"
        self.assertTrue((installed / "ffmpeg").is_file())
        self.assertTrue((installed / "ffprobe").is_file())
        self.assertEqual((self.root / "path").read_text().strip(), str(installed))
        self.assertIn("ffmpeg test binary", result.stdout)
        self.assertIn("ffprobe test binary", result.stdout)

    def test_missing_probe_after_install_fails_instead_of_skipping_tests(self):
        executable(self.npm, "exit 0")
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)

    def test_workflow_keeps_both_complete_suites_and_smokes(self):
        workflow = (ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        self.assertIn("bash scripts/ci/install_media_tools.sh", workflow)
        self.assertIn("python -m unittest discover -s tests -v", workflow)
        self.assertIn("python -m pytest tests -q", workflow)
        self.assertIn("test_e2e_shorts_render.py", workflow)
        self.assertIn("test_cinematic_ffmpeg_render.py", workflow)
        self.assertNotIn("continue-on-error: true", workflow)


if __name__ == "__main__":
    unittest.main()
