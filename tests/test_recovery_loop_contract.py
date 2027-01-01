"""The recovery loop is a documented contract, and documentation rots.

``docs/SYSTEM_ARCHITECTURE.md`` carries the loop every production run is supposed to follow: production →
independent QA → defect classification → root cause → targeted repair → partial regeneration → independent
revalidation → final acceptance or explicit failure. Audits 05 and 06 built it, and Mission 06's post-merge
follow-up had to fix two places where the code quietly diverged from that picture: an unmeasured QA gate was
being reported as ``CLEAN``, and a repair could never certify itself because the bookkeeping it left behind
went stale.

A diagram cannot enforce itself, so this module does that instead. It checks three things:

* every node in the diagram names a symbol that exists and is importable (a renamed or deleted function
  breaks the picture, not just the code);
* every transition the diagram draws is a transition the engine actually performs;
* the two properties that make the loop safe — *unresolved means unresolved* and *unmeasured is not a
  pass* — still hold, re-proved here on synthetic input.

Deliberately no FFmpeg renders: the point of this file is that it is cheap enough to run in every job, so a
regression in the contract is caught even when the media suites are skipped.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DOC_PATH = ROOT / "docs" / "SYSTEM_ARCHITECTURE.md"
HEADING = "## Production self-recovery loop"

from src import scene_repair as sr
from src.scene_repair import (DEFECT_CLASSES, MATCHERS, ERROR_MATCHERS, STAGES, STRATEGIES,
                              assert_publish_once, classify, downstream, max_attempts, repair_package)

# --- the diagram itself -------------------------------------------------------------------------

SYMBOL_RE = re.compile(r"(?<![\w/.])((?:src|scripts|core)/[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*\.[A-Za-z0-9_.]+)")
# MULTILINE because a mermaid body is one line per edge, and the node definitions are inline.
# A node carries its label the first time it appears, which is often mid-line ("A --> B[\"...\]"), so the
# label pattern is not anchored; only the edge pattern is.
NODE_RE = re.compile(r'(\w+)\["([^"]+)"\]')
EDGE_RE = re.compile(r'^\s*(\w+)(?:\["[^"]*"\])?\s*-->\s*(?:\|"([^"]*)"\s*\|\s*)?(\w+)', re.M)


def _loop_block() -> str:
    text = DOC_PATH.read_text(encoding="utf-8")
    assert HEADING in text, f"{DOC_PATH.name} lost the '{HEADING}' section"
    tail = text.split(HEADING, 1)[1]
    blocks = re.findall(r"```mermaid\n(.*?)```", tail, re.S)
    assert blocks, "the recovery loop section no longer contains a mermaid diagram"
    return blocks[0]


def _nodes() -> dict[str, str]:
    return dict(NODE_RE.findall(_loop_block()))


def _edges() -> list[tuple[str, str, str]]:
    return [(src, label or "", dst) for src, label, dst in EDGE_RE.findall(_loop_block())]


def test_the_loop_diagram_is_present_and_well_formed() -> None:
    """A mermaid block nobody can parse is worse than none: it looks like documentation."""
    block = _loop_block()
    assert block.startswith("flowchart TD"), "the loop must be drawn top-down like the other diagrams"
    nodes, edges = _nodes(), _edges()
    assert len(nodes) >= 10, f"expected the full loop, found {len(nodes)} nodes"
    assert len(edges) >= len(nodes) - 1, "the loop must be connected"
    referenced = {n for src, _, dst in edges for n in (src, dst)}
    assert referenced <= set(nodes), f"edges name undeclared nodes: {sorted(referenced - set(nodes))}"
    for node_id, label in nodes.items():
        assert "<br/>" in label, f"node {node_id} names no implementing module: {label!r}"


def test_every_node_names_a_symbol_that_actually_exists() -> None:
    """The diagram's value is that each box points at code. This test keeps that pointer true."""
    block = _loop_block()
    tokens = SYMBOL_RE.findall(block)
    assert len(tokens) >= len(_nodes()), "every node must carry a module::symbol token"
    for token in tokens:
        module_path, _, attribute = token.rpartition(".")
        module = importlib.import_module(module_path.replace("/", "."))
        target: object = module
        for part in attribute.split("."):
            assert hasattr(target, part), f"{token} does not resolve (missing '{part}')"
            target = getattr(target, part)
        assert callable(target) or isinstance(target, (dict, tuple, list)), \
            f"{token} exists but is neither callable nor a registry"


