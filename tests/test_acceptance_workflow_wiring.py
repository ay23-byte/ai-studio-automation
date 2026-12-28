"""The acceptance workflow wiring, tested from the side that cannot see CI logs.

The 81 production cases can only execute in GitHub Actions (no provider egress from an operator sandbox),
and this operator can read annotations and job metadata but not runner logs or artifact contents. That makes
the workflow file itself the interface, so it is tested here like code: the subcommands and flags it invokes
must be the ones ``scripts/production_acceptance.py`` actually implements, the verdict must come from the
job's real status, and the evidence bundle must be inside the uploaded paths.

Every one of these checks exists because a wiring mistake in a YAML heredoc is invisible until the run you
cannot debug has already failed.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import production_acceptance as pa

WORKFLOW_PATH = ROOT / ".github" / "workflows" / "phase8-acceptance.yml"
WORKFLOW = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
LONGFORM_PATH = ROOT / ".github" / "workflows" / "make_longform.yml"
LONGFORM = yaml.safe_load(LONGFORM_PATH.read_text(encoding="utf-8"))


def _triggers(doc: dict) -> dict:
    """PyYAML reads the `on:` key as boolean True under YAML 1.1."""
    return doc.get(True) or doc.get("on") or {}
CALL_RE = re.compile(r"production_acceptance\.py\s+([a-z]+)")
FLAG_RE = re.compile(r"(--[a-z][a-z-]*)")


def _steps_with_acceptance_calls() -> list[tuple[str, str, str]]:
    found = []
    for job_id, job in WORKFLOW["jobs"].items():
        for index, step in enumerate(job.get("steps") or []):
            run = step.get("run") or ""
            if "production_acceptance.py" in run:
                found.append((job_id, str(step.get("name") or index), run))
    return found


def _subparser_options() -> dict[str, dict[str, bool]]:
    """{subcommand: {flag: takes_value}} straight from the real parser."""
    parser = pa.build_parser()
    actions = [action for action in parser._actions if isinstance(action, __import__("argparse")._SubParsersAction)]
    assert len(actions) == 1, "expected exactly one subcommand layer"
    table: dict[str, dict[str, bool]] = {}
    for name, choice in actions[0].choices.items():
        table[name] = {option: option not in choice._option_string_actions or
                       choice._option_string_actions[option].nargs in (None, "?")
                       for option in
                       [opt for action in choice._actions for opt in action.option_strings if opt.startswith("--")]}
    return table


def test_the_workflow_only_calls_subcommands_that_exist() -> None:
    calls = _steps_with_acceptance_calls()
    assert calls, "no job invokes scripts/production_acceptance.py; the matrix would run with no ledger"
    known = set(pa.build_parser()._subparsers._group_actions[0].choices)
    for job_id, step_name, run in calls:
        for command in CALL_RE.findall(run):
            assert command in known, f"{job_id}/{step_name} calls unknown subcommand {command!r}"


def test_every_flag_the_workflow_passes_exists_and_every_required_flag_is_passed() -> None:
    """Flags are built inside a bash array, so membership is checked per step rather than inline.

    A typo'd flag would fail only inside a runner step whose log nobody can read, and a missing required
    flag would fail the same way -- both are checked here instead.
    """
    options = _subparser_options()
    import argparse
    parser = pa.build_parser()
    required: dict[str, set[str]] = {}
    for name in options:
        sub = parser._subparsers._group_actions[0].choices[name]
        required[name] = {option for action in sub._actions for option in action.option_strings
                          if option.startswith("--") and action.required}
    for job_id, step_name, run in _steps_with_acceptance_calls():
        commands = CALL_RE.findall(run)
        used = set(FLAG_RE.findall(run))
        accepted_any = set().union(*(set(options[command]) for command in commands))
        unknown = sorted(flag for flag in used if flag not in accepted_any)
        assert not unknown, f"{job_id}/{step_name}: no invoked command accepts {unknown}"
        for command in commands:
            missing = sorted(required[command] - used)
            assert not missing, f"{job_id}/{step_name}: '{command}' is missing required {missing}"


def test_the_verdict_comes_from_the_job_status_not_from_a_hardcoded_pass() -> None:
    """If the recording step assumed success, a red job would still write a PASSED acceptance row."""
    assert any("verdict" in CALL_RE.findall(run) for _j, _n, run in _steps_with_acceptance_calls()), \
        "neither case job records an acceptance verdict"
    for job_id in ("general-shorts", "daily-news"):
        step = next(s for s in WORKFLOW["jobs"][job_id]["steps"]
                    if "verdict" in CALL_RE.findall(str(s.get("run") or "")))
        env = step.get("env") or {}
        assert "ACCEPTANCE_VERDICT" in env, f"{job_id}: the verdict is not injected from the job context"
        assert "job.status" in str(env["ACCEPTANCE_VERDICT"]), \
            f"{job_id}: the verdict must derive from the real job outcome, not a literal"
        assert "job.status" not in str(step.get("run")), "the status expression belongs in env, not inline"
    for job_id in ("general-shorts", "daily-news"):
        steps = {str(step.get("name")): step for step in WORKFLOW["jobs"][job_id]["steps"]}
        step = next((s for name, s in steps.items() if "acceptance verdict" in name.lower()), None)
        assert step is not None, f"{job_id} lost its verdict step"
        assert "always()" in str(step.get("if")), \
            f"{job_id}: a verdict step that skips on failure erases exactly the cases worth knowing about"


def test_the_evidence_bundle_and_ledger_are_inside_the_uploaded_paths() -> None:
    for job_id in ("general-shorts", "daily-news"):
        uploads = [step for step in WORKFLOW["jobs"][job_id]["steps"]
                   if "upload-artifact" in str(step.get("uses", ""))]
        assert uploads, f"{job_id} uploads nothing"
        paths = "\n".join(str((step.get("with") or {}).get("path", "")) for step in uploads)
        assert "acceptance" in paths, f"{job_id}: evidence bundle is not retained ({paths!r})"


def test_each_case_writes_a_uniquely_named_ledger() -> None:
    """Regression: two cases once wrote to the same ledger path inside their own artifacts.

    download-artifact with merge-multiple extracts everything to one directory, so identical relative
    paths collapse and only the last case's rows survive -- a cycle that silently reports 1 case instead
    of 12. Ledger filenames must therefore carry the case id.
    """
    for job_id in ("general-shorts", "daily-news"):
        step = next(s for s in WORKFLOW["jobs"][job_id]["steps"]
                    if "verdict" in CALL_RE.findall(str(s.get("run") or "")))
        run = str(step["run"])
        assert "--ledger" in run
        assert "$PHASE8_CASE" in run.split("--ledger")[1].split("\n")[0], \
            f"{job_id}: the ledger path is not case-scoped and will collide when artifacts merge"
    report = "\n".join(str(s.get("run") or "") for s in WORKFLOW["jobs"]["acceptance-report"]["steps"])
    assert "*-cycle*.jsonl" in report, "the merge step no longer matches the case-scoped ledger names"


def test_the_report_job_waits_for_both_case_jobs_and_aggregates_the_merged_ledger() -> None:
    job = WORKFLOW["jobs"].get("acceptance-report")
    assert job, "no acceptance-report job: cycle results would never be aggregated"
    assert set(job["needs"]) == {"general-shorts", "daily-news"}
    assert "always()" in str(job.get("if")), "the report must exist even when cases fail"
    body = "\n".join(str(step.get("run") or "") for step in job["steps"])
    assert "report" in CALL_RE.findall(body), "the report job never renders the readiness report"
    assert "--annotate" in body, "results must be emitted as annotations for operators without log access"
    assert "merged.jsonl" in body


def test_the_preflight_is_recorded_so_a_blocked_case_cite_measured_evidence() -> None:
    job = WORKFLOW["jobs"]["acceptance-report"]
    body = "\n".join(str(step.get("run") or "") for step in job["steps"])
    assert "preflight" in body, "the report must carry the environment measurement behind BLOCKED verdicts"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

def test_the_documentary_job_records_into_the_same_ledger() -> None:
    """Twelve of the 24 matrix cases are documentary durations; without this the streak is unreachable."""
    steps = LONGFORM["jobs"]["build"]["steps"]
    step = next((s for s in steps if "acceptance case" in str(s.get("name", "")).lower()), None)
    assert step is not None, "make_longform.yml records no acceptance case"
    run = str(step["run"])
    assert "production_acceptance.py verdict" in run
    assert step.get("if") == "always()", "a failed documentary build is exactly the row that must be written"
    env = step.get("env") or {}
    assert "job.status" in str(env.get("ACCEPTANCE_VERDICT")), "the verdict must derive from the real job outcome"
    assert "needs.request.outputs.minutes" in str(env.get("TARGET_MINUTES"))
    assert "needs.request.outputs.language" in str(env.get("LONGFORM_LANGUAGE"))
    assert "$ACCEPTANCE_CYCLE" in run and "-z \"$CASE\"" in run, \
        "the step must skip ad-hoc builds and durations outside the matrix instead of inventing case ids"
    # tests/test_documentary_request.py freezes this rule for the whole build job: only the request job may
    # read `inputs.`, because a scheduled or pull-request run has no dispatch inputs and a step that read one
    # directly would silently see an empty value instead of failing loudly.
    assert "inputs." not in str(env), f"{job_id}: the build job must read needs.request.outputs, not inputs."
    assert "needs.request.outputs.acceptance_cycle" in str(env["ACCEPTANCE_CYCLE"])
    build_text = "\n".join(str(s.get("run") or "") + str(s.get("env") or "") for s in LONGFORM["jobs"]["build"]["steps"])
    assert "inputs." not in build_text, "the long-form build job reads a dispatch input directly"


def test_the_documentary_ledger_and_bundle_are_uploaded() -> None:
    uploads = [s for s in LONGFORM["jobs"]["build"]["steps"] if "upload-artifact" in str(s.get("uses", ""))]
    paths = "\n".join(str((s.get("with") or {}).get("path", "")) for s in uploads)
    assert "build/acceptance/" in paths, "documentary acceptance evidence is not retained after the run"


def test_only_dispatch_can_open_an_acceptance_cycle() -> None:
    """A weekly scheduled build must never advance an acceptance streak by itself."""
    inputs = _triggers(LONGFORM)["workflow_dispatch"]["inputs"]
    assert "acceptance_cycle" in inputs, "no explicit acceptance-cycle input"
    assert str(inputs["acceptance_cycle"].get("default")) == "0", "default must be 'not an acceptance cycle'"
    assert _triggers(LONGFORM).get("schedule"), "scheduled builds are expected to exist"
    record = next(s for s in LONGFORM["jobs"]["build"]["steps"] if "acceptance case" in str(s.get("name", "")).lower())
    assert "ACCEPTANCE_CYCLE" in str((record.get("env") or {})), "the record step must read the cycle input"


class _StrictLoader(yaml.SafeLoader):
    """PyYAML's default loader silently keeps the last value of a duplicate key.

    GitHub Actions does not: a workflow with a duplicate mapping key fails to allocate any job at all, and
    the operator sees a red run with zero jobs, no check-run and no annotation -- the least diagnosable
    failure this repository can produce. I shipped exactly that from a copy-pasted upload block, which is
    why this loader guards every workflow file rather than only the two acceptance ones.
    """


def _no_duplicate_keys(loader, node, deep=False):
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(f"duplicate key {key!r} at line {key_node.start_mark.line + 1}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicate_keys)


@pytest.mark.parametrize("path", sorted((ROOT / ".github" / "workflows").glob("*.y*ml")),
                         ids=lambda path: path.name)
def test_no_workflow_file_contains_a_duplicate_mapping_key(path: Path) -> None:
    yaml.load(path.read_text(encoding="utf-8"), Loader=_StrictLoader)


def test_every_acceptance_step_is_a_valid_action_step_shape() -> None:
    """A step dict GitHub doesn't recognise aborts the whole workflow, not just the step."""
    allowed = {"name", "id", "if", "uses", "with", "run", "env", "timeout-minutes",
               "continue-on-error", "shell", "working-directory"}
    for job_id, job in WORKFLOW["jobs"].items():
        assert isinstance(job, dict), f"{job_id} is not a mapping"
        assert "steps" in job or "uses" in job, f"{job_id} declares neither steps nor uses"
        for index, step in enumerate(job.get("steps") or []):
            assert isinstance(step, dict), f"{job_id}[{index}] is not a mapping: {step!r}"
            unexpected = set(step) - allowed
            assert not unexpected, f"{job_id}[{index}] has unknown step keys {unexpected}"
            assert not ("run" in step and "uses" in step), f"{job_id}[{index}] sets both run and uses"


