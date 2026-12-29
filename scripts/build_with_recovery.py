#!/usr/bin/env python3
"""Run a build command; if it fails part-way, resume the job once from its checkpoint.

    python scripts/build_with_recovery.py -- python run_daily.py --format shorts
    python scripts/build_with_recovery.py --upload-after-recovery -- \\
        python scripts/run_daily_news_short.py --upload

What happens when the command exits non-zero:

* exit code 3 (built, upload blocked) and other deliberate outcomes are passed
  through unchanged;
* if the run created a job that failed for a possibly transient reason, the job
  is resumed from its checkpoint (finished stages are reused);
* if no job was created (for example every text model was busy), the command is
  run again once after a pause;
* configuration, credential, content-gate and quality-gate failures are never
  retried, because they would fail the same way.

Job-level resume rebuilds the whole video. Before that, ``src.scene_repair`` is given the chance to
repair the *defective scenes only* — classify the finding, run the matching strategy, invalidate the
dependent artifacts, re-run independent QA, and publish the result once. A build whose artifact still
carries an unresolved critical defect exits non-zero, so recovery never launders a bad render into a
green job.

The attempt count is bounded by ``BUILD_RECOVERY_ATTEMPTS`` (default 1, 0 turns
recovery off).  The original exit code is returned when recovery is not possible.
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS_THROUGH_EXIT_CODES = {3}   # built, upload blocked: nothing to recover


def _delay() -> float:
    try:
        return max(0.0, float(os.getenv("BUILD_RECOVERY_DELAY_SECONDS", "30") or 30))
    except ValueError:
        return 30.0


def _command_timeout() -> float | None:
    raw = os.getenv("BUILD_RECOVERY_COMMAND_TIMEOUT_SECONDS", "14400")
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        value = 14400.0
    return value if value > 0 else None


def _awaiting_package(report: dict | None, artifact) -> bool:
    """True when the only unverifiable gate is binding that the packager has not written yet.

    Run 52501938797 produced a complete MP4 — the package audit lists final_mp4,
    captions, QA reports and scorecard, and narration QA measured WER 0.000 —
    and the run was failed by the recovery layer because `artifact_binding`
    could not be evaluated. The binding lives in production_manifest.json, which
    the *packaging* step writes after this one, so the measurement was
    impossible here.

    Certification is deferred to that step (it now runs the same independent
    final QA on the packaged bytes) and never dropped. Any other blocker, or a
    package that exists but still cannot be bound, keeps this step failing.
    """
    if not report or artifact is None:
        return False
    blockers = report.get("remaining_blockers") or []
    if not blockers:
        return False
    for row in blockers:
        if str(row.get("class")) != "verification_gap":
            return False
        if "artifact_binding" not in str(row.get("detail") or ""):
            return False
    job_dir = Path(str(artifact)).parent
    return (not (job_dir / "production_manifest.json").is_file()
            and not (job_dir / "shared_review_package").is_dir())


def _failure_tail(tail: str, lines: int = 6) -> str:
    """The last meaningful lines of the build output, as one annotation line."""
    rows = [line.strip() for line in str(tail or "").splitlines() if line.strip()]
    return " | ".join(rows[-lines:])[:900]


def _note(message: str, level: str = "notice") -> None:
    print(f"::{level} title=Build recovery::{message}" if os.getenv("GITHUB_ACTIONS") else f"[recovery] {message}",
          flush=True)


def _run(command: list[str]) -> tuple[int, str]:
    """Run ``command`` with live output; return the exit code and the output tail."""
    tail: list[str] = []
    process = subprocess.Popen(
        command,
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
        start_new_session=True,
    )
    assert process.stdout is not None

    def _drain_stdout() -> None:
        try:
            for line in process.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                tail.append(line)
                if len(tail) > 60:
                    del tail[0]
        except Exception:
            return

    drainer = threading.Thread(target=_drain_stdout, daemon=True)
    drainer.start()
    timeout = _command_timeout()
    timed_out = False
    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _note(
            f"Build command exceeded BUILD_RECOVERY_COMMAND_TIMEOUT_SECONDS={int(timeout or 0)}s; terminating it.",
            "error",
        )
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except Exception:
            try:
                process.terminate()
            except Exception:
                pass
        try:
            process.wait(timeout=30)
        except Exception:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
            try:
                process.wait(timeout=10)
            except Exception:
                pass
        return_code = 124
    finally:
        drainer.join(timeout=10)
        try:
            if process.stdout and not process.stdout.closed:
                process.stdout.close()
        except Exception:
            pass
    if timed_out:
        tail.append("[recovery] command timed out\n")
    return return_code, "".join(tail)


def _repair_enabled() -> bool:
    return os.getenv("SCENE_REPAIR_ENABLED", "1").strip().lower() not in {"0", "false", "no", "off"}


def _scene_recovery(job_id: int | None, artifact: str | Path | None, *, build_error: str = "",
                    rebuild: Callable[[], Any] | None = None, notes: str = "recovery") -> dict | None:
    """Run the targeted scene-repair loop over a produced artifact.

    Returns the structured report, or ``None`` when recovery could not be attempted at all (missing
    module, missing artifact). Never raises: this wrapper must still report the build's own outcome.
    """
    if not _repair_enabled():
        _note("Scene repair disabled (SCENE_REPAIR_ENABLED=0); no targeted recovery attempted.")
        return None
    from core import config as cfg
    package = cfg.BUILD_DIR / f"job_{job_id}" if job_id else (Path(str(artifact)).parent if artifact else None)
    if package is None or not package.is_dir():
        return None
    try:
        from src.scene_repair import max_attempts, recover_build
    except Exception as exc:
        _note(f"Scene repair engine unavailable ({type(exc).__name__}: {str(exc)[:160]}).", "error")
        return None
    try:
        providers = {}
        if callable(rebuild):
            # Rebuilding goes through the pipeline's own builder, never a reimplementation here: the
            # engine's job is to invalidate the defective scene's cache key, and the builder's job is to
            # know its own key format. Because every other segment's key still matches, that rebuild is a
            # partial regeneration rather than a full one — which is the whole point.
            def render_segment(**detail):
                produced = rebuild()
                return Path(str(produced)) if produced else None
            providers["render_segment"] = render_segment
        return recover_build(package, video=artifact, build_error=build_error or None,
                             providers=providers, limit=max_attempts(),
                             notes=lambda message: _note(f"[scene] {message}", notes))
    except Exception as exc:
        _note(f"Scene repair raised {type(exc).__name__}: {str(exc)[:240]}", "error")
        return None


def _annotate_recovery(report: dict | None) -> bool:
    """Surface the recovery outcome in CI. Returns True when the artifact may be published."""
    if report is None:
        return True
    counts = report.get("counts") or {}
    summary = (f"classified {counts.get('classified', 0)}, repaired {counts.get('repaired', 0)}, "
               f"deferred {counts.get('deferred', 0)}, permanent {counts.get('permanent', 0)}, "
               f"skipped {counts.get('skipped', 0)}")
    blockers = report.get("remaining_blockers") or []
    if blockers:
        for row in blockers[:5]:
            _note(f"unresolved {row['class']} (scene {row.get('scene_id') or 'n/a'}, "
                  f"{row.get('attempts', 0)} attempt(s)): {row.get('detail') or row.get('root_cause')} "
                  f"-> {row.get('action')}", "error")
        _note(f"scene repair: {summary}; artifact is NOT publishable.", "error")
        return False
    if report.get("revalidated"):
        _note(f"scene repair: {summary}; revalidated by independent QA.")
    else:
        _note(f"scene repair: {summary}; independent revalidation did not run, so the recovery layer "
              f"cannot certify this artifact (publishing is still gated by the release gate).", "warning")
    return not blockers


def _guard_success(code: int, started_at: float) -> int:
    """Never let a build report success that its own stage record contradicts.

    Mission 02 item 14. This runs in the wrapper shared by all three production
    workflows, so one check covers Shorts, Daily News and Documentaries.

    * A stage that recorded ``failed`` always overturns success. That is
      unconditional: today the pipelines only reach a zero exit after their own
      gates pass, so a recorded failure means a path exists that swallows it.
    * A *required* stage with no record is reported as a notice, and only
      overturns the exit status under ``STUDIO_STAGE_CONTRACT_STRICT=1``. The
      production builders checkpoint four stages (voice, subtitles, render,
      quality) against the fifteen-stage contract, so enforcing completeness on
      day one would fail every build for missing telemetry rather than for a
      real defect -- which would hide the signal instead of creating it.
    """
    if code in PASS_THROUGH_EXIT_CODES:
        return code
    try:
        from core import config as cfg
        from src.production_v2.stages import StageLedger, required_stages
    except Exception as exc:  # the guard must not break a good build
        _note(f"Stage contract unavailable ({type(exc).__name__}: {str(exc)[:160]}); skipping check.")
        return code
    ledger = StageLedger.latest(cfg.BUILD_DIR, not_before=started_at)
    if ledger is None:
        _note("No stage ledger was written by this build; stage contract not evaluated.")
        return code
    verdict = ledger.finalize(overall_status="success")
    failed = verdict.get("failed_stages") or []
    missing = [stage for stage in required_stages(ledger.content_type)
               if not ledger.is_done(stage)]
    if failed:
        _note(f"Stage contract rejected success: recorded failures {', '.join(failed)}.", "error")
        return code or 1
    if missing:
        strict = os.getenv("STUDIO_STAGE_CONTRACT_STRICT", "").strip().lower() in {"1", "true", "yes"}
        _note(f"Stage contract: {len(missing)} required stage(s) unrecorded for "
              f"{ledger.content_type}: {', '.join(missing)}. "
              + ("Blocking the run." if strict else "Not blocking (compliance pending instrumentation)."))
        if strict:
            return code or 1
    return code


def _latest_artifact(before: set[int]) -> tuple[int | None, str | None]:
    """The newest job this run finished, and its artifact if the file is actually there."""
    try:
        from core import recovery
        rows = [row for row in recovery.created_jobs(before) if str(row.get("status")) == "done"]
    except Exception:
        return None, None
    if not rows:
        return None, None
    row = max(rows, key=lambda item: int(item["id"]))
    path = str(row.get("video_path") or "")
    return int(row["id"]), (path if path and Path(path).is_file() else None)


def _finished(code: int, started_at: float, before: set[int]) -> int:
    """Every 'the build command returned' path converges here, so recovery is never optional.

    A zero exit means the pipeline believed it succeeded; that belief is exactly what Mission 05
    refused to take on trust, and what this mission repairs instead of rebuilding. A build whose
    artifact carries an unresolved critical defect must not be reported as a success.
    """
    if code != 0:
        return _guard_success(code, started_at)
    job_id, artifact = _latest_artifact(before)
    report = _scene_recovery(job_id, artifact)
    if not _annotate_recovery(report):
        if _awaiting_package(report, artifact):
            _note("certification deferred to the packaging step: the review package (and the manifest "
                  "that binds these bytes) is written after this step, so artifact binding cannot be "
                  "measured here. The packaging step runs the same independent final QA and fails the "
                  "run when a mandatory gate is unverified.", "warning")
            return _guard_success(code, started_at)
        _note(f"Job #{job_id}: unresolved critical defects after targeted repair; not reporting success.",
              "error")
        return 1
    return _guard_success(code, started_at)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--upload-after-recovery", action="store_true",
                        help="Publish privately (through the release gate) after a successful resume")
    parser.add_argument("--no-scene-repair", action="store_true",
                        help="Skip the targeted scene-repair loop (diagnostics only; CI should not use this)")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- followed by the build command")
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("a build command is required after --")
    if args.no_scene_repair:
        os.environ["SCENE_REPAIR_ENABLED"] = "0"

    from core import recovery
    started_at = time.time()
    before = recovery.job_ids()
    code, tail = _run(command)
    if code == 0 or code in PASS_THROUGH_EXIT_CODES:
        return _finished(code, started_at, before)

    attempts = recovery.max_attempts()
    for attempt in range(1, attempts + 1):
        failed = recovery.find_failed_job(before)
        if failed is not None:
            job_id = int(failed["id"])
            ok, reason = recovery.can_resume(failed)
            # Targeted repair before any rebuild: if the interrupted run left a usable artifact and the
            # defect is confined to known scenes, re-encoding those scenes is the cheaper, correct fix.
            recorded_error = str(failed.get("error") or "").strip()
            report = _scene_recovery(job_id, failed.get("video_path"),
                                     build_error=recorded_error or _failure_tail(tail),
                                     rebuild=lambda: recovery.resume(failed))
            if report is not None and report.get("revalidated") and not (report.get("remaining_blockers") or []):
                _note(f"Job #{job_id} recovered by targeted scene repair ({report['counts']['repaired']} "
                      f"defect(s) repaired) — no full rebuild was needed.")
                if args.upload_after_recovery:
                    return _publish(job_id, report)
                return _guard_success(0, started_at)
            if not ok:
                _note(f"Job #{job_id} failed and will not be retried ({reason}).", "error")
                if not recorded_error:
                    # Run 52479622110 reported "[Unclassified] No failure detail was
                    # recorded" while the actual build output held the reason. Surface
                    # it: a build that fails without saying why cannot be repaired.
                    _note(f"Job #{job_id} recorded no failure text; last build output: "
                          f"{_failure_tail(tail)}", "error")
                return code
            _note(f"Job #{failed['id']} failed ({reason}); resuming from its checkpoint "
                  f"(attempt {attempt}/{attempts}) in {_delay():.0f}s.", "warning")
            time.sleep(_delay())
            try:
                out = recovery.resume(failed)
            except BaseException as exc:  # the resumed build records its own error
                _note(f"Resume of job #{failed['id']} failed: {type(exc).__name__}: {str(exc)[:300]}", "error")
                try:
                    recovery.write_failure_report(job_id, exc, pipeline=failed.get("format"))
                except Exception:
                    pass
                if isinstance(exc, KeyboardInterrupt):
                    raise
                continue
            repair_report = _scene_recovery(job_id, out)
            if not _annotate_recovery(repair_report):
                _note(f"Job #{job_id} rebuilt but still carries unresolved critical defects.", "error")
                return code or 1
            _note(f"Job #{failed['id']} recovered: {Path(str(out)).name}")
            if args.upload_after_recovery:
                return _publish(job_id, repair_report)
            return _guard_success(0, started_at)
        if recovery.created_jobs(before):
            # A job exists and is not failed: the failure happened after the build.
            _note("The build finished but a later step of the command failed; not rebuilding.", "error")
            return code
        retryable, reason = recovery.classify_error(_last_error_line(tail))
        if not retryable:
            _note(f"The command failed before a job was created and will not be retried ({reason}).", "error")
            return code
        _note(f"The command failed before a job was created; running it again "
              f"(attempt {attempt}/{attempts}) in {_delay():.0f}s.", "warning")
        time.sleep(_delay())
        code, tail = _run(command)
        if code == 0 or code in PASS_THROUGH_EXIT_CODES:
            return _finished(code, started_at, before)
    return code or 1


def _last_error_line(tail: str) -> str:
    """The exception line of a traceback (``Type: message``), if there is one."""
    for line in reversed(tail.splitlines()):
        text = line.strip()
        if text and not text.startswith(("File ", "raise ", "^", "NOTIFY:")) and ":" in text:
            head = text.split(":", 1)[0]
            name = head.rsplit(".", 1)[-1]
            if name.isidentifier() and (name.endswith(("Error", "Exception", "Exit", "Interrupt"))
                                        or name in {"NoPublishableStory", "ReleaseBlocked", "DuplicateUpload",
                                                    "FFmpegUnavailable", "VoiceProviderUnavailable"}):
                return f"{name}:{text.split(':', 1)[1]}"
    return ""


def _publish(job_id: int, report: dict | None = None) -> int:
    """Publish a recovered artifact once, and only if recovery left nothing unresolved.

    Two independent protections: the release gate (policy/compliance) and the SHA-256 publish ledger
    (a retry of this wrapper must never put the same bytes on the channel twice).
    """
    from core import config as cfg
    from core.notify import send
    from core.publish import DuplicateUpload, publish_job
    from core.release_gate import ReleaseBlocked
    from src.scene_repair import assert_publish_once, max_attempts

    package = cfg.BUILD_DIR / f"job_{job_id}"
    blockers = list((report or {}).get("remaining_blockers") or [])
    if blockers:
        _note(f"Job #{job_id} will not be published: {len(blockers)} unresolved defect(s) "
              f"({', '.join(sorted({str(row['class']) for row in blockers}))}).", "error")
        return 3
    artifact = str((report or {}).get("video") or "")
    checked = bool(artifact) and Path(artifact).is_file()
    if checked:
        allowed, detail = assert_publish_once(package, artifact, record=False)
        if not allowed:
            _note(f"Job #{job_id} will not be published twice: {detail}", "error")
            send(f"⚠️ Duplicate publish refused for job #{job_id}: {detail[:300]}")
            return 3
    try:
        result = publish_job(job_id, wait=True)
    except (ReleaseBlocked, DuplicateUpload) as exc:
        send(f"⚠️ Recovered job #{job_id} was built but NOT uploaded: {str(exc)[:400]}")
        return 3
    if checked:
        assert_publish_once(package, artifact)     # recorded only now that the upload really happened
    print(f"Uploaded recovered job #{job_id}: {result.get('url') or result.get('youtube_id')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