def test_the_transitions_the_diagram_draws_are_the_ones_the_engine_makes() -> None:
    """Not a smoke test for mermaid: these edges are the mission's requirements, in order."""
    drawn = {(src, dst) for src, _, dst in _edges()}
    required = {
        ("P", "Q"),      # production hands its artifact to an independent gate, not to itself
        ("Q", "C"),      # the gate's verdict is what gets classified
        ("C", "R"),      # a class carries a root cause, not just a symptom
        ("R", "T"),      # the root cause selects the targeted repair
        ("T", "G"),      # a repair declares what it invalidated
        ("G", "N"),      # only invalidated work is regenerated
        ("N", "V"),      # the regenerated artifact is re-measured by the independent gate
        ("V", "T"),      # and a defect that survives goes back for another bounded attempt
        ("V", "A"),      # the last measurement decides acceptance
        ("A", "U"),      # acceptance is what permits a publish
        ("A", "F"),      # anything else is an explicit failure, in the open
        ("F", "K"),      # a failure records where production can resume
        ("K", "P"),      # and resumes from there instead of starting over
    }
    missing = sorted(required - drawn)
    assert not missing, f"the diagram lost edges that describe real behaviour: {missing}"
    # Q->C is drawn as two edges on purpose, so labels are joined per pair rather than last-one-wins.
    grouped: dict[tuple[str, str], list[str]] = {}
    for src, label, dst in _edges():
        grouped.setdefault((src, dst), []).append(label)
    labels = {pair: " ".join(rows) for pair, rows in grouped.items()}
    # The edge *text* is part of the contract, not decoration: it states the condition, and the condition
    # is the thing this loop got wrong twice. A relabelled edge is a silently changed rule.
    assert "publish_blocking_unverified" in labels[("Q", "C")], \
        "the unmeasured-gate edge is the one Mission 06's follow-up had to add; it must stay visible"
    assert "blocking_failures" in labels[("Q", "C")], \
        "the measured half of the verdict must be drawn as well as the unmeasured half"
    assert {"publish_allowed", "qa_certified"} <= set(labels[("A", "U")].split()), \
        "acceptance may only reach a publish through both words, never one of them"
    assert "unresolved" in labels[("A", "F")] and "unmeasured" in labels[("A", "F")], \
        "the failure edge has to name both ways a pass fails, including the one that hides nothing"


def test_production_enters_through_one_wrapper_in_all_three_pipelines() -> None:
    """Requirement 17: the loop is wired into the real workflows, and all three through the same door.

    Three entry points are three chances to forget one — which is how the repository ended up with a QA
    gate that only one pipeline consulted.
    """
    workflows = {"make_longform.yml": "long", "make_shorts.yml": "shorts",
                 "daily-news-auto-short.yml": "news"}
    for name, hint in workflows.items():
        text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert "scripts/build_with_recovery.py" in text, f"{name} does not run through the recovery wrapper"
        assert hint in text.lower(), f"{name} no longer looks like the {hint} pipeline"


# --- the two properties that make the loop honest -----------------------------------------------

def test_classification_reads_both_halves_of_the_independent_verdict() -> None:
    """Edge Q→C carries two labels because the gate returns two lists, and both must be honoured.

    ``blocking_failures`` are measurements; ``publish_blocking_unverified`` means a mandatory gate never
    ran. Reading only the first is the defect that let an unbound artifact ship as ``CLEAN``.
    """
    unmeasured = {"status": "PASS", "blocking_failures": [],
                  "publish_blocking_unverified": [{"gate": "artifact_binding", "severity": "CRITICAL",
                                                   "message": "the package records no SHA-256 for the "
                                                              "final video"}]}
    defects = classify(unmeasured)
    assert [defect.class_id for defect in defects] == ["verification_gap"]
    assert defects[0].status == "permanent"
    assert defects[0].gate == "artifact_binding", "the report must name which measurement is missing"
    assert not defects[0].spec.strategy, "no repair may substitute for a measurement"

    measured = {"status": "FAIL", "blocking_failures": [{"gate": "audio_mix", "severity": "CRITICAL",
                                                        "message": "no audible content in the mix"}],
                "publish_blocking_unverified": [{"gate": "visual_frames", "severity": "CRITICAL",
                                                "message": "could not decode frames"}]}
    both = {defect.class_id for defect in classify(measured)}
    assert {"audio_mastering", "verification_gap"} <= both