def test_an_independent_qa_step_runs_before_the_verdict_is_recorded() -> None:
    """A pass nobody certified independently is the self-grading this harness exists to prevent.

    Order matters: the verdict is derived from job.status, so if the QA step ran afterwards its failure
    could not influence the row and the ledger would record a green job that never ran the check.
    """
    for job_id in ("general-shorts", "daily-news"):
        names = [str(step.get("name") or "") for step in WORKFLOW["jobs"][job_id]["steps"]]
        qa = [i for i, name in enumerate(names) if "Independent QA" in name]
        recorded = [i for i, name in enumerate(names) if "acceptance verdict" in name.lower()]
        assert qa, f"{job_id}: no independent QA step"
        assert recorded, f"{job_id}: no verdict step"
        assert max(qa) < min(recorded), f"{job_id}: the QA step must precede the verdict recording"
        step = WORKFLOW["jobs"][job_id]["steps"][qa[0]]
        run = str(step["run"])
        assert "scripts/final_video_qa.py" in run, f"{job_id}: not using the repository's independent verifier"
        assert "qa_independent/report.json" in run, f"{job_id}: the report is not where the collector looks"
        assert "if" in step and "always()" in str(step["if"]), f"{job_id}: QA must run even when a step failed"


# ``python - <<'PY' | tee log`` is used in these workflows, so anything up to the newline after the
# delimiter is allowed -- requiring a bare newline silently skipped those steps, which a mutation exposed.
BASH_RE = re.compile(r"python(?:3)? - <<'PY'[^\n]*\n(.*?)\n[ \t]*PY\b", re.S)


