"""Tests for the production-acceptance harness itself.

These are the guard rails that make a "ready" claim mean something, so the tests are written to attack them:
can a blocked case be counted as a pass, can a streak survive a production change, can a verdict exist
without evidence, can the consecutive-cycle count be typed in by hand? Every one of those must be refused.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import production_acceptance as pa
from scripts.phase8_cases import case_id as phase8_case_id

MATRIX_IDS = [row["id"] for row in pa.MATRIX_24]


# --- the matrix definition -----------------------------------------------------------------------

def test_the_matrix_is_exactly_the_twenty_four_cases_the_mission_defines() -> None:
    """6 General Shorts + 6 Daily News + 12 Documentary; 3 languages x 2 durations, 3 x 4 lengths."""
    by_pipeline: dict[str, list[dict]] = {}
    for row in pa.MATRIX_24:
        by_pipeline.setdefault(row["pipeline"], []).append(row)
    assert len(pa.MATRIX_24) == 24 and len(set(MATRIX_IDS)) == 24
    assert {len(v) for v in by_pipeline.values()} == {6, 6, 12}
    for pipeline in ("general_shorts", "daily_news"):
        durations = sorted({row["target_seconds"] for row in by_pipeline[pipeline]})
        assert durations == [30.0, 60.0], pipeline
        assert sorted(row["language"] for row in by_pipeline[pipeline]) == \
            ["english", "english", "hindi", "hindi", "hinglish", "hinglish"]
    documentary = sorted({row["target_seconds"] for row in by_pipeline["documentary"]})
    assert documentary == [300.0, 600.0, 1200.0, 1800.0], "5/10/20/30 minutes, not the legacy 15-minute spec"


def test_matrix_ids_are_the_same_ids_the_phase8_harness_emits() -> None:
    """Two spellings of one case id is how a matrix quietly loses cases."""
    assert phase8_case_id("SH", 30, "english") == "SH-30-EN" in MATRIX_IDS
    assert phase8_case_id("SH", 60, "hinglish") in MATRIX_IDS
    assert phase8_case_id("NW", 30, "hindi") in MATRIX_IDS
    assert pa.documentary_case_id(10, "hinglish") == "DC-10m-HG" in MATRIX_IDS


def test_the_nine_live_cases_cover_every_pipeline_and_language() -> None:
    assert len(pa.LIVE_9) == 9
    for pipeline in pa.PIPELINES:
        rows = [row for row in pa.LIVE_9 if row["pipeline"] == pipeline]
        assert len(rows) == 3, pipeline
        assert sorted(row["language"] for row in rows) == ["english", "hindi", "hinglish"]


def test_the_stated_execution_target_is_eighty_one() -> None:
    report = pa.evaluate(rows=[])
    assert report["matrix"]["executions_required"] == 24 * 3 + 9 == 81


# --- verdict integrity -------------------------------------------------------------------------

def test_a_blocked_verdict_requires_a_known_code_and_measured_evidence(tmp_path: Path) -> None:
    """The difference between an infrastructure limit and an excuse is that the limit can be shown."""
    ledger = tmp_path / pa.LEDGER_NAME
    with pytest.raises(ValueError, match="BLOCKED requires one of"):
        pa.record_case(ledger, case="SH-30-EN", cycle=1, verdict=pa.BLOCKED, commit_sha="a",
                       blocker_code="machine_said_no", blocker_evidence="curl failed")
    with pytest.raises(ValueError, match="measured evidence"):
        pa.record_case(ledger, case="SH-30-EN", cycle=1, verdict=pa.BLOCKED, commit_sha="a",
                       blocker_code="egress_blocked", blocker_evidence="   ")
    assert not ledger.exists(), "a refused record must not reach the ledger at all"


def test_an_unknown_case_id_cannot_be_recorded(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown acceptance case"):
        pa.record_case(tmp_path / pa.LEDGER_NAME, case="SH-45-XX", cycle=1, verdict=pa.PASSED,
                       commit_sha="a")


def test_a_pass_without_evidence_is_downgraded_rather_than_trusted(tmp_path: Path) -> None:
    empty = tmp_path / "case_empty"
    empty.mkdir()
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="SH-30-EN", cycle=1, verdict=pa.PASSED,
                         commit_sha="a" * 40, case_dir=empty)
    assert row["verdict"] == pa.PENDING
    assert "required evidence missing" in row["detail"]
    report = pa.evaluate(rows=[row])
    case_row = [entry for entry in report["cases"] if entry["id"] == "SH-30-EN"][0]
    assert case_row["verdict"] == pa.PENDING
    assert "SH-30-EN" not in [entry["id"] for entry in report["cases"] if entry["verdict"] == pa.PASSED]


def _write_full_evidence(case_dir: Path) -> None:
    """Create every mandatory artefact, the way a real case directory looks on success."""
    (case_dir / "evidence").mkdir(parents=True, exist_ok=True)
    (case_dir / "shared_review_package").mkdir(parents=True, exist_ok=True)
    for _key, patterns, required in pa.EVIDENCE_ITEMS:
        if not required:
            continue
        relative = patterns[0].replace("*", "x")   # the canonical bundle name
        target = case_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.suffix == ".mp4":
            target.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"r" * 4096)
        elif target.name.endswith((".json", ".jsonl")):
            target.write_text(json.dumps({"written_by": "test"}), encoding="utf-8")
        else:
            target.write_text("measured\n", encoding="utf-8")


def test_complete_evidence_keeps_the_pass_and_is_hashed(tmp_path: Path) -> None:
    case_dir = tmp_path / "case_full"
    case_dir.mkdir()
    _write_full_evidence(case_dir)
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="SH-60-HI", cycle=1, verdict=pa.PASSED,
                         commit_sha="b" * 40, case_dir=case_dir, measured_seconds=61.4)
    assert row["verdict"] == pa.PASSED
    assert row["target_seconds"] == 60.0
    verified = pa.verify_evidence(case_dir)
    assert verified["complete"] and not verified["missing_required"]
    for key in ("commit_sha", "rendered_video", "independent_qa_report", "repair_history"):
        entry = verified["evidence"][key]
        assert len(entry["sha256"]) == 64 and entry["bytes"] > 0, key


def test_an_empty_artefact_is_not_evidence(tmp_path: Path) -> None:
    """Touching a file is the cheapest way to satisfy a checklist, so a zero-byte artefact is a miss.

    The check is on content length, not on the name existing: this is the same class of shortcut as
    writing an empty QA report to make a gate look like it ran.
    """
    case_dir = tmp_path / "case_hollow"
    _write_full_evidence(case_dir)
    (case_dir / "evidence" / "independent_qa_report.json").write_text("", encoding="utf-8")
    (case_dir / "hollow.mp4").write_bytes(b"")   # a zero-byte video must not satisfy the render item
    verified = pa.verify_evidence(case_dir)
    assert verified["complete"] is False
    assert "independent_qa_report" in verified["empty_required"]
    assert "independent_qa_report" in verified["missing_required"]
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="SH-60-HI", cycle=1, verdict=pa.PASSED,
                         commit_sha="a" * 40, case_dir=case_dir)
    assert row["verdict"] == pa.PENDING, "a hollow artefact must not be able to carry a pass"


# --- the revision rule ---------------------------------------------------------------------------

def _synthetic_root(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    (root / "core").mkdir(parents=True)
    (root / "docs").mkdir(parents=True)
    (root / "core" / "engine.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "docs" / "NOTE.md").write_text("original\n", encoding="utf-8")
    return root


def test_a_docs_only_change_preserves_the_streak_but_a_production_change_breaks_it(tmp_path: Path) -> None:
    root = _synthetic_root(tmp_path)
    first = pa.production_code_digest(root)["digest"]
    (root / "docs" / "NOTE.md").write_text("reworded, no behaviour change\n", encoding="utf-8")
    assert pa.production_code_digest(root)["digest"] == first, "editing prose must not reset acceptance"
    (root / "core" / "engine.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert pa.production_code_digest(root)["digest"] != first, "editing the engine must reset acceptance"


def _green_cycle_rows(cycle: int, digest: str) -> list[dict]:
    return [{"case": row["id"], "cycle": cycle, "verdict": pa.PASSED, "kind": "deterministic",
             "pipeline": row["pipeline"], "digest": digest, "commit_sha": "c" * 40}
            for row in pa.MATRIX_24]


def test_consecutive_cycles_are_derived_from_the_ledger_and_cannot_be_claimed(tmp_path: Path) -> None:
    """The old evaluator took consecutive_passes as an argument. Here the only input is recorded evidence."""
    digest = pa.production_code_digest()["digest"]
    rows = _green_cycle_rows(1, digest) + _green_cycle_rows(2, digest) + _green_cycle_rows(3, digest)
    derived = pa.derive_cycles(rows)
    assert derived["consecutive_qualified_cycles"] == 3
    assert all(entry["qualified"] for entry in derived["cycles"])
    assert pa.evaluate(rows=rows)["counts"][pa.PASSED] >= 24


def test_a_production_change_between_cycles_restarts_the_count(tmp_path: Path) -> None:
    d1 = pa.production_code_digest()["digest"]
    d2 = "0" * 64
    derived = pa.derive_cycles(_green_cycle_rows(1, d1) + _green_cycle_rows(2, d1)
                               + _green_cycle_rows(3, d2))
    assert derived["consecutive_qualified_cycles"] == 1, "the streak must restart at the changed cycle"
    assert "changed" in derived["first_unqualified_reason"] or derived["cycles"][-1]["digests"] == [d2]


def test_a_cycle_with_one_blocked_case_is_not_qualified(tmp_path: Path) -> None:
    digest = pa.production_code_digest()["digest"]
    rows = _green_cycle_rows(1, digest)
    rows = [row for row in rows if row["case"] != "SH-30-HG"]
    rows.append({"case": "SH-30-HG", "cycle": 1, "verdict": pa.BLOCKED, "kind": "deterministic",
                 "pipeline": "general_shorts", "digest": digest, "commit_sha": "c" * 40,
                 "blocker_code": "provider_unreachable",
                 "blocker_evidence": "speech.platform.bing.com:443 TCP connect refused (preflight)"})
    derived = pa.derive_cycles(rows)
    assert derived["cycles"][0]["qualified"] is False
    assert derived["consecutive_qualified_cycles"] == 0
    assert derived["cycles"][0]["blocked"] == ["SH-30-HG"]


def test_a_repeated_run_of_the_same_case_supersedes_the_earlier_attempt() -> None:
    digest = pa.production_code_digest()["digest"]
    rows = _green_cycle_rows(1, digest)
    rows.append({"case": "SH-30-EN", "cycle": 1, "verdict": pa.FAILED, "kind": "deterministic",
                 "pipeline": "general_shorts", "digest": digest, "commit_sha": "c" * 40,
                 "recorded_at": "2026-12-28T00:00:00Z"})
    rows.append({"case": "SH-30-EN", "cycle": 1, "verdict": pa.PASSED, "kind": "deterministic",
                 "pipeline": "general_shorts", "digest": digest, "commit_sha": "c" * 40,
                 "recorded_at": "2026-12-28T01:00:00Z"})
    derived = pa.derive_cycles(rows)
    assert derived["cycles"][0]["qualified"] is True, "a fixed re-run should not be held against the cycle"
    assert derived["consecutive_qualified_cycles"] == 1


# --- readiness -----------------------------------------------------------------------------------

def test_certified_ready_is_false_without_the_live_cases(tmp_path: Path) -> None:
    digest = pa.production_code_digest()["digest"]
    rows = _green_cycle_rows(1, digest) + _green_cycle_rows(2, digest) + _green_cycle_rows(3, digest)
    report = pa.evaluate(rows=rows)
    assert report["certified_ready"] is False
    assert any("live end-to-end" in blocker for blocker in report["blockers"])


def test_an_empty_ledger_reports_not_run_and_never_ready(tmp_path: Path) -> None:
    report = pa.evaluate(rows=[])
    assert report["counts"][pa.NOT_RUN] == len(pa.ALL_CASES)
    assert report["counts"][pa.PASSED] == 0
    assert report["certified_ready"] is False
    assert report["blocked_cases"] == []


def test_blocked_cases_are_listed_separately_and_do_not_become_passes(tmp_path: Path) -> None:
    rows = [{"case": "SH-30-EN", "cycle": 1, "verdict": pa.BLOCKED, "kind": "deterministic",
             "pipeline": "general_shorts", "digest": "d", "commit_sha": "e" * 40,
             "blocker_code": "egress_blocked",
             "blocker_evidence": "probe: speech.platform.bing.com unreachable (000)"}]
    report = pa.evaluate(rows=rows)
    assert report["counts"][pa.BLOCKED] == 1 and report["counts"][pa.PASSED] == 0
    assert report["blocked_cases"][0]["blocker_code"] == "egress_blocked"
    assert report["certified_ready"] is False
    assert "blocked" in pa.render_markdown(report).lower()


def test_the_report_documents_pipeline_coverage_and_the_blocker_list() -> None:
    report = pa.evaluate(rows=[])
    markdown = pa.render_markdown(report)
    for section in ("## Pipelines", "## Cases", "## What still blocks certification"):
        assert section in markdown
    for pipeline in pa.PIPELINES:
        assert pipeline in markdown


# --- preflight -----------------------------------------------------------------------------------

def test_preflight_reports_measured_facts_not_assumptions(tmp_path: Path) -> None:
    result = pa.probe_providers(timeout=1.0, hosts={"definitely_not_real": "host.invalid"})
    assert result["providers"]["definitely_not_real"]["reachable"] is False
    assert "error" in result["providers"]["definitely_not_real"], "the failure reason must be recorded"
    assert set(result["credentials"]) == set(pa.CREDENTIAL_ENV)
    assert all(isinstance(value, bool) for value in result["credentials"].values()), \
        "credential presence is a boolean; values are never read or reported"
    assert result["tools"]["python3"]["found"] is True


def test_every_recorded_verdict_carries_the_revision_it_was_measured_on(tmp_path: Path) -> None:
    digest = pa.production_code_digest()
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="DC-5m-EN", cycle=1, verdict=pa.FAILED,
                         commit_sha="f" * 40, detail="duration gate missed", digest=digest)
    assert row["digest"] == digest["digest"] and row["commit_sha"] == "f" * 40
    assert (tmp_path / pa.LEDGER_NAME).read_text(encoding="utf-8").count("\n") == 1


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# --- evidence collection (the part that runs in CI) -----------------------------------------------

def _synthetic_build(tmp_path: Path) -> Path:
    build = tmp_path / "build" / "job_9"
    (build / "shared_review_package").mkdir(parents=True)
    (build / "reviewed_script.json").write_text(json.dumps({"scenes": []}), encoding="utf-8")
    (build / "narration_scenes.json").write_text(json.dumps([{"scene_id": "s1"}]), encoding="utf-8")
    (build / "timeline.json").write_text(json.dumps({"cuts": []}), encoding="utf-8")
    (build / "visual_asset_manifest.json").write_text(json.dumps({"assets": []}), encoding="utf-8")
    (build / "recovery_report.json").write_text(json.dumps({"status": "REPAIRED"}), encoding="utf-8")
    (build / "run.log").write_text("stage=render ok\n", encoding="utf-8")
    (build / "shared_review_package" / "final_video_qa.json").write_text(
        json.dumps({"status": "PASS", "publish_allowed": True}), encoding="utf-8")
    (build / "short.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * 2048)
    return build


def test_collect_assembles_the_bundle_from_real_pipeline_paths(tmp_path: Path, monkeypatch) -> None:
    build = _synthetic_build(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    summary = pa.collect_case_evidence("SH-30-EN", tmp_path / "bundle", [build],
                                       video=build / "short.mp4", measured_seconds=31.2,
                                       verdict=pa.PASSED, git_sha="a" * 40)
    verification = summary["verification"]
    assert verification["complete"], f"missing required: {verification['missing_required']}"
    for key in ("narration", "timeline", "visual_asset_manifest", "repair_history",
                "independent_qa_report", "execution_logs"):
        assert key in summary["copied"], key
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="SH-30-EN", cycle=1, verdict=pa.PASSED,
                         commit_sha="a" * 40, case_dir=tmp_path / "bundle", measured_seconds=31.2)
    assert row["verdict"] == pa.PASSED, "a real bundle must survive the downgrade check"


def test_collect_never_captures_provider_credentials(tmp_path: Path, monkeypatch) -> None:
    """CI hands these jobs live keys. An env dump into a retained artifact would be a leak, so the
    allowlist is a security boundary and this test is the reason it stays one."""
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-value")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "also-secret")
    monkeypatch.setenv("TTS_ENGINE", "edge")
    bundle = tmp_path / "bundle"
    pa.collect_case_evidence("NW-60-HI", bundle, [_synthetic_build(tmp_path)], git_sha="b" * 40)
    text = (bundle / "evidence" / "configuration.json").read_text(encoding="utf-8")
    assert "super-secret-value" not in text and "also-secret" not in text
    captured = json.loads(text)["environment"]
    assert captured.get("TTS_ENGINE") == "edge", "the allowlisted operational settings must still be kept"
    assert not [key for key in captured if pa.SECRET_LOOKALIKES.search(key)]


def test_collect_refuses_an_unknown_case_and_records_the_missing_evidence(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown acceptance case"):
        pa.collect_case_evidence("NOPE-1", tmp_path / "bundle", [], git_sha="c" * 40)
    summary = pa.collect_case_evidence("DC-30m-HG", tmp_path / "bare", [], git_sha="c" * 40)
    assert not summary["verification"]["complete"]
    assert "rendered_video" in summary["verification"]["missing_required"]


def test_the_bundle_is_a_copy_not_a_pointer_into_the_working_tree(tmp_path: Path) -> None:
    build = _synthetic_build(tmp_path)
    bundle = tmp_path / "bundle"
    pa.collect_case_evidence("SH-60-EN", bundle, [build], video=build / "short.mp4", git_sha="d" * 40)
    assert (bundle / "evidence" / "timeline.json").is_file()
    (build / "timeline.json").write_text(json.dumps({"cuts": ["mutated later"]}), encoding="utf-8")
    assert "mutated" not in (bundle / "evidence" / "timeline.json").read_text(encoding="utf-8"), \
        "evidence must not change when the build directory is reused"


def test_the_ci_entry_point_writes_the_ledger_and_the_annotation(tmp_path: Path, capsys) -> None:
    """CI is the only place the matrix can run, and this sandbox cannot read CI logs.

    So the annotation line is the evidence channel: it must be produced by the same call that writes the
    ledger row, or the two can disagree and the readable one becomes the fiction.
    """
    build = _synthetic_build(tmp_path)
    result = tmp_path / "result.json"
    result.write_text(json.dumps({"measured_seconds": 30.9, "detail": "within band"}), encoding="utf-8")
    ledger = tmp_path / pa.LEDGER_NAME
    out = pa.record_verdict(ledger, case="SH-30-EN", cycle=1, verdict=pa.PASSED, build_dirs=[build],
                           bundle=tmp_path / "bundle", commit_sha="a" * 40, result_json=result)
    row = json.loads(ledger.read_text(encoding="utf-8").strip())
    assert row["verdict"] == pa.PASSED and row["measured_seconds"] == 30.9
    assert row["case"] == "SH-30-EN" and row["cycle"] == 1
    assert out["evidence"]["verification"]["complete"] is True
    printed = capsys.readouterr().out
    assert "::notice::ACCEPTANCE_CASE id=SH-30-EN cycle=1 verdict=PASSED" in printed
    assert "evidence_missing=-" in printed, "a complete bundle must not warn about its evidence"


def test_the_ci_entry_point_reports_incomplete_evidence_instead_of_hiding_it(tmp_path: Path, capsys) -> None:
    """A passing case that lost its QA report is a gap in the record, and the record has to say so."""
    empty_build = tmp_path / "nothing_here"
    empty_build.mkdir()
    ledger = tmp_path / pa.LEDGER_NAME
    out = pa.record_verdict(ledger, case="NW-60-HG", cycle=2, verdict=pa.PASSED,
                           build_dirs=[empty_build], bundle=tmp_path / "bundle", commit_sha="b" * 40)
    assert out["ledger_row"]["verdict"] == pa.PENDING
    printed = capsys.readouterr().out
    assert "::warning::ACCEPTANCE_EVIDENCE case=NW-60-HG" in printed
    assert "verdict=PENDING_MEASUREMENTS" in printed


def test_a_blocked_ci_case_records_the_measurement_that_blocked_it(tmp_path: Path, capsys) -> None:
    ledger = tmp_path / pa.LEDGER_NAME
    pa.record_verdict(ledger, case="DC-20m-EN", cycle=1, verdict=pa.BLOCKED, build_dirs=[],
                     bundle=tmp_path / "bundle", commit_sha="c" * 40,
                     blocker_code="provider_quota_exhausted",
                     blocker_evidence="429 from provider on 3 consecutive attempts (run 12345)")
    row = json.loads(ledger.read_text(encoding="utf-8").strip())
    assert row["verdict"] == pa.BLOCKED and row["blocker_code"] == "provider_quota_exhausted"
    assert "blocker=provider_quota_exhausted" in capsys.readouterr().out

def test_documentary_case_id_refuses_durations_outside_the_matrix() -> None:
    """make_longform accepts 5/10/15/18/20/22/25/28/30 min but the matrix fixes four of them.

    Inventing an id for 22 minutes would silently widen the matrix and make "24/24" mean something
    different on every run, so the helper must return an empty id and let the caller skip the row.
    """
    assert pa.documentary_case_id(20, "hinglish") == "DC-20m-HG"
    assert pa.documentary_case_id("10", "english") == "DC-10m-EN"
    for minutes in (15, 18, 22, 25, 28, 0, 99, None, "twenty"):
        assert pa.documentary_case_id(minutes, "english") == "", minutes
    assert pa.documentary_case_id(10, "tamil") == ""
    matrix_ids = {row["id"] for row in pa.MATRIX_24 if row["pipeline"] == "documentary"}
    assert len(matrix_ids) == 12, matrix_ids
    assert all(pa.documentary_case_id(m, lang) in matrix_ids
               for m in pa.MATRIX_DOCUMENTARY_MINUTES for lang in pa.LANGUAGES)


def test_a_render_of_the_wrong_length_cannot_be_a_pass(tmp_path: Path) -> None:
    """A green documentary job that delivered 12 seconds of a 10-minute brief is a defect, not a pass.

    ``make_longform.yml`` has no inline duration assertion the way the phase8 jobs do, so without this gate
    any non-empty MP4 would satisfy the ledger.
    """
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="DC-10m-HI", cycle=1, verdict=pa.PASSED,
                         commit_sha="c" * 40, measured_seconds=12.0)
    assert row["verdict"] == pa.FAILED
    assert "600s" in row["detail"] and "band 450-750s" in row["detail"]
    assert row["target_seconds"] == 600.0


def test_a_pass_inside_the_band_still_passes(tmp_path: Path) -> None:
    for case, measured in (("SH-30-EN", 31.2), ("NW-60-HG", 55.4), ("DC-20m-EN", 1210.0)):
        row = pa.record_case(tmp_path / pa.LEDGER_NAME, case=case, cycle=1, verdict=pa.PASSED,
                             commit_sha="d" * 40, measured_seconds=measured)
        assert row["verdict"] == pa.PASSED, (case, measured, row["detail"])


def test_a_deterministic_pass_without_a_measured_runtime_is_pending(tmp_path: Path) -> None:
    """Duration is mandatory evidence: an unmeasured render proves nothing about the delivered length."""
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="SH-30-EN", cycle=1, verdict=pa.PASSED,
                         commit_sha="e" * 40)
    assert row["verdict"] == pa.PENDING
    assert "no measured runtime" in row["detail"]


def test_live_cases_are_not_band_gated_but_deterministic_ones_are(tmp_path: Path) -> None:
    """Reliability scenarios (an outage replay, a resumed checkpoint) legitimately have no single render."""
    live = pa.record_case(tmp_path / pa.LEDGER_NAME, case="LIVE-DC-EN", cycle=1, verdict=pa.PASSED,
                          commit_sha="f" * 40)
    assert live["verdict"] == pa.PASSED, live["detail"]
    deterministic = pa.record_case(tmp_path / pa.LEDGER_NAME, case="DC-5m-EN", cycle=1, verdict=pa.PASSED,
                                   commit_sha="f" * 40)
    assert deterministic["verdict"] == pa.PENDING


def test_a_recorded_failure_is_never_rescued_by_the_band_gate(tmp_path: Path) -> None:
    """The gate only tightens passes; it must not flip a FAILED row into anything more favourable."""
    row = pa.record_case(tmp_path / pa.LEDGER_NAME, case="SH-30-EN", cycle=1, verdict=pa.FAILED,
                         commit_sha="a1" * 20, measured_seconds=30.0, detail="defect_qa=FAIL")
    assert row["verdict"] == pa.FAILED and "defect_qa=FAIL" in row["detail"]


def _write_documentary_dir(build: Path) -> None:
    """Populate a directory the way the long-form engine does (core/documentary_stage_gates.py)."""
    for name in ("script.json", "research_verification_report.json", "narration_synthesis_report.json",
                 "voice_timings.json", "cinematic_shot_plan.json", "asset_manifest.json",
                 "documentary_finishing_report.json", "documentary_release_qa.json",
                 "picture_repair_report.json", "run_report.json"):
        (build / name).write_text(json.dumps({"status": "PASS"}), encoding="utf-8")


def test_documentary_artefact_names_satisfy_the_bundle(tmp_path: Path) -> None:
    """The evidence contract must match the files the documentary engine really writes.

    Names come from core/documentary_stage_gates.py and core/documentary_release_qa.py. If a rename ever
    breaks this mapping, documentary cases would silently degrade to PENDING_MEASUREMENTS in CI -- where an
    evidence gap looks identical to a genuine production failure.
    """
    build = tmp_path / "job_9"
    build.mkdir()
    _write_documentary_dir(build)
    video = build / "longform.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"M" * 4096)
    summary = pa.collect_case_evidence("DC-10m-HI", tmp_path / "bundle", [build], video=video,
                                      measured_seconds=601.0, verdict=pa.PASSED, git_sha="ab" * 20)
    verification = summary["verification"]
    assert not verification["missing_required"], verification["missing_required"]
    assert (tmp_path / "bundle" / "evidence" / "independent_qa_report.json").is_file()
    # The generator's self-assessment must not be mistaken for the independent certificate.
    (build / "documentary_release_qa.json").unlink()
    (build / "quality_report.json").write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
    second = pa.collect_case_evidence("DC-20m-EN", tmp_path / "bundle2", [build], video=video,
                                     measured_seconds=1200.0, verdict=pa.PASSED, git_sha="ab" * 20)
    assert "independent_qa_report" in second["verification"]["missing_required"], \
        "quality_report.json must not qualify as independent QA"


def test_evidence_copies_are_size_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A six-hour transcript is not evidence; the cap keeps artifacts usable and says so inside the copy."""
    monkeypatch.setattr(pa, "MAX_EVIDENCE_BYTES", 4096)
    monkeypatch.setattr(pa, "EVIDENCE_TAIL_BYTES", 1024)
    build = tmp_path / "job"
    build.mkdir()
    _write_documentary_dir(build)
    head, tail = "HEAD-MARKER", "TAIL-MARKER"
    (build / "run.log").write_text(head + ("x" * 100_000) + tail, encoding="utf-8")
    video = build / "feature.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"Z" * 4096)
    pa.collect_case_evidence("DC-5m-EN", tmp_path / "bundle", [build], video=video,
                             measured_seconds=300.0, verdict=pa.PASSED, git_sha="ab" * 20)
    # copied[] records the source-relative path; the bundle always stores it under evidence/<key>.<suffix>.
    text = (tmp_path / "bundle" / "evidence" / "execution_logs.log").read_text(encoding="utf-8",
                                                                                errors="replace")
    assert len(text) < 20_000, len(text)
    assert text.startswith(head) and text.endswith(tail), "the cap dropped the part that explains the failure"
    assert "bytes omitted by the evidence cap" in text, "the copy must declare that it is truncated"


