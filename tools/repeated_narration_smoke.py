"""PN-015: three ordered fresh live smoke processes; no production certification."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

LANGUAGES = ("english", "hindi", "hinglish")
REPEATS = (1, 2, 3)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path, payload):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False, allow_nan=False)


def _digest(path):
    if not path.is_file() or path.stat().st_size <= 44:
        raise ValueError(f"Missing or empty audio: {path.name}")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _escape(value):
    return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")[:400]


def annotate_repeat_failure(index, row):
    """Surface why a repeat did not reach PASS where an API consumer can read it.

    tools.live_narration_smoke already annotates which QA gate failed per language; this
    covers the failure modes that belong to the repeat harness itself -- a non-zero live
    subprocess, missing artifacts, a duplicate seeded programme across repeats, or an
    evidence hash mismatch -- none of which reach the per-language annotations.
    """
    if row.get("status") == "PASS":
        return False
    detail = row.get("error") or f"returncode={row.get('returncode')}"
    print(f"::error title=PN-015 repeat {index}::{_escape(f'repeat {index}: {detail}')}", flush=True)
    return True


def verify_repeat(folder, index):
    """Reject missing, mismatched or incomplete artifacts even on a zero exit code."""
    summary = _read(folder / "summary.json")
    if (summary.get("scope") != "live_short_smoke_not_full_acceptance"
            or summary.get("repeat_index") != index
            or summary.get("passed") != len(LANGUAGES)
            or summary.get("production_certified") is not False
            or summary.get("video_sync_verified") is not False
            or "provisioning_error" in summary
            or set(summary.get("cases", {})) != set(LANGUAGES)):
        raise ValueError("Incomplete or inconsistent smoke summary")
    hashes = {}
    for language in LANGUAGES:
        case = summary["cases"][language]
        if (_read(folder / language / "report.json") != case
                or case.get("status") != "SMOKE_PASS"
                or case.get("final_lexical", {}).get("status") != "PASS"
                or case.get("speaker", {}).get("status") != "MATCH"
                or case.get("mastering", {}).get("status") != "TECHNICAL_PASS"):
            raise ValueError(f"{language}: required QA gate did not pass")
        attempt = case["programme_attempts"][-1]["attempt"]
        if type(attempt) is not int or not 0 <= attempt <= 3:
            raise ValueError(f"{language}: invalid programme attempt")
        programme = folder / language / f"programme-{attempt}"
        voice_hash = _digest(programme / "voice.wav")
        master_hash = _digest(programme / "master" / "master.wav")
        mastering = case["mastering"]
        if (voice_hash != case.get("audio_sha256")
                or case["programme_attempts"][-1].get("audio_sha256") != voice_hash
                or mastering.get("input_sha256") != [voice_hash]
                or mastering.get("output_sha256") != master_hash
                or _read(programme / "master" / "mastering_report.json") != mastering):
            raise ValueError(f"{language}: audio or mastering evidence hash mismatch")
        hashes[language] = voice_hash
    return hashes


def run_repeats(workspace, *, runner=subprocess.run, timeout_seconds=3900):
    workspace = Path(workspace).resolve()
    staging = workspace / "live-smoke-results"
    root = workspace / "repeated-smoke-results"
    if staging.exists():
        raise FileExistsError("Stale smoke evidence; refusing to reuse it")
    root.mkdir(exist_ok=False)
    aggregate = {
        "task": "PN-015",
        "scope": "three_consecutive_live_short_smoke_runs",
        "production_certified": False,
        "video_sync_verified": False,
        "hindi_policy": "Fresh requests to fixed Hindi provider; no client RNG seed.",
        "runs": [],
    }
    seen = {language: set() for language in ("english", "hinglish")}
    for index in REPEATS:
        destination = root / f"repeat-{index}"
        row = {"repeat_index": index, "status": "FAIL", "passed_cases": 0}
        started = time.monotonic()
        try:
            env = dict(os.environ, STUDIO_SMOKE_REPEAT_INDEX=str(index))
            print(f"PN-015: starting live repeat {index}/3", flush=True)
            result = runner([sys.executable, "-m", "tools.live_narration_smoke"],
                            cwd=workspace, env=env, timeout=timeout_seconds, check=False)
            row["returncode"] = result.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"[:500]
        # Preserve diagnostics even for a failed or timed-out process.
        if staging.exists():
            staging.rename(destination)
        else:
            destination.mkdir()
        try:
            if row.get("returncode") != 0:
                raise ValueError("Live subprocess did not exit successfully")
            hashes = verify_repeat(destination, index)
            for language in seen:
                if hashes[language] in seen[language]:
                    raise ValueError(f"{language}: duplicate seeded programme across repeats")
            for language in seen:
                seen[language].add(hashes[language])
            row.update(status="PASS", passed_cases=len(LANGUAGES), audio_sha256=hashes)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            row.setdefault("error", f"{type(exc).__name__}: {exc}"[:500])
        annotate_repeat_failure(index, row)
        row["elapsed_seconds"] = round(time.monotonic() - started, 2)
        _write(destination / "execution.json", row)
        aggregate["runs"].append(row)
        print(f"PN-015: repeat {index}: {row['status']}", flush=True)
    aggregate["passed_cases"] = sum(row["passed_cases"] for row in aggregate["runs"])
    aggregate["status"] = "PASS" if all(row["status"] == "PASS" for row in aggregate["runs"]) else "FAIL"
    _write(root / "aggregate.json", aggregate)
    return aggregate


if __name__ == "__main__":
    result = run_repeats(Path.cwd())
    raise SystemExit(0 if result["status"] == "PASS" else 2)