def _dedent(body: str) -> str:
    lines = [line for line in body.split("\n") if line.strip()]
    indent = min(len(line) - len(line.lstrip()) for line in lines) if lines else 0
    return "\n".join(line[indent:] if line.strip() else line for line in body.split("\n"))


@pytest.mark.parametrize("job_id", sorted(WORKFLOW["jobs"]))
def test_every_step_script_is_valid_bash_and_its_embedded_python_compiles(job_id: str) -> None:
    """A step whose shell quoting broke costs a full CI cycle here, so it is compiled before push.

    GitHub Actions does not report these as annotation-bearing failures: the workflow is rejected, the run
    allocates zero jobs, and the operator sees one red cross with nothing to read. ``bash -n`` and
    ``ast.parse`` catch the same defects offline.
    """
    import ast
    import subprocess

    for index, step in enumerate(WORKFLOW["jobs"][job_id]["steps"]):
        script = str(step.get("run") or "")
        if not script:
            continue
        label = f"{job_id}[{index}] {step.get('name') or step.get('uses')}"
        checked = False
        for match in BASH_RE.finditer(script):
            try:
                ast.parse(_dedent(match.group(1)))
            except SyntaxError as exc:
                raise AssertionError(f"{label}: embedded python heredoc does not compile: {exc}") from exc
            checked = True
        quoted = script.count('python -c ')
        assert quoted == 0 or checked, f"{label}: inline python needs a compile check or a heredoc"
        bash = subprocess.run(["bash", "-n"], input=script, capture_output=True, text=True, check=False)
        assert bash.returncode == 0, f"{label}: invalid bash: {bash.stderr.strip()[:300]}"