def test_a_deferred_critical_defect_is_not_a_pass(tmp_path: Path) -> None:
    """The engine knowing about a defect and being unable to act on it is a blocker, not a success.

    This is the shape a real production run produced: narration could not be re-synthesised because there
    was no provider, and the report still read publishable. Nothing about the artifact is certified here —
    no repair happened, and the classification that started the pass was never cleared.
    """
    report = repair_package(tmp_path / "job_deferred", video=None, limit=1, carry_history=False,
                           qa_report={"status": "FAIL", "blocking_failures": [{
                               "gate": "narration_lexical", "severity": "CRITICAL",
                               "message": "lexical mismatch: ASR did not hear the scripted phrase"}],
                               "gates": {}},
                           revalidate=lambda: {"status": "PASS", "blocking_failures": [],
                                               "publish_blocking_unverified": [], "gates": {}})
    assert report["counts"]["deferred"] == 1, "no TTS provider in this environment: the repair is deferred"
    assert report["status"] == "BLOCKED"
    assert report["publish_allowed"] is False
    assert report["qa_certified"] is False, "an empty final measurement does not clear an open finding"
    blockers = {row["class"]: row["status"] for row in report["remaining_blockers"]}
    assert blockers == {"narration_defect": "deferred"}


def test_the_final_measurement_decides_not_the_first_one(tmp_path: Path) -> None:
    """Edge V→A: acceptance is judged on the bytes that would actually ship.

    A caller whose last independent measurement still reports a blocker cannot certify, even if the
    defects this pass set out to repair were all cleared.
    """
    seen = {"n": 0}

    def revalidate():
        seen["n"] += 1
        # first call (per-defect): the loudness defect is gone. final call: an unmeasured mandatory gate.
        if seen["n"] == 1:
            return {"status": "PASS", "blocking_failures": [], "publish_blocking_unverified": [],
                    "gates": {}}
        return {"status": "WARN", "blocking_failures": [], "gates": {},
                "publish_blocking_unverified": [{"gate": "visual_frames", "severity": "CRITICAL",
                                                "message": "frames could not be decoded"}]}

    def normalise(defect, ctx):
        # A repair with real bytes behind it: the engine must not mistake writing nothing for fixing.
        path = Path(ctx.package_dir) / "renormed.bin"
        path.write_bytes(os.urandom(32))
        ctx.changed.add(str(path))
        return sr.RepairOutcome(sr.APPLIED, "normalised", changed=(str(path),))

    sr.STRATEGIES["renorm_mix"] = normalise
    try:
        report = repair_package(tmp_path / "job_final", video=None, limit=1, carry_history=False,
                               revalidate=revalidate,
                               qa_report={"status": "FAIL", "blocking_failures": [{
                                   "gate": "audio_mix", "severity": "CRITICAL",
                                   "message": "integrated loudness -30.0 LUFS is 14.0 dB from the "
                                              "-16.0 LUFS target"}], "gates": {}})
    finally:
        sr.STRATEGIES["renorm_mix"] = sr.strategy_renorm_mix
    assert seen["n"] == 2, "the loop must re-measure per attempt and once more for acceptance"
    assert report["counts"]["repaired"] == 1, "the defect it was asked to fix really was fixed"
    assert report["publish_allowed"] is False
    assert report["qa_certified"] is False, "but a gate that could not run voids the certification"
    assert "verification_gap" in [row["class"] for row in report["remaining_blockers"]]


# --- targeted, bounded, idempotent --------------------------------------------------------------

def test_repair_is_targeted_upstream_work_is_preserved() -> None:
    """Requirement 3/4: invalidation follows the dependency graph, and only that graph.

    Re-narrating a scene must not invalidate the research or the script it was written from; if it did,
    'targeted repair' would be a full rebuild with extra steps.
    """
    assert "research" not in downstream({"narration"})
    assert "script" not in downstream({"narration"})
    assert {"captions", "mix", "technical", "publish"} <= set(downstream({"narration"}))
    assert set(downstream({"research"})) - {"research"} <= set(STAGES)
    assert not downstream(None) and not downstream(set()), "an empty dirty set invalidates nothing"
    assert not downstream({"publish"}), "nothing depends on the last stage"
    assert not downstream({"not-a-stage"}), "an unknown stage must not invalidate the world"