def test_an_oversized_render_is_bound_by_hash_instead_of_copied(tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """Doubling a 500 MB MP4 inside the evidence bundle would blow the artifact budget or force a silent drop."""
    monkeypatch.setattr(pa, "MAX_VIDEO_COPY_BYTES", 1024)
    build = tmp_path / "job"
    build.mkdir()
    _write_documentary_dir(build)
    video = build / "feature.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"Q" * 8192)
    expected = __import__("hashlib").sha256(video.read_bytes()).hexdigest()
    summary = pa.collect_case_evidence("DC-30m-EN", tmp_path / "bundle", [build], video=video,
                                      measured_seconds=1800.0, verdict=pa.PASSED, git_sha="ab" * 20)
    assert summary["video_by_reference"] is True
    reference = json.loads((tmp_path / "bundle" / "evidence" / "rendered_video_reference.json")
                           .read_text(encoding="utf-8"))
    assert reference["sha256"] == expected and reference["bytes"] == video.stat().st_size
    assert not list((tmp_path / "bundle").glob("*.mp4")), "an oversized render must not be copied"
    assert not summary["verification"]["missing_required"], summary["verification"]["missing_required"]


def test_the_digest_ignores_untracked_files_so_ci_and_a_sandbox_agree(tmp_path: Path) -> None:
    """The streak rule compares digests across cycles, so a digest must be a property of the revision.

    An earlier implementation walked the working tree, which pulled ``scripts/ci/media-tools/node_modules``
    into the hash on any machine that had run ``npm install``: the same commit produced different digests in
    CI and locally, so every cycle would have looked like a production change and the count could never reach
    three. A clean checkout and a polluted one of the same commit must now agree.
    """
    import subprocess
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "core").mkdir(parents=True)
    (repo / "scripts" / "engine.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "core" / "pipeline.py").write_text("STAGE = 'render'\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True, capture_output=True)

    clean = pa.production_code_digest(repo)
    # Vendored and generated trees appear only after someone runs a build locally.
    noisy = repo / "scripts" / "ci" / "media-tools" / "node_modules" / "pkg"
    noisy.mkdir(parents=True)
    (noisy / "package.json").write_text('{"name": "pkg"}', encoding="utf-8")
    (repo / "core" / "__pycache__").mkdir()
    (repo / "core" / "__pycache__" / "pipeline.cpython-311.pyc").write_bytes(b"\x00cached")
    (repo / "scripts" / "scratch.py").write_text("import os\n", encoding="utf-8")
    assert pa.production_code_digest(repo)["digest"] == clean["digest"], (
        "untracked build output changed the digest of an unchanged revision")

    # A tracked change must still move it, or the reset rule would be decorative.
    (repo / "scripts" / "engine.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert pa.production_code_digest(repo)["digest"] != clean["digest"]


def test_evidence_names_track_the_repositories_own_build_evidence_allowlist() -> None:
    """scripts/ci/persist_build_evidence.py is the repo's authoritative list of measured build evidence.

    Two lists that describe the same artifacts drift apart, and the failure mode is silent: the harness
    reports a missing item that the engine has always written, and an operator chases a production defect
    that does not exist. That is exactly what happened with ``scene_timing.json``. So every allowlisted
    artifact must be reachable from the evidence contract.
    """
    import re
    source = (ROOT / "scripts" / "ci" / "persist_build_evidence.py").read_text(encoding="utf-8")
    block = re.search(r"ALLOWLIST = \((.*?)\)", source, re.S)
    assert block, "persist_build_evidence.py no longer declares ALLOWLIST; update this guard with it"
    allowlisted = set(re.findall(r'"([^"]+)"', block.group(1)))
    assert allowlisted, "empty allowlist"
    known = {item[0] for item in pa.EVIDENCE_ITEMS} | set(pa.EVIDENCE_SOURCES)
    patterns = [pattern for patterns in pa.EVIDENCE_SOURCES.values() for pattern in patterns]
    orphans = sorted(name for name in allowlisted
                     if Path(name).name not in {Path(pattern).name for pattern in patterns}
                     and Path(name).name not in known)
    assert not orphans, f"allowlisted evidence the harness can never find: {orphans}"


def test_scene_timing_is_accepted_as_timeline_evidence(tmp_path: Path) -> None:
    """A clean Shorts build writes scene_timing.json and no repair artifacts; the timeline must resolve."""
    build = tmp_path / "job_7"
    build.mkdir()
    (build / "scene_timing.json").write_text(json.dumps(
        [{"scene": 1, "start": 0.0, "duration": 3.0}, {"scene": 2, "start": 3.0, "duration": 2.8}]),
        encoding="utf-8")
    (build / "voice_timings.json").write_text(json.dumps(
        [{"word": "mars", "start": 0.1, "end": 0.4}]), encoding="utf-8")
    video = build / "shorts_7.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"T" * 4096)
    bundle = tmp_path / "bundle"
    summary = pa.collect_case_evidence("SH-30-EN", bundle, [build], video=video,
                                      measured_seconds=5.8, verdict=pa.PASSED, git_sha="ab" * 20)
    missing = summary["verification"]["missing_required"]
    assert "timeline" not in missing, missing
    assert "word_timestamps" not in summary["verification"]["missing_optional"], missing