def test_a_workflow_with_non_dispatch_triggers_resolves_inputs_in_one_job() -> None:
    """``inputs.`` is empty on a scheduled or pull-request run, so only the resolver job may read it.

    phase8-acceptance.yml is workflow_dispatch-only, which is why reading ``inputs.cycle`` anywhere in it is
    correct; make_longform.yml also runs weekly, so a step there that read ``inputs.`` directly would see an
    empty string and silently mis-record a case rather than fail. That asymmetry is the rule being pinned.
    """
    assert set(_triggers(WORKFLOW)) == {"workflow_dispatch"}, (
        "phase8-acceptance gained a trigger; steps reading inputs. must then go through a resolver job")
    longform_triggers = set(_triggers(LONGFORM))
    assert longform_triggers - {"workflow_dispatch"}, (
        "the long-form rule below only matters while that workflow has non-dispatch triggers")
    resolver_outputs = set(LONGFORM["jobs"]["request"].get("outputs") or {})
    for field in ("minutes", "language", "acceptance_cycle"):
        assert field in resolver_outputs, f"the resolver job does not output {field}"
    for job_id, job in LONGFORM["jobs"].items():
        if job_id == "request":
            continue
        for index, step in enumerate(job["steps"]):
            blob = str(step.get("run") or "") + str(step.get("env") or "")
            for match in re.finditer(r"inputs\.([a-z_]+)", blob):
                raise AssertionError(
                    f"{job_id}[{index}] reads dispatch input {match.group(1)!r} directly; a scheduled run "
                    f"would see an empty value -- expose it as needs.request.outputs.{match.group(1)}")



