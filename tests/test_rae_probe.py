"""Reverse API Engineer probe: optional, never a production dependency."""
import pathlib
import re
import stat
import tempfile
import unittest

from core import rae_probe

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _fake_binary(body: str) -> str:
    tmp = tempfile.TemporaryDirectory()
    path = pathlib.Path(tmp.name) / "reverse-api-engineer"
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return tmp, str(path)


class ProbeTests(unittest.TestCase):
    def test_missing_tool_is_reported_not_raised(self):
        result = rae_probe.probe({"RAE_BIN": "/nonexistent/reverse-api-engineer", "PATH": ""})
        self.assertEqual(result["status"], "broken")
        result = rae_probe.probe({"PATH": ""})
        self.assertEqual(result["status"], "not_installed")
        self.assertFalse(result["production_dependency"])

    def test_pinned_version_is_ready(self):
        tmp, binary = _fake_binary('case "$1" in --version) echo "reverse-api-engineer, version 0.19.0";; '
                                   '--json-schema-version) echo 1;; *) exit 2;; esac')
        self.addCleanup(tmp.cleanup)
        result = rae_probe.probe({"RAE_BIN": binary})
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["installed_version"], "0.19.0")

    def test_other_version_is_a_mismatch(self):
        tmp, binary = _fake_binary('case "$1" in --version) echo "reverse-api-engineer, version 0.20.0";; '
                                   '--json-schema-version) echo 1;; *) exit 2;; esac')
        self.addCleanup(tmp.cleanup)
        self.assertEqual(rae_probe.probe({"RAE_BIN": binary})["status"], "version_mismatch")

    def test_failing_binary_is_broken(self):
        tmp, binary = _fake_binary("exit 3")
        self.addCleanup(tmp.cleanup)
        self.assertEqual(rae_probe.probe({"RAE_BIN": binary})["status"], "broken")

    def test_probe_runs_only_version_flags(self):
        source = (ROOT / "core" / "rae_probe.py").read_text(encoding="utf-8")
        self.assertEqual(sorted(set(re.findall(r'"(--[a-z-]+)"', source))), ["--json-schema-version", "--version"])


class IsolationTests(unittest.TestCase):
    def test_no_production_module_imports_reverse_api(self):
        offenders = []
        for folder in ("core", "src", "scripts"):
            for path in (ROOT / folder).rglob("*.py"):
                if path.name == "rae_probe.py":
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"^\s*(from|import)\s+reverse_api", text, re.M) or "reverse-api-engineer" in text:
                    offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [], "production code must not depend on Reverse API Engineer")

    def test_requirements_do_not_pin_reverse_api(self):
        for name in ("requirements.txt", "requirements-ci.txt", "requirements-api.txt", "requirements-dev.txt"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("reverse-api-engineer", text.lower(), name)


if __name__ == "__main__":
    unittest.main()
