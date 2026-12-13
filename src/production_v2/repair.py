"""Bounded autonomous repair loop for detected QA defects (mission §9.7).

The QA engine only detects; this module decides what may be repaired, runs a
bounded strategy against the affected artifact only, revalidates the part it
changed, records a complete repair history, stops at the configured retry
limit and escalates anything still failing to human review.

Rules honoured here:
- research, content and copyright defects are NEVER auto-repaired — evidence
  and rights gaps must be fixed at their own stage (fail-closed).
- a part is only counted as repaired after its revalidation passes; nothing
  else in the report may change.
- the loop is strictly bounded: a per-strategy "already tried" set plus a
  global attempt budget (config.repair_attempts, clamped 0..5) guarantee
  termination — there is no unlimited regeneration path.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("production_v2.repair")

# Defects that require human or stage-owner decisions, never a post-hoc edit.
NEVER_AUTO_REPAIRED = {
    "research": "research and claim-evidence gaps must be repaired in the "
                "research stage; post-hoc narration edits cannot create support",
    "content": "script content defects must be fixed in the script stage; "
               "rewriting here would bypass script validation",
    "copyright": "rights and provenance defects require an asset replacement "
                 "decision; the loop must not substitute licensed material silently",
}


@dataclass
class RepairAttempt:
    """One bounded repair decision, successful or not (mission §9.7.8)."""
    part: str
    defect: str
    root_cause: str
    strategy: str          # registry name, or "escalate" when no strategy exists
    outcome: str           # repaired | failed | not_repairable | budget_exhausted
    detail: str = ""

    def as_dict(self) -> dict:
        return {"part": self.part, "defect": self.defect,
                "root_cause": self.root_cause, "strategy": self.strategy,
                "outcome": self.outcome, "detail": self.detail}


@dataclass
class RepairOutcome:
    attempted: bool = False
    attempts: list[RepairAttempt] = field(default_factory=list)
    repaired_parts: list[str] = field(default_factory=list)
    exhausted: bool = False        # retry limit reached with defects remaining
    escalated: bool = False        # unresolved defects must go to review

    def as_dict(self) -> dict:
        return {
            "attempted": self.attempted,
            "attempts": [a.as_dict() for a in self.attempts],
            "repaired_parts": list(self.repaired_parts),
            "exhausted": self.exhausted,
            "escalated": self.escalated,
            "final_state": "ESCALATED_TO_REVIEW" if self.escalated else "RESOLVED",
        }


@dataclass(frozen=True)
class RepairStrategy:
    """A named, bounded regeneration of one affected artifact."""
    name: str
    parts: tuple[str, ...]
    root_cause: str
    matches: Callable[[str], bool]
    repair: Callable[[dict[str, Any]], str]   # context -> detail; raises on failure


def _renormalize_master(context: dict[str, Any]) -> str:
    """Re-run loudness normalization on the pre-master mix.

    A master that trips the clip/full-scale checks usually lost its
    true-peak headroom; loudnorm to the configured delivery targets fixes
    exactly that and nothing else.
    """
    from .audio import loudness_normalize
    mixed = Path(context["mixed"])
    master = Path(context["master"])
    result = loudness_normalize(mixed, master, context["config"])
    if not result.get("applied"):
        # loudnorm unavailable leaves the file unchanged; treat as failure so
        # the defect is escalated instead of being claimed repaired.
        raise RuntimeError(f"loudness normalization not applied: {result.get('reason')}")
    return f"re-normalized master to {context['config'].target_lufs} LUFS target ({result})"


def _regenerate_subtitles(context: dict[str, Any]) -> str:
    """Rewrite the subtitle file from the actual narration segments."""
    from .subtitles import build_subtitles
    srt_text = build_subtitles(context["segments"], context["config"])
    Path(context["srt_path"]).write_text(srt_text, encoding="utf-8")
    return f"regenerated {context['srt_path']} from {len(context['segments'])} narration segments"


STRATEGIES: tuple[RepairStrategy, ...] = (
    RepairStrategy(
        name="renormalize_master",
        parts=("audio",),
        root_cause="master mix exceeds the true-peak/clip threshold; "
                   "loudness normalization was missing or ineffective",
        matches=lambda issue: ("clip" in issue.lower()) or ("full scale" in issue.lower()),
        repair=_renormalize_master,
    ),
    RepairStrategy(
        name="regenerate_subtitles",
        parts=("subtitles",),
        root_cause="subtitle file on disk is stale, truncated or malformed "
                   "relative to the actual narration segments",
        matches=lambda issue: True,   # any subtitle defect → deterministic rebuild
        repair=_regenerate_subtitles,
    ),
)


def make_revalidator(
    *,
    video: Path,
    config: Any,
    content_type: str,
    expected_duration: float,
    subtitles: Path,
    master: Path,
    segments: list[Any],
    srt_path: Path,
) -> Callable[[str], dict]:
    """Re-run the SAME QA check a strategy claims to have repaired."""
    from . import qa as qa_module

    def revalidate(part: str) -> dict:
        if part == "technical":
            return qa_module.technical(Path(video), config, content_type,
                                       expected_duration=expected_duration,
                                       subtitles=Path(subtitles))
        if part == "audio":
            return qa_module.audio(Path(master), config)
        if part == "subtitles":
            text = Path(srt_path).read_text(encoding="utf-8")
            return qa_module.subtitles(text, segments, config, expected_duration)
        # No revalidator: a strategy for this part could never prove its
        # repair — record the failure instead of trusting the claim.
        raise KeyError(f"no revalidator for QA part {part!r}")

    return revalidate


def strategies_for(part: str, issue: str) -> list[RepairStrategy]:
    """Every registry strategy that claims this defect, in preference order."""
    return [strategy for strategy in STRATEGIES
            if part in strategy.parts and strategy.matches(issue)]


def find_strategy(part: str, issue: str) -> RepairStrategy | None:
    found = strategies_for(part, issue)
    return found[0] if found else None


def run_repair_loop(
    parts: dict[str, dict],
    *,
    revalidate: Callable[[str], dict],
    context: dict[str, Any],
    max_attempts: int = 2,
) -> RepairOutcome:
    """Detect → classify → repair affected artifact → revalidate → repeat.

    ``parts`` is mutated in place: a repaired part is replaced by its
    revalidation result.  ``revalidate(part_name)`` must re-run the SAME QA
    check against the regenerated artifact and return the new part dict; it
    raises for parts that have no revalidator, which the loop records as a
    failed attempt (escalation, never a silent pass).
    """
    budget = max(0, min(int(max_attempts), 5))    # §9.7: never unlimited
    outcome = RepairOutcome()
    tried: set[tuple[str, str]] = set()

    def failing() -> list[tuple[str, dict]]:
        return [(name, part) for name, part in parts.items()
                if part.get("status") == "FAIL"]

    while True:
        failures = failing()
        if not failures:
            break

        # Choose the first failure with an unused strategy; classify the rest.
        chosen: tuple[str, str, RepairStrategy] | None = None
        for name, part in failures:
            for issue in part.get("issues", ["unknown defect"]):
                for strategy in strategies_for(name, issue):
                    if (name, strategy.name) in tried:
                        continue
                    chosen = (name, issue, strategy)
                    break
                if chosen:
                    break
            if chosen:
                break

        if chosen is None:
            # Nothing repairable: classify every remaining defect for review.
            for name, part in failures:
                root = NEVER_AUTO_REPAIRED.get(name)
                if root is None:
                    root = (f"no bounded strategy can regenerate the {name} "
                            "artifact without re-running a production stage")
                outcome.attempts.append(RepairAttempt(
                    part=name,
                    defect=str(part.get("issues", ["unknown defect"])[0])[:300],
                    root_cause=root,
                    strategy="escalate",
                    outcome="not_repairable",
                    detail="escalated to review without attempting a repair",
                ))
            break

        if budget <= 0:
            outcome.exhausted = True
            name, issue, _strategy = chosen
            outcome.attempts.append(RepairAttempt(
                part=name, defect=str(issue)[:300],
                root_cause="retry limit reached before this defect was resolved",
                strategy="budget_exhausted", outcome="budget_exhausted",
                detail=f"config.repair_attempts={max_attempts} exhausted",
            ))
            break

        budget -= 1
        name, issue, strategy = chosen
        tried.add((name, strategy.name))
        outcome.attempted = True
        try:
            detail = strategy.repair(context)
        except Exception as exc:  # noqa: BLE001 — a failed repair escalates, never crashes the run
            outcome.attempts.append(RepairAttempt(
                part=name, defect=str(issue)[:300], root_cause=strategy.root_cause,
                strategy=strategy.name, outcome="failed",
                detail=f"{type(exc).__name__}: {str(exc)[:250]}",
            ))
            continue

        try:
            new_part = revalidate(name)
        except Exception as exc:  # noqa: BLE001
            outcome.attempts.append(RepairAttempt(
                part=name, defect=str(issue)[:300], root_cause=strategy.root_cause,
                strategy=strategy.name, outcome="failed",
                detail=f"repair applied but revalidation errored: {type(exc).__name__}: {str(exc)[:200]}",
            ))
            continue

        parts[name] = new_part
        ok = new_part.get("status") != "FAIL"
        outcome.attempts.append(RepairAttempt(
            part=name, defect=str(issue)[:300], root_cause=strategy.root_cause,
            strategy=strategy.name, outcome="repaired" if ok else "failed",
            detail=detail if ok else
            f"revalidation still FAIL: {'; '.join(map(str, new_part.get('issues', [])[:3]))}"[:300],
        ))
        if ok:
            outcome.repaired_parts.append(name)

    failures_after = failing()
    outcome.escalated = bool(failures_after)
    if outcome.escalated and not outcome.exhausted:
        outcome.exhausted = budget <= 0
    if outcome.attempted or failures_after:
        logger.info("repair_loop", attempted=outcome.attempted,
                    repaired=outcome.repaired_parts, escalated=outcome.escalated,
                    exhausted=outcome.exhausted, attempts=len(outcome.attempts))
    return outcome
