"""Job orchestration: stage checkpoints, resume, and failure bookkeeping.

A render is a sequence of expensive stages (script → voice → visuals → render →
QA → thumbnail → upload). Previously any failure discarded all completed work:
a provider outage on the last visual of a 100-shot documentary meant paying for
the script, narration and every earlier download again on the next attempt.

``Checkpoint`` persists each completed stage in ``build/job_<id>/checkpoint.json``
(and mirrors it to the ``job_stages`` table). Re-running the same job id skips
stages only when inputs and recorded output-file digests still match. Legacy
file-bearing checkpoints without digests require a fresh stage run.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

CHECKPOINT_NAME = "checkpoint.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stable_hash(*parts: Any) -> str:
    """Deterministic fingerprint of JSON-serialisable stage inputs."""
    digest = hashlib.sha256()
    for part in parts:
        digest.update(json.dumps(part, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()[:32]


def resume_enabled() -> bool:
    return os.getenv("AI_STUDIO_RESUME", "1").strip().lower() not in {"0", "false", "no", "off"}


def _result_digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class Checkpoint:
    """Per-job stage ledger stored next to the build artefacts.

    Mission 02: this class is the repository's canonical stage engine. Every
    record it accepts is additionally projected onto the shared stage contract
    (:mod:`src.production_v2.stages`), so all three pipelines emit one vocabulary
    and one structured event stream instead of the four names production used to
    write (``voice``/``subtitles``/``render``/``quality``) versus the seven v2
    wrote. Projection is strictly observational: like the database mirror below,
    it can never fail a render.
    """

    def __init__(self, job_id, build_dir, mirror_to_db: bool = True, *,
                 content_type: str | None = None, ledger: bool = True):
        self.job_id = job_id
        self.build_dir = Path(build_dir)
        self.build_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.build_dir / CHECKPOINT_NAME
        self.mirror_to_db = mirror_to_db
        self.content_type = content_type or os.getenv("STUDIO_CONTENT_TYPE", "") or "general_short"
        self._ledger_enabled = ledger
        self._ledger_instance = None
        self.data = {"job_id": job_id, "created_at": _now(), "stages": {}}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("stages"), dict):
                    self.data = loaded
            except (OSError, ValueError):
                # A truncated checkpoint only costs a rebuild; keep the bad file
                # for inspection instead of deleting it.
                try:
                    self.path.replace(self.path.with_suffix(".corrupt.json"))
                except OSError:
                    pass

    # ------------------------------------------------------------ persistence
    def _save(self) -> None:
        self.data["updated_at"] = _now()
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def _mirror(self, stage: str, record: dict) -> None:
        if not self.mirror_to_db or self.job_id is None:
            return
        try:
            from core.db import record_stage
            record_stage(
                self.job_id, stage, record.get("status", "unknown"),
                attempt=record.get("attempt", 1), started_at=record.get("started_at"),
                finished_at=record.get("finished_at"),
                duration_seconds=record.get("duration_seconds"),
                input_hash=record.get("input_hash"), detail=record.get("result"),
                error=record.get("error"),
            )
        except Exception as exc:  # bookkeeping must never fail a render
            print(f"WARNING: could not mirror stage '{stage}' to the database: {exc}")

    # ------------------------------------------------------------------ query
    def get(self, stage: str) -> dict | None:
        return self.data["stages"].get(stage)

    def _output_path(self, name) -> Path:
        path = Path(name)
        return (path if path.is_absolute() else self.build_dir / path).resolve()

    def _file_hashes(self, files) -> dict[str, str]:
        hashes = {}
        for name in files:
            path = self._output_path(name)
            if not path.is_file() or path.stat().st_size == 0:
                raise RuntimeError(f"Checkpoint output is missing or empty: {path}")
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            hashes[str(path)] = digest.hexdigest()
        return hashes

    def is_done(self, stage: str, input_hash: str | None = None, files=()) -> bool:
        record = self.get(stage)
        if not isinstance(record, dict) or record.get("status") != "done":
            return False
        if input_hash is not None and record.get("input_hash") != input_hash:
            return False
        try:
            if "result" in record:
                if record.get("result_sha256") != _result_digest(record["result"]):
                    return False
            elif record.get("result_sha256"):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
        recorded = record.get("files") or []
        if not isinstance(recorded, list):
            return False
        try:
            recorded_keys = {str(self._output_path(name)) for name in recorded}
            requested_keys = {str(self._output_path(name)) for name in files or ()}
            hashes = record.get("file_sha256")
            # Never bless a legacy existence-only checkpoint after the fact.
            if recorded_keys or requested_keys:
                if not isinstance(hashes, dict) or set(hashes) != recorded_keys:
                    return False
                if requested_keys and requested_keys != recorded_keys:
                    return False
                return self._file_hashes(recorded) == hashes
            return True  # A fileless stage stores its result in the checkpoint itself.
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def summary(self) -> list[dict]:
        return [
            {"stage": name, **{k: v for k, v in record.items() if k != "result"}}
            for name, record in self.data["stages"].items()
        ]

    # ----------------------------------------------------------------- update
    def mark(self, stage: str, status: str, *, input_hash=None, result=None,
             files=None, error=None, started_at=None, duration_seconds=None) -> dict:
        previous = self.get(stage) or {}
        previous_attempt = int(previous.get("attempt", 0) or 0)
        attempt = previous_attempt + 1 if status == "running" else max(1, previous_attempt)
        declared_files = [str(item) for item in files] if files is not None else previous.get("files", [])
        # Completion must not be recorded when an expected output is missing,
        # empty or unreadable. Keep the old bytes on disk for investigation.
        hashes = self._file_hashes(declared_files) if status == "done" else None
        record = {
            "status": status,
            "attempt": attempt,
            "started_at": started_at or previous.get("started_at") or _now(),
            "finished_at": _now() if status in {"done", "failed", "skipped"} else None,
            "duration_seconds": duration_seconds,
            "input_hash": input_hash if input_hash is not None else previous.get("input_hash"),
            "files": declared_files,
        }
        if hashes is not None:
            record["file_sha256"] = hashes
        if result is not None:
            record["result"] = result
        elif status == "done" and "result" in previous:
            record["result"] = previous["result"]
        if status == "done" and "result" in record:
            record["result_sha256"] = _result_digest(record["result"])
        if error:
            record["error"] = str(error)[:1000]
        self.data["stages"][stage] = record
        self._save()
        self._mirror(stage, record)
        self._project(stage, record)
        return record

    # ------------------------------------------------------------ v2 ledger
    @property
    def ledger(self):
        """The shared stage contract for this build, created on first use."""
        if not self._ledger_enabled:
            return None
        if self._ledger_instance is None:
            try:
                from src.production_v2.stages import StageLedger
                self._ledger_instance = StageLedger(
                    self.build_dir, run_id=str(self.job_id or self.build_dir.name),
                    content_type=self.content_type)
            except Exception as exc:  # observability must never fail a render
                print(f"WARNING: stage ledger unavailable: {exc}")
                self._ledger_instance = False
        return self._ledger_instance or None

    def _project(self, stage: str, record: dict) -> None:
        """Mirror one checkpoint record onto the canonical stage contract."""
        if not self._ledger_enabled:
            return
        ledger = self.ledger
        if ledger is None:
            return
        try:
            status = str(record.get("status") or "unknown")
            if status in {"reused", "restored"}:
                ledger.reused(stage, files=len(record.get("files") or ()),
                              duration_seconds=record.get("duration_seconds"))
            elif status == "running":
                ledger._log("start", stage=stage, attempt=record.get("attempt"))
            else:
                ledger.record(stage, status,
                              duration_seconds=record.get("duration_seconds"),
                              input_hash=record.get("input_hash"),
                              files=len(record.get("files") or ()),
                              error=record.get("error"))
        except Exception as exc:  # never break a build over telemetry
            print(f"WARNING: could not project stage '{stage}': {exc}")

    def finalize(self, overall_status: str = "success") -> dict:
        """Shared fail-closed finalization (mission item 14)."""
        ledger = self.ledger
        if ledger is None:
            return {"schema": "production_finalization_v1", "final_status": overall_status,
                    "blockers": [], "note": "stage ledger disabled"}
        verdict = ledger.finalize(overall_status=overall_status)
        # A stage that never reached the checkpoint at all still has to be
        # visible, so reconcile against the records already stored here.
        for name, stored in (self.data.get("stages") or {}).items():
            if stored.get("status") == "done" and not ledger.is_done(name):
                ledger.record(name, "done", reconciled_from="checkpoint")
        return verdict

    def run(self, stage: str, fn: Callable[[], Any], *, input_hash: str | None = None,
            files=(), to_result: Callable[[Any], Any] | None = None,
            from_result: Callable[[Any], Any] | None = None,
            files_from_result: Callable[[Any], Any] | None = None) -> Any:
        """Run ``fn`` unless an identical, intact checkpoint already exists.

        ``files_from_result`` declares output paths discovered only after a
        stage runs, such as a nested visual file. It is evaluated again against
        the stored result before reuse. File-bearing legacy records without
        hashes are rebuilt; they are never silently accepted by existence alone.
        """
        declared = list(files or ())
        record = self.get(stage)
        reusable_files = declared[:]
        can_check_result = True
        if files_from_result and isinstance(record, dict) and record.get("status") == "done":
            try:
                discovered = files_from_result(record.get("result"))
                if isinstance(discovered, (str, bytes, Path)):
                    raise ValueError("Expected a collection of output paths.")
                discovered = list(discovered)
                if not discovered:
                    raise ValueError("No result output was recorded.")
                reusable_files.extend(discovered)
            except (KeyError, TypeError, ValueError, OSError, RuntimeError):
                can_check_result = False
        if resume_enabled() and can_check_result and self.is_done(stage, input_hash, reusable_files):
            record = self.get(stage)
            print(f"[checkpoint] job {self.job_id}: reusing completed stage '{stage}'.")
            stored = record.get("result")
            return from_result(stored) if from_result else stored
        started_at, started = _now(), time.monotonic()
        self.mark(stage, "running", input_hash=input_hash, files=[], started_at=started_at)
        try:
            value = fn()
            stored = to_result(value) if to_result else value
            try:
                stored = json.loads(json.dumps(stored, default=str))
            except (TypeError, ValueError):
                stored = None
            if files_from_result:
                discovered = files_from_result(stored)
                if isinstance(discovered, (str, bytes, Path)):
                    raise ValueError("Expected a collection of output paths.")
                discovered = list(discovered)
                if not discovered:
                    raise ValueError("Stage returned no output paths to checkpoint.")
                declared.extend(discovered)
            self.mark(stage, "done", input_hash=input_hash, result=stored, files=declared,
                      started_at=started_at, duration_seconds=round(time.monotonic() - started, 3))
        except BaseException as exc:
            self.mark(stage, "failed", input_hash=input_hash, error=f"{type(exc).__name__}: {exc}",
                      started_at=started_at, duration_seconds=round(time.monotonic() - started, 3))
            raise
        return value


def load_checkpoint_summary(build_dir) -> list[dict]:
    """Read-only helper for the dashboard and CLI."""
    path = Path(build_dir) / CHECKPOINT_NAME
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    stages = data.get("stages") if isinstance(data, dict) else None
    if not isinstance(stages, dict):
        return []
    return [{"stage": name, **{k: v for k, v in record.items() if k != "result"}}
            for name, record in stages.items() if isinstance(record, dict)]