def test_the_recovery_pass_runs_and_reports_before_independent_qa() -> None:
    """Mission 13: repair must run, its report must survive the runner, and QA must see the repaired bytes.

    The documentary job reaches the loop through scripts/build_with_recovery.py; the Shorts/News jobs reached
    neither, which is why a clean Shorts build had no repair history to submit. This pins the ordering so the
    evidence cannot be produced after the artifact it describes has already been certified.
    """
    for job_id in ("general-shorts", "daily-news"):
        names = [str(step.get("name") or "") for step in WORKFLOW["jobs"][job_id]["steps"]]
        repair = [i for i, name in enumerate(names) if "self-recovery pass" in name]
        qa = [i for i, name in enumerate(names) if "Independent QA" in name]
        assert repair, f"{job_id}: no self-recovery pass step"
        assert max(repair) < min(qa), f"{job_id}: independent QA would certify pre-repair bytes"
        step = WORKFLOW["jobs"][job_id]["steps"][repair[0]]
        run = str(step["run"])
        assert "scripts/scene_repair.py" in run, f"{job_id}: not calling the production repair entry point"
        assert "--json-out" in run and "recovery_report.json" in run, f"{job_id}: no repair report is retained"
        assert "always()" in str(step.get("if")), f"{job_id}: a build that failed still needs its repair record"


def test_the_recovery_pass_repairs_the_package_that_gets_certified() -> None:
    """Repair and QA must act on the same directory, or the repair verdict describes nothing shipped.

    Cycle 2 (run 52248052545) is the evidence: the same artifact read as INDEPENDENT_QA critical=0 through
    shared_review_package while ACCEPTANCE_REPAIR still reported binding_mismatch and "mandatory gate
    'artifact_binding' could not be evaluated", because the repair step was pointed at build/job_* -- the
    engine scratch directory, which holds no production_manifest.json. The engine directory stays a labelled
    fallback so a build that never packaged still gets a repair record.
    """
    for job in ("general-shorts", "daily-news"):
        steps = WORKFLOW["jobs"][job]["steps"]
        repair = [s for s in steps if "self-recovery pass" in (s.get("name") or "")]
        assert len(repair) == 1, job
        run = str(repair[0]["run"])
        assert 'build -type d -name shared_review_package' in run, f"{job}: recovery does not locate the package"
        assert 'scene_repair.py "$TARGET"' in run, f"{job}: recovery is not pointed at the resolved target"
        assert "engine directory (no review package exists yet)" in run, \
            f"{job}: the engine-dir fallback must be labelled, not silent"
        assert "JOB_DIR=$(ls -d build/job_* 2>/dev/null | tail -n 1 || true)\n          if" not in run, \
            f"{job}: the engine directory must not be the primary repair target"


def _qa_step_runs(job: str) -> str:
    steps = WORKFLOW["jobs"][job]["steps"]
    matches = [s["run"] for s in steps if "Independent QA" in (s.get("name") or "")]
    assert len(matches) == 1, (job, len(matches))
    return matches[0]


