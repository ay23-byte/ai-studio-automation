"""Canonical production stage contract shared by every pipeline.

Mission 02 audit finding
------------------------
The repository already contains two complete production stacks:

* ``core/pipeline.py`` / ``core/news_short_production.py`` (what the three
  GitHub Actions workflows actually run), and
* ``src/production_v2/pipeline.py`` (a tested unified orchestrator that no
  production entry point invokes).

They do not even agree on what a *stage* is. Production records four coarse
names in ``checkpoint.json`` -- ``voice``, ``subtitles``, ``render``,
``quality`` -- while v2 records seven -- ``research``, ``script``,
``narration``, ``visuals``, ``render``, ``qa``, ``publish``. ``core/run_report.py``
and the review dashboards read whichever file happens to exist, so stage-level
observability, resume behaviour and "did anything fail?" are three different
answers for three pipelines that are supposed to be one system.

This module is the single vocabulary. It does not add a third implementation:
``StageLedger`` below is a thin contract layer over the *existing* engines --
``core.jobs.Checkpoint`` for the pipelines (content-addressed, DB-mirrored,
the stronger of the two) and :class:`src.production_v2.logging.JsonLogger` for
structured events -- and maps each stack's historical names onto canonical ids.

Guarantees
----------
* :func:`required_stages` states, per content type, which stages must be done.
* :meth:`StageLedger.finalize` refuses to report success while a required stage
  is missing or any stage failed (mission item 14: a failed stage must never
  yield a successful final status).
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

# --------------------------------------------------------------------------
# The canonical stage list (mission 02 required architecture, in order)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StageSpec:
    canonical: str
    title: str
    # Content types for which a completed stage is mandatory. A stage absent
    # from the tuple is optional for that pipeline: e.g. Daily News sources
    # facts from a wire feed it does not "research" the way a documentary
    # does, and a 30-second Short has no separate motion-graphics pass.
    required_for: tuple[str, ...] = ()
    # Legacy spellings produced by either stack, folded onto this canonical id.
    aliases: tuple[str, ...] = ()


ALL_CONTENT_TYPES = ("documentary", "news_short", "general_short")
# v2 spellings of the same three pipelines, kept as aliases so one contract
# serves both stacks instead of forking it.
CONTENT_TYPE_ALIASES = {
    "longform": "documentary",
    "documentary": "documentary",
    "news_short": "news_short",
    "news": "news_short",
    "physics_short": "general_short",
    "shorts": "general_short",
    "general_short": "general_short",
}


def canonical_content_type(value: str) -> str:
    key = str(value or "").strip().lower()
    if key not in CONTENT_TYPE_ALIASES:
        raise ValueError(f"unknown content type {value!r}; expected one of "
                         + ", ".join(sorted(set(CONTENT_TYPE_ALIASES))))
    return CONTENT_TYPE_ALIASES[key]


STAGES: tuple[StageSpec, ...] = (
    StageSpec("input", "Input and configuration", ALL_CONTENT_TYPES,
              aliases=("config", "request", "brief")),
    StageSpec("research", "Research and fact verification", ("documentary", "news_short"),
              aliases=("dossier", "sources", "claims")),
    StageSpec("script", "Script generation", ALL_CONTENT_TYPES,
              aliases=("scriptwriting", "writing", "draft")),
    StageSpec("storyboard", "Storyboarding", ("documentary", "general_short"),
              aliases=("sections", "beats")),
    StageSpec("narration", "Professional narration", ALL_CONTENT_TYPES,
              # ``voice`` is the name production already writes today.
              aliases=("voice", "tts", "speech")),
    StageSpec("visual_plan", "Visual planning", ALL_CONTENT_TYPES,
              aliases=("visuals", "visual_selection", "style_bible")),
    StageSpec("assets", "Asset acquisition and generation", ALL_CONTENT_TYPES,
              aliases=("pictures", "images", "footage", "broll")),
    StageSpec("motion_graphics", "Motion graphics", ("documentary", "general_short"),
              aliases=("mg", "graphics", "animation")),
    StageSpec("timeline", "Timeline synchronization", ALL_CONTENT_TYPES,
              aliases=("sync", "timing", "captions", "subtitles")),
    StageSpec("editing", "Cinematic editing", ALL_CONTENT_TYPES,
              aliases=("edit", "assembly", "cut")),
    StageSpec("mastering", "Audio mastering", ALL_CONTENT_TYPES,
              aliases=("audio", "loudness", "mix")),
    StageSpec("qa", "Independent quality assurance", ALL_CONTENT_TYPES,
              aliases=("quality", "technical", "review")),
    StageSpec("repair", "Automatic repair", (),
              aliases=("fix", "rework")),
    StageSpec("export", "Final export", ALL_CONTENT_TYPES,
              aliases=("render", "package", "encode")),
    StageSpec("publish", "Authorized publishing", (),
              # Rights/licensing checks gate publishing, so they fold here.
              aliases=("rights", "upload", "release")),
)

STAGE_ORDER: tuple[str, ...] = tuple(stage.canonical for stage in STAGES)
_BY_NAME = {stage.canonical: stage for stage in STAGES}
_ALIAS_MAP: dict[str, str] = {}
for _stage in STAGES:
    for _alias in (_stage.canonical,) + _stage.aliases:
        if _alias in _ALIAS_MAP and _ALIAS_MAP[_alias] != _stage.canonical:  # pragma: no cover
            raise RuntimeError(f"stage alias {_alias!r} claimed twice")
        _ALIAS_MAP[_alias] = _stage.canonical


def canonical_stage(name: str) -> str:
    """Map any historical stage name onto its canonical id.

    Unknown names are returned unchanged rather than rejected, because new
    internal steps appear in these pipelines often and a telemetry layer must
    never be the reason a render fails. Callers that need strictness use
    :func:`required_stages` / :meth:`StageLedger.finalize`, which only ever
    consult known canonical ids.
    """
    key = str(name or "").strip().lower().replace("-", "_")
    return _ALIAS_MAP.get(key, key)


def stage_titles() -> dict[str, str]:
    return {stage.canonical: stage.title for stage in STAGES}


def required_stages(content_type: str) -> tuple[str, ...]:
    wanted = canonical_content_type(content_type)
    return tuple(stage.canonical for stage in STAGES if wanted in stage.required_for)


# --------------------------------------------------------------------------
# The ledger
# --------------------------------------------------------------------------


class StageLedger:
    """Unified stage record + structured event stream for one production run.

    ``backend`` is normally a :class:`core.jobs.Checkpoint` so the existing
    content-addressed guarantees (input hash, result digest, per-file hashes,
    database mirror) are inherited untouched. A ``dict``-backed ledger is also
    supported for callers with no job row -- e.g. tests and the v2 path.
    """

    def __init__(self, build_dir, *, run_id: str = "", content_type: str = "general_short",
                 backend: Any = None, logger: Any = None,
                 clock: Callable[[], dt.datetime] | None = None) -> None:
        self.build_dir = Path(build_dir)
        self.run_id = str(run_id or self.build_dir.name)
        self.content_type = canonical_content_type(content_type)
        self.backend = backend
        self._external_logger = logger
        self._clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.records: dict[str, dict[str, Any]] = {}
        self.path = self.build_dir / "production_stages.json"

    # ------------------------------------------------------------------ io
    def _log(self, event: str, level: str = "INFO", **fields: Any) -> None:
        logger = self._external_logger
        if logger is None:
            if not self.build_dir.is_dir():
                return
            from src.production_v2.logging import JsonLogger
            logger = JsonLogger(self.build_dir / "production_events.jsonl", run_id=self.run_id)
            self._external_logger = logger
        logger.log("stage_" + event, level=level, stage=fields.pop("stage", None), **fields)

    def _write(self) -> None:
        if not self.build_dir.is_dir():
            return
        from src.production_v2.artifacts import atomic_write_text
        payload = {
            "schema": "production_stages_v1",
            "run_id": self.run_id,
            "content_type": self.content_type,
            "stage_order": list(STAGE_ORDER),
            "required_stages": list(required_stages(self.content_type)),
            "stages": self.records,
            "updated_at": self._clock().isoformat(),
        }
        atomic_write_text(self.path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))

    # ------------------------------------------------------------- record
    def record(self, stage: str, status: str, **detail: Any) -> dict[str, Any]:
        """Record one stage outcome. ``status`` is done|failed|skipped|reused."""
        canonical = canonical_stage(stage)
        now = self._clock().isoformat()
        prior = self.records.get(canonical) or {}
        record = {
            "stage": canonical,
            "reported_as": str(stage or ""),
            "status": str(status or "unknown"),
            "started_at": prior.get("started_at") or now,
            "finished_at": now,
            "attempt": int(prior.get("attempt") or 0) + 1,
        }
        record.update({key: value for key, value in detail.items() if value is not None})
        self.records[canonical] = record
        level = "ERROR" if record["status"] == "failed" else "INFO"
        self._log(record["status"], level=level, stage=canonical,
                  attempt=record["attempt"], **{k: v for k, v in detail.items() if _compact(v)})
        if self.backend is not None and hasattr(self.backend, "records"):
            self.backend.records[canonical] = record
        self._write()
        return record

    def reused(self, stage: str, **detail: Any) -> dict[str, Any]:
        """A stage satisfied by an existing checkpoint rather than new work."""
        return self.record(stage, "reused", **detail)

    def skipped(self, stage: str, reason: str, **detail: Any) -> dict[str, Any]:
        return self.record(stage, "skipped", reason=reason, **detail)

    # ------------------------------------------------------------- resume
    def is_done(self, stage: str) -> bool:
        canonical = canonical_stage(stage)
        record = self.records.get(canonical)
        if isinstance(record, dict) and record.get("status") in {"done", "reused"}:
            return True
        backend = self.backend
        if backend is not None and hasattr(backend, "is_done"):
            return bool(backend.is_done(canonical) or backend.is_done(str(stage)))
        return False

    def resume_stage(self) -> str | None:
        """First required stage not yet satisfied -- the resume point."""
        for canonical in required_stages(self.content_type):
            if not self.is_done(canonical):
                return canonical
        return None

    def progress(self) -> dict[str, Any]:
        done = [s for s in STAGE_ORDER if self.is_done(s)]
        failed = [s for s, r in self.records.items() if r.get("status") == "failed"]
        return {
            "content_type": self.content_type,
            "required": list(required_stages(self.content_type)),
            "done": done,
            "failed": failed,
            "resume_stage": self.resume_stage(),
            "complete": self.resume_stage() is None,
        }

    # ------------------------------------------------------ no silent pass
    def failures(self) -> list[str]:
        return sorted(stage for stage, record in self.records.items()
                      if record.get("status") == "failed")

    def finalize(self, *, overall_status: str = "success",
                 required: tuple[str, ...] | None = None,
                 allow_skipped_required: tuple[str, ...] | list[str] = ()) -> dict[str, Any]:
        """Downgrade a claimed success that the stage record does not support.

        Mission item 14. A pipeline may legitimately finish without running an
        optional stage (``repair`` usually does not fire, ``publish`` is skipped
        on private builds), so only *required* stages and *recorded failures*
        can overturn the status -- and a failure never can.

        ``allow_skipped_required`` is the only way to waive a *required* stage,
        and it is deliberately narrow: it waives a stage that was explicitly
        recorded as ``reused`` or ``skipped`` -- never one that is merely absent,
        and never one that failed. A review build that stops before publishing is
        the legitimate case; silence is never treated as scope. Every waiver is
        written into the verdict so a reader can see what was not proven.
        """
        wanted = tuple(required) if required is not None else required_stages(self.content_type)
        missing = [stage for stage in wanted if not self.is_done(stage)]
        waived = []
        if allow_skipped_required:
            requested = {canonical_stage(str(name)) for name in allow_skipped_required}
            waived = [stage for stage in missing
                      if stage in requested
                      and (self.records.get(stage) or {}).get("status") == "skipped"]
            missing = [stage for stage in missing if stage not in waived]
        failed = self.failures()
        status = str(overall_status or "").lower()
        blockers: list[str] = []
        if failed:
            blockers.append("failed stages: " + ", ".join(failed))
        if status in {"success", "ok", "passed", "pass"} and missing:
            blockers.append("required stages never recorded: " + ", ".join(missing))
        verdict = {
            "schema": "production_finalization_v1",
            "requested_status": status,
            "final_status": "failed" if blockers else status,
            "blockers": blockers,
            "required_stages": list(wanted),
            "missing_stages": missing,
            "waived_stages": waived,
            "failed_stages": failed,
            "stage_count": len(self.records),
        }
        if blockers:
            self._log("rejected", level="ERROR", **{k: verdict[k] for k in
                                                    ("blockers", "failed_stages", "missing_stages")})
        self._write()
        return verdict


    @classmethod
    def load(cls, build_dir, *, backend: Any = None) -> "StageLedger | None":
        """Rehydrate a ledger from ``production_stages.json`` written earlier.

        Used by the shared recovery wrapper, which runs *outside* the build and
        must judge the recorded stages rather than participate in them.
        """
        path = Path(build_dir)
        payload = path if path.suffix == ".json" else path / "production_stages.json"
        try:
            data = json.loads(Path(payload).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        ledger = cls(Path(payload).parent,
                     run_id=data.get("run_id", ""),
                     content_type=data.get("content_type") or "general_short",
                     backend=backend)
        records = data.get("stages")
        if isinstance(records, dict):
            ledger.records = {str(k): dict(v) for k, v in records.items() if isinstance(v, dict)}
        return ledger

    LEDGER_FILENAME = "production_stages.json"

    @classmethod

    @classmethod
    def ledger_paths(cls, build_root, *, not_before: float = 0.0,
                     max_depth: int = 5) -> list[tuple[float, Path]]:
        """Every ledger under a build root, newest last.

        The production layout nests differently per pipeline: Shorts and
        Documentaries checkpoint at ``<build>/job_<id>/``, while Daily News writes
        to ``<output>/build/``, two levels below. A single-level glob therefore
        hides the news record from the recovery wrapper, which would have let a
        News build pass with no contract check at all -- so this walks. Depth is
        bounded and caches/hidden directories are skipped to keep it cheap.
        """
        root = Path(build_root)
        found: list[tuple[float, Path]] = []
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            current, depth = stack.pop()
            try:
                entries = sorted(current.iterdir())
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                try:
                    if entry.is_dir():
                        if depth < max_depth and not name.startswith(".") and name != "__pycache__":
                            stack.append((entry, depth + 1))
                    elif name == cls.LEDGER_FILENAME:
                        mtime = entry.stat().st_mtime
                        if mtime >= not_before:
                            found.append((mtime, entry))
                except OSError:
                    continue
        return sorted(found)

    @classmethod
    def latest(cls, build_root, *, not_before: float = 0.0) -> "StageLedger | None":
        """The most recently written ledger under a build root, if any."""
        candidates = cls.ledger_paths(build_root, not_before=not_before)
        if not candidates:
            return None
        return cls.load(max(candidates)[1])


def _compact(value: Any) -> bool:
    """Keep event payloads small enough for the Actions log renderer."""
    if isinstance(value, (list, tuple)):
        return bool(value)
    if isinstance(value, dict):
        return bool(value)
    return bool(str(value)) if value is not None else False


def read_ledger(build_dir) -> dict[str, Any] | None:
    path = Path(build_dir) / "production_stages.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@dataclass
class StageTimer:
    """Context manager timing one stage into a ledger."""
    ledger: StageLedger
    stage: str
    started: float = 0.0
    _error: str | None = field(default=None, init=False)

    def __enter__(self) -> "StageTimer":
        import time
        self.started = time.monotonic()
        self.ledger._log("start", stage=self.stage)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        import time
        elapsed = round(time.monotonic() - self.started, 3)
        if exc_type is None:
            self.ledger.record(self.stage, "done", duration_seconds=elapsed)
        else:
            self.ledger.record(self.stage, "failed", duration_seconds=elapsed,
                               error=f"{exc_type.__name__}: {exc}"[:1000])
        return False


def stage_timer(ledger: StageLedger, stage: str) -> Iterator[StageTimer]:
    from contextlib import contextmanager

    @contextmanager
    def _scope():
        timer = StageTimer(ledger=ledger, stage=stage)
        with timer:
            yield timer
    return _scope()