def test_recoverable_classes_own_a_live_strategy_and_permanent_classes_own_none() -> None:
    """Requirement 2: every root cause that can be fixed names a repair that exists.

    The reverse half matters just as much: a permanent class with a strategy is how a gate gets bypassed,
    because something will eventually call it.
    """
    for class_id, spec in DEFECT_CLASSES.items():
        assert spec.stage in STAGES or spec.stage == "unknown", f"{class_id} points at {spec.stage!r}"
        if spec.recoverable:
            assert spec.strategy in STRATEGIES, f"{class_id} is recoverable but has no implementation"
        elif spec.strategy:
            # ``publishing_failure`` is the one permanent class that names a strategy, and naming a
            # registered one is deliberate: the retry exists as a code path a human authorises. What must
            # never happen is the engine running it on its own, which the next test pins behaviourally.
            assert spec.strategy in STRATEGIES, f"{class_id} names an unregistered strategy"
    for class_id in ("verification_gap", "binding_mismatch", "unclassified_critical", "tool_unavailable"):
        assert not DEFECT_CLASSES[class_id].strategy, f"{class_id} must offer no automated repair"


def test_a_permanent_class_is_refused_before_any_repair_runs(tmp_path: Path) -> None:
    """Permanent means the engine stops and reports, not that it tries and hopes.

    A release block is an answer from the gate (a human has to decide), so the pass must refuse the
    strategy outright rather than burn an attempt on it. If that ever changes, a blocked release becomes a
    silently retried upload.
    """
    report = repair_package(tmp_path / "job_permanent", video=None, limit=2, carry_history=False,
                           qa_report={"status": "FAIL", "gates": {}, "blocking_failures": [{
                               "gate": "publishing_compliance", "severity": "CRITICAL",
                               "message": "the video is synthetic media and no disclosure licence was "
                                          "recorded"}]},
                           revalidate=lambda: {"status": "FAIL", "gates": {}, "blocking_failures": []})
    assert report["status"] == "BLOCKED" and report["publish_allowed"] is False
    action = report["actions"][0]
    assert action["outcome"]["status"] == "refused" and action["outcome"]["permanent"] is True
    assert action["defect"]["attempts"] == 0, "a permanent class must not consume a repair attempt"
    assert report["counts"]["permanent"] == 1 and report["counts"]["repaired"] == 0


def test_no_defect_class_is_unreachable_from_evidence() -> None:
    """A class nothing can produce is dead code that flatters the taxonomy.

    Only two classes are deliberately synthesised rather than matched: ``verification_gap`` comes from the
    gate list the QA layer could not run, and ``unclassified_critical`` is the honest fallback for a finding
    the taxonomy does not cover yet.
    """
    routable = {class_id for class_id, _gate, _pattern in MATCHERS}
    routable |= {class_id for class_id, _pattern in ERROR_MATCHERS}
    orphans = set(DEFECT_CLASSES) - routable - {"verification_gap", "unclassified_critical"}
    assert not orphans, f"defect classes with no evidence route: {sorted(orphans)}"


def test_root_cause_is_a_mechanism_not_a_restatement_of_the_symptom() -> None:
    """Requirement 12 depends on this: 'what still blocks' is only actionable if it says why."""
    for class_id, spec in DEFECT_CLASSES.items():
        assert len(spec.root_cause) >= 25, f"{class_id} has no real root cause"
        assert spec.root_cause.strip().lower() != class_id.replace("_", " "), f"{class_id} restates itself"


def test_retries_are_bounded_even_across_restarts() -> None:
    """Requirement 5/6: a limit that can be raised to infinity by configuration is not a limit."""
    import os
    for value, expected in (("0", 0), ("3", 3), ("99", 4), ("-5", 0), ("nonsense", 2), ("", 2)):
        os.environ["SCENE_REPAIR_ATTEMPTS"] = value
        try:
            assert max_attempts() == expected, f"SCENE_REPAIR_ATTEMPTS={value!r}"
        finally:
            os.environ.pop("SCENE_REPAIR_ATTEMPTS", None)
    assert max_attempts() == 2, "the default must be the documented one"