def test_independent_qa_certifies_the_artifact_the_manifest_binds(tmp_path=None) -> None:
    """The file handed to the verifier must come from production_manifest.json, not from a size race.

    Run 52243605853 selected the largest .mp4 under the case directory. Packaging renames the delivered video
    to video.mp4 while the engine-named copy stays beside it, so the size race certified a file the manifest
    never bound, and independent QA reported "the manifest's SHA-256 does not match the file being validated"
    and "recorded byte size differs from the file on disk" as critical findings about a healthy artifact.
    A harness that manufactures production defects is as harmful as one that hides them, so the pairing is
    now structural: resolve the package, then resolve the video the package names, and fail if it is absent.
    """
    for job in ("general-shorts", "daily-news"):
        run = _qa_step_runs(job)
        assert "-name '*.mp4'" not in run, f"{job}: QA still picks the video by a file-size race"
        assert 'production_manifest.json' in run, f"{job}: QA does not read the manifest to find the artifact"
        assert run.index('PKG_DIR=""') < run.index("VIDEO=$(python"), \
            f"{job}: the package must be resolved before the artifact is read out of it"
        assert "names a video that is not on disk" in run, \
            f"{job}: an unbound artifact must abort the step instead of falling back to a guess"
        assert "certifying $VIDEO against package $PKG_DIR" in run, \
            f"{job}: the pairing actually certified must be legible in the log"



def test_independent_qa_is_judged_by_the_gates_own_disqualification_predicate() -> None:
    """The CI step must not invent a stricter verdict than the gate it invokes.

    src/final_video_qa.py documents WARN as "the gate ran and found something that must be seen but is not
    disqualifying" and derives publish_allowed = not (blocking or hard_unverified). Asserting
    status == "PASS" replaced that contract with an undocumented second gate, and it cost real evidence:
    SH-30-EN measured a CLEAN recovery report (certified=True), critical=0, publish_allowed=True and a PASS
    case verdict, yet the ledger recorded the case FAILED. FAIL/UNVERIFIED stay fatal, blocking findings stay
    fatal, publish_allowed stays mandatory -- but advisory findings are now recorded as an annotation so a
    reviewer sees them instead of losing the run to them.
    """
    for job in ("general-shorts", "daily-news"):
        run = _qa_step_runs(job)
        assert 'report.get("status") == "PASS"' not in run, f"{job}: the strict-PASS literal is back"
        assert 'not in ("FAIL", "UNVERIFIED")' in run, f"{job}: FAIL/UNVERIFIED are not disqualifying"
        assert "assert not blocking" in run, f"{job}: blocking findings are not fatal"
        assert 'assert report.get("publish_allowed")' in run, f"{job}: publish_allowed is not enforced"
        assert "INDEPENDENT_QA advisory gates=" in run, f"{job}: advisory findings are dropped silently"


def test_every_render_budget_fits_inside_its_job_ceiling() -> None:
    """A renderer allowed more wall clock than its job owns produces a kill, not a verdict.

    Cycle 3 failed every Shorts case with "Isolated renderer exceeded its time budget" while the job had
    minutes still unspent, because src/code_video_isolation.py bounded a whole pipeline with a flat 900 s --
    less than the 3600 s core.ffmpeg_utils.render_timeout() grants a single FFmpeg render. The fix made the
    budget workload-derived and operator-configurable; this pins the relationship so neither number can drift
    past the other again, and reserves headroom for packaging, the recovery pass and independent QA.
    """
    for job_id in ("general-shorts", "daily-news"):
        job = WORKFLOW["jobs"][job_id]
        env, ceiling = job["env"], job["timeout-minutes"] * 60
        assert "ISOLATED_RENDERER_TIMEOUT_SECONDS" in env, f"{job_id}: render budget is not declared in CI"
        render = int(env["ISOLATED_RENDERER_TIMEOUT_SECONDS"])
        assert 0 < render < ceiling, f"{job_id}: {render}s render budget vs {ceiling}s job ceiling"
        # Headroom for the steps that follow the render.
        assert ceiling - render >= 600, f"{job_id}: no room left to package, repair and re-measure"
        for name in ("FFMPEG_TIMEOUT_SECONDS", "EXTERNAL_TOOL_TIMEOUT_SECONDS"):
            assert int(env[name]) <= ceiling, f"{job_id}: {name} can outlive its job"
        assert int(env["FFMPEG_TIMEOUT_SECONDS"]) <= render, \
            f"{job_id}: a single render may not be allowed more than the whole pipeline is granted"


