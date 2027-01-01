"""Bounded review-only render/inspect/repair orchestration.

Only a visual template simplification is automatic. Speech errors require
review; do not rewrite reference words to agree with recognition.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

from src.code_video_runner import build
from src.code_video_sync_inspect import inspect


def _digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _speech_ok(report):
    limits = {"word_error_rate": (0, .2), "matched_word_fraction": (.8, 1),
              "max_word_boundary_error_seconds": (0, .25),
              # Engine C acceptance targets, identical to the QA pass rule.
              "p95_word_boundary_error_seconds": (0, .15),
              "initial_alignment_error_seconds": (0, .05)}
    return all(type(report.get(k)) in (int, float) and
               math.isfinite(report[k]) and lo <= report[k] <= hi
               for k, (lo, hi) in limits.items())


def run(script, audio, timed, output, cache, model, language, *, vertical=False,
        render=build, inspect_video=inspect):
    """At most two attempts. Accept only the exact inspected candidate."""
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    if set(timed) != {"scenes", "timing_bundle", "scene_word_counts"}:
        raise ValueError("Audio-bound timing bundle required")
    output.parent.mkdir(parents=True, exist_ok=True)
    receipt = output.with_suffix(".sync-qa.json")
    if receipt.exists():
        raise FileExistsError(receipt)
    attempts = []
    spec = dict(timed)
    status = "REVIEW"
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        candidate = Path(tmp) / "candidate.mp4"
        try:
            for i in range(2):
                render(script, audio, candidate, cache, vertical=vertical,
                       routed=True, timed_scenes=spec)
                digest = _digest(candidate)
                qa = inspect_video(candidate, audio, spec["timing_bundle"], model, language,
                                   declared_scenes=spec["scenes"],
                                   scene_word_counts=spec["scene_word_counts"])
                attempts.append({"attempt": i+1, "sha256": digest, "qa": qa,
                                 "repair": "none" if i == 0 else "simplify_graphics"})
                if _digest(candidate) != digest:
                    raise RuntimeError("Candidate changed during inspection")
                coverage = qa.get("visual_word_presence_fraction")
                if (qa.get("status") == "PASS" and _speech_ok(qa) and
                    type(coverage) in (int,float) and math.isfinite(coverage)
                    and .9 <= coverage <= 1):
                    status = "PASS"
                    break
                # Never try to hide recognition or timing failures by changing
                # the expected transcript or by changing QA thresholds.
                if i or not _speech_ok(qa) or type(coverage) not in (int,float) or not 0 <= coverage < .9:
                    break
                spec = dict(spec, scenes=[dict(s, kind="text") for s in spec["scenes"]])
                if spec["scenes"] == timed["scenes"]:
                    break
                candidate.unlink()
        except Exception as exc:
            attempts.append({"error": type(exc).__name__})
            status = "REVIEW"
        report = {"status": status, "scope": "speech_and_sampled_word_presence",
                  "production_certified": False, "attempts": attempts}
        # Do not overwrite existing outputs or publish failed candidates.
        receipt.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if status == "PASS":
            if output.exists():
                raise FileExistsError(output)
            os.replace(candidate, output)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("script","audio","timed-scenes","output","cache","model"):
        p.add_argument("--"+name, type=Path, required=True)
    p.add_argument("--language", choices=["english","hindi","hinglish"], required=True)
    p.add_argument("--vertical", action="store_true")
    a = p.parse_args()
    if a.script.stat().st_size > 400000 or a.timed_scenes.stat().st_size > 2000000:
        p.error("Input exceeds size limit")
    report = run(a.script.read_text(encoding="utf-8"), a.audio,
                 json.loads(a.timed_scenes.read_text(encoding="utf-8")),
                 a.output, a.cache, a.model, a.language, vertical=a.vertical)
    if report["status"] != "PASS":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