def test_a_repair_that_changes_nothing_is_caught_on_the_first_attempt(tmp_path: Path) -> None:
    """The cheapest way to fake recovery is a strategy that reports success and writes nothing.

    Checked against artifact *contents*, not against which filenames a strategy mentioned: rewriting a
    file with new bytes is progress, and an earlier version of this guard treated it as a loop.
    """
    sr.STRATEGIES["renorm_mix"] = lambda defect, ctx: sr.RepairOutcome(sr.APPLIED, "claims it fixed it")
    try:
        report = repair_package(tmp_path / "job_noop", video=None, limit=3, carry_history=False,
                               revalidate=lambda: {"status": "FAIL", "gates": {}, "blocking_failures": [{
                                   "gate": "audio_mix", "severity": "CRITICAL",
                                   "message": "no audible content in the mix"}]},
                               qa_report={"status": "FAIL", "gates": {}, "blocking_failures": [{
                                   "gate": "audio_mix", "severity": "CRITICAL",
                                   "message": "no audible content in the mix"}]})
    finally:
        sr.STRATEGIES["renorm_mix"] = sr.strategy_renorm_mix
    outcomes = [(action["outcome"]["status"], action["defect"]["attempts"]) for action in report["actions"]]
    assert outcomes == [("no-op", 1)], f"expected the no-op to stop immediately, got {outcomes}"
    assert report["counts"]["repaired"] == 0
    assert report["publish_allowed"] is False
    assert not report["artifacts_changed"], "a refused no-op must not pretend to have written anything"


def test_publishing_happens_once_per_artifact(tmp_path: Path) -> None:
    """Requirement 11: duplicate uploads are a production incident, not a retry."""
    artifact = tmp_path / "final.mp4"
    artifact.write_bytes(b"the same bytes twice")
    allowed, digest = assert_publish_once(tmp_path, artifact)
    assert allowed and len(digest) == 64
    again, reason = assert_publish_once(tmp_path, artifact)
    assert not again and "already published" in reason
    peek = assert_publish_once(tmp_path, artifact, record=False)
    assert not peek[0], "the pure check must agree with the ledger"
    artifact.write_bytes(b"a genuinely different render")
    fresh, _ = assert_publish_once(tmp_path, artifact)
    assert fresh, "a new artifact is new work, not a duplicate"


def test_explicit_failure_is_an_exit_code_a_report_and_an_annotation(tmp_path: Path) -> None:
    """The loop's last edge must be reachable without a media toolchain, and it must be loud.

    Runs the operator CLI in-process on a build directory with no artifact: a build that died from
    ``MemoryError`` with nothing to repair has to exit non-zero, name the blocker, and emit the annotation
    that makes CI red instead of quietly green.
    """
    package = tmp_path / "job_failed"
    (package / "shared_review_package").mkdir(parents=True)
    out = tmp_path / "report.json"
    cli = importlib.import_module("scripts.scene_repair")
    code = cli.main([str(package), "--error", "MemoryError: unable to allocate 4 GiB for frame buffer",
                     "--json-out", str(out)])
    assert code == 1, "a defect that survived the pass must fail the job"
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["status"] == "BLOCKED"
    assert report["publish_allowed"] is False and report["qa_certified"] is False
    blocker = report["remaining_blockers"][0]
    assert blocker["class"] == "resource_exhaustion"
    for key in ("root_cause", "attempted_repair", "attempts", "revalidation_result", "action"):
        assert blocker.get(key), f"the structured report is missing {key!r}"


def test_report_keeps_the_fields_the_documentation_promises(tmp_path: Path) -> None:
    """The doc points a reader at these keys; renaming one silently breaks every log query built on it."""
    report = repair_package(tmp_path / "job_keys", video=None, limit=1, carry_history=False,
                            qa_report={"status": "FAIL", "gates": {}, "blocking_failures": []})
    for key in ("schema_version", "status", "counts", "defects", "actions", "attempts", "invalidated_stages",
                "artifacts_changed", "artifacts_replaced", "manifest_rebind", "post_repair_findings",
                "revalidated", "qa_certified", "publish_allowed", "remaining_blockers", "policy"):
        assert key in report, f"recovery report lost {key!r}"
    assert report["policy"]["unverified_mandatory_gate_blocks_publish"] is True
    assert set(report["policy"]["permanent_classes"]) >= {"verification_gap", "binding_mismatch",
                                                          "unclassified_critical", "tool_unavailable",
                                                          "publishing_failure"}


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