def test_the_acceptance_harness_forwards_timeout_policy_to_the_renderer() -> None:
    """studio_original_shorts builds a restricted child env; timeout policy has to survive the filter.

    Without these names the child inherits the parent's ceiling but re-defaults its inner timeouts, so the
    inner limit fires first and the log blames a stage that was not at fault.
    """
    source = (ROOT / "src" / "studio_original_shorts.py").read_text(encoding="utf-8")
    for name in ("ISOLATED_RENDERER_TIMEOUT_SECONDS", "FFMPEG_TIMEOUT_SECONDS",
                 "EXTERNAL_TOOL_TIMEOUT_SECONDS"):
        assert f'"{name}"' in source, f"{name} is not in the allowlist"
    assert "timeout=900" not in source, "the flat 900 s literal must not come back"
    assert "timeout=render_budget" in source, "the derived budget is not actually used"


def _news_step(doc_job: str, probe: str) -> str:
    matches = [str(s.get("run") or "") for s in WORKFLOW["jobs"][doc_job]["steps"]
               if probe in str(s.get("name") or "")]
    assert len(matches) == 1, (doc_job, probe, len(matches))
    return matches[0]


def test_the_news_job_runs_the_technical_qa_and_packaging_chain_it_requires() -> None:
    """scripts/package_daily_news_review.py was reachable only from tests, so no news package ever existed.

    Run 52260135120 measured the consequence: "no shared review package (production_manifest.json) found",
    ACCEPTANCE_REPAIR skipped, and missing=visual_asset_manifest,independent_qa_report,execution_logs. The
    render itself succeeded -- the job simply never packaged it. The chain now mirrors
    news-short-review-render.yml (the production path) instead of inventing a second one: technical QA ->
    boundary assertion -> packaging -> package validation, strictly before the recovery pass and QA.
    """
    names = [str(s.get("name") or "") for s in WORKFLOW["jobs"]["daily-news"]["steps"]]
    tech = [k for k, n in enumerate(names) if "news technical QA" in n]
    pack = [k for k, n in enumerate(names) if "daily-news review package" in n]
    verify = [k for k, n in enumerate(names) if "Verify the case" in n]
    repair = [k for k, n in enumerate(names) if "self-recovery pass" in n]
    qa = [k for k, n in enumerate(names) if "Independent QA" in n]
    assert tech and pack, names
    assert max(tech) < min(pack) < min(verify) < min(repair) < min(qa), \
        f"chain must run QA -> package -> verify -> repair -> independent QA: {list(zip(names, range(len(names))))}"

    tech_run = _news_step("daily-news", "news technical QA")
    assert "scripts/qa_news_short.py" in tech_run, "not calling the repository's news technical QA entry point"
    for flag in ("--manifest", "--report"):
        assert flag in tech_run, f"qa_news_short.py {flag} is not passed"
    assert "review_short.mp4" in tech_run, "the packaged artifact must be the delivered review copy"
    # The release boundary is asserted, not assumed: acceptance must never produce a publish-ready news run.
    assert "publication_ready" in tech_run and "human_review_required" in tech_run, \
        "the mandatory human-review boundary is not checked"
    assert 'report.get("status") == "FAIL"' in tech_run, "technical QA failures are not treated as defects"

    pack_run = _news_step("daily-news", "daily-news review package")
    assert "scripts/package_daily_news_review.py" in pack_run, "the news packager is still never invoked"
    for flag in ("--script", "--render-dir", "--qa-report", "--output-dir"):
        assert flag in pack_run, f"package_daily_news_review.py {flag} is not passed"
    assert "scripts/validate_review_package.py" in pack_run, "the package is never validated"
    assert "NEWS_TECHNICAL_QA_FAILED" in _news_step("daily-news", "news technical QA"), \
        "a failing gate must leave its evidence in the run, not only in a transient step log"
    assert "shared_review_package" in pack_run, \
        "the package must land where the recovery pass and independent QA already look for it"
    assert "wrote no package_summary.json" in pack_run, "a silent packaging failure would pass unnoticed"
