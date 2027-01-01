"""Phase 2 reliability guards: workflow hygiene, state-branch credentials, model profiles, alerts."""
import base64
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = ROOT / ".github" / "workflows"
WORKFLOWS = sorted(WORKFLOW_DIR.glob("*.yml"))

# Majors that run on Node 24.  Node 20 actions are deprecated on hosted runners.
NODE24_MAJORS = {"actions/checkout": 5, "actions/setup-python": 6, "actions/upload-artifact": 6,
                 "actions/download-artifact": 7, "actions/github-script": 8, "actions/setup-node": 5,
                 "actions/cache": 5}
# The self-hosted Windows runner version cannot be verified from the repository.
SELF_HOSTED = {"openvino-ltx-local-gpu.yml"}
PRODUCTION = {"make_shorts.yml": "shorts", "daily-news-auto-short.yml": "news_short", "make_longform.yml": "longform"}


def _text(name):
    return (WORKFLOW_DIR / name).read_text(encoding="utf-8")


def _job_block(text, job_name):
    """Extract one top-level job block without matching comments or step names."""
    marker = re.compile(r"^  " + re.escape(job_name) + r":\s*$", re.MULTILINE)
    match = marker.search(text)
    if not match:
        raise AssertionError(f"workflow job {job_name!r} not found")
    next_job = re.compile(r"^  [A-Za-z0-9_-]+:\s*$", re.MULTILINE).search(text, match.end())
    return text[match.start():next_job.start() if next_job else len(text)]


def _steps(text):
    """Split a workflow into step blocks (indentation based, no YAML dependency)."""
    blocks, current = [], None
    for line in text.splitlines():
        if re.match(r"^      - ", line):
            if current is not None:
                blocks.append("\n".join(current))
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        blocks.append("\n".join(current))
    return blocks


class ActionVersionTests(unittest.TestCase):
    def test_footage_source_full_suite_installs_full_test_requirements(self):
        job = _job_block(_text("footage-source-validation.yml"), "unit-and-live-checks")
        steps = _steps(job)
        install = next(block for block in steps if "name: Install FFmpeg and test dependencies" in block)
        suite = next(block for block in steps if "python -m unittest discover -s tests -v" in block)
        self.assertIn("python -m pip install -r requirements-ci.txt -r requirements-dev.txt", install)
        self.assertIn("python -m pip check", install)
        self.assertLess(steps.index(install), steps.index(suite))
        # The existing live provider search remains a separate, later check.
        live = next(block for block in steps if "python -m scripts.check_footage_sources_live" in block)
        self.assertLess(steps.index(suite), steps.index(live))
        # The 20-minute job timed out after the suite passed (2937 tests);
        # reserve explicit time for both checks rather than silently cancelling
        # the live search. The install and adapter tests have remaining headroom.
        self.assertIn("timeout-minutes: 45", job)
        self.assertIn("timeout-minutes: 22", suite)
        self.assertIn("timeout-minutes: 15", live)

    def test_v2_real_fallback_installs_and_preflights_ledger_lock_dependency(self):
        job = _job_block(_text("v2-animation-integration.yml"), "pipeline-fallback-smoke")
        self.assertIn("'filelock>=3.13,<4'", job)
        self.assertLess(job.index("import filelock"), job.index("test_v2_real_animation.py"))
        reporter = next(block for block in _steps(job) if "Report fallback test failure" in block)
        self.assertIn("if: failure()", reporter)
        self.assertIn("redact(", reporter)
        self.assertIn("replace('%', '%25')", reporter)
        self.assertIn("PV2_UPLOAD: '0'", job)
        self.assertIn("NVIDIA_COSMOS_API_KEY: ''", job)

    def test_hosted_workflows_use_node24_action_majors(self):
        pattern = re.compile(r"uses:\s*(actions/[a-z-]+)@v(\d+)")
        for path in WORKFLOWS:
            if path.name in SELF_HOSTED:
                continue
            for action, major in pattern.findall(path.read_text(encoding="utf-8")):
                with self.subTest(workflow=path.name, action=action):
                    self.assertGreaterEqual(int(major), NODE24_MAJORS.get(action, 0),
                                            f"{action}@v{major} still targets Node 20")

    def test_upload_and_download_artifact_majors_are_compatible(self):
        # Artifacts written by upload-artifact v4+ need download-artifact v4+.
        for path in WORKFLOWS:
            text = path.read_text(encoding="utf-8")
            for major in re.findall(r"actions/download-artifact@v(\d+)", text):
                self.assertGreaterEqual(int(major), 4, path.name)

    def test_github_script_blocks_do_not_use_the_removed_require(self):
        # actions/github-script v9 removed require('@actions/github').
        for path in WORKFLOWS:
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"require\(['\"]@actions/github['\"]\)", path.name)


    def test_standard_shorts_build_is_isolated_and_scheduled_release_requires_review(self):
        text = _text("make_shorts.yml")
        build = _job_block(text, "build")
        release = _job_block(text, "release")
        self.assertNotIn("run_daily.py --format shorts --upload-latest", build)
        self.assertIn('UPLOAD_REQUESTED: "false"', build)
        self.assertIn("shorts-review-${{ github.run_id }}", build)
        self.assertIn('SHORTS_SUBTITLE_LANGUAGE: "english"', build)
        self.assertIn("Acquire::Retries=3", build)
        self.assertIn("--fix-missing ffmpeg espeak-ng libraqm0", build)
        self.assertIn("command -v ffprobe", build)
        self.assertIn("pip install --retries 5 --timeout 60", build)
        self.assertIn("needs: build", release)
        self.assertIn("default: false", text[text.index("      upload:"):text.index("      force:")])
        self.assertIn("REVIEW_REQUIRED", release)
        self.assertIn("no upload performed", release)
        self.assertIn("Release approved Short (Private)", release)
        for secret in ("YT_REFRESH_TOKEN", "YT_CLIENT_SECRET", "YT_CLIENT_ID"):
            self.assertNotIn(secret, text)
        self.assertNotIn("--auto-private-release", release)

    def test_daily_news_workflow_builds_for_release_and_never_uploads(self):
        text = _text("daily-news-auto-short.yml")
        self.assertNotIn("run_daily_news_short.py --upload", text)
        self.assertNotIn("--upload-after-recovery", text)
        self.assertNotIn('NEWS_TEMPLATE_FALLBACK: "1"', text)
        self.assertIn("No generic template fallback", text)
        self.assertIn("python scripts/build_with_recovery.py -- python scripts/run_daily_news_short.py", text)
        release = _job_block(text, "release")
        for secret in ("YT_REFRESH_TOKEN", "YT_CLIENT_SECRET", "YT_CLIENT_ID"):
            self.assertNotIn(secret, text)
        self.assertNotIn("scripts/release_news_private_artifact.py", release)
        # The dependent job explains the automatic release; nothing asks a person to review.
        self.assertIn("AUTOMATIC_PRIVATE_RELEASE", release)
        self.assertIn("No human review step is required", release)
        self.assertNotIn("REVIEW_REQUIRED", release)
        self.assertIn("db/studio.sqlite", text)
        self.assertIn('UPLOAD_REQUESTED: "false"', text)
        self.assertIn("news-short-auto-${{ github.run_id }}", text)
        self.assertIn('SHORTS_SUBTITLE_LANGUAGE: "english"', text)



RELEASE_WORKFLOWS = ("release_shorts_private.yml", "release_documentary_private.yml")
BUILD_WORKFLOWS = {"make_shorts.yml": "--mode shortform", "daily-news-auto-short.yml": "--mode daily_news",
                   "make_longform.yml": "--mode longform"}


class SharedReleaseWorkflowTests(unittest.TestCase):
    """Documentaries, Shorts and news Shorts are released by the same steps and the same script."""

    def test_both_release_workflows_run_identical_steps(self):
        def normalised(name):
            text = _text(name)
            steps = text[text.index("    steps:\n"):]
            return re.sub(r"MODE: (\$\{\{ inputs\.mode \}\}|longform)", "MODE: <mode>", steps)
        self.assertEqual(normalised(RELEASE_WORKFLOWS[0]), normalised(RELEASE_WORKFLOWS[1]))
        self.assertIn("MODE: longform", _text("release_documentary_private.yml"))
        self.assertIn("- daily_news", _text("release_shorts_private.yml"))

    def test_release_is_manual_private_unscheduled_and_fail_closed(self):
        for name in RELEASE_WORKFLOWS:
            text = _text(name)
            steps = _steps(text)
            names = [re.search(r"(?:name|uses):\s*(.+)", block).group(1) for block in steps]
            trigger = text[text.index("\non:"):text.index("\npermissions:")]
            release = next(block for block in steps if "scripts/release_review_package.py" in block)
            verify = next(block for block in steps if "scripts/verify_source_run.py" in block)
            download = next(block for block in steps if "actions/download-artifact@" in block)
            with self.subTest(workflow=name):
                self.assertIn("workflow_dispatch:", trigger)                 # a person starts it; nothing else does
                for other in ("schedule:", "push:", "pull_request", "workflow_run:", "issues:", "issue_comment:"):
                    self.assertNotIn(other, trigger)
                for required in ("source_run_id", "video_sha256", "review_decisions", "confirm_private_upload",
                                 "confirm_prior_attempts_checked"):
                    self.assertIn(f"      {required}:", trigger)
                self.assertGreaterEqual(trigger.count("default: false"), 2)  # neither confirmation is pre-ticked
                self.assertIn('[[ "$PRIOR_CHECKED" == "true" ]]', text)
                self.assertIn("cross-runner retries are not deduplicated reliably", text)
                self.assertIn("  actions: read\n  contents: read\n", text)   # no write permission at all
                self.assertNotIn("write", text[text.index("permissions:"):text.index("concurrency:")])
                self.assertIn("cancel-in-progress: false", text)
                self.assertIn('PRIVACY: "private"', release)
                self.assertIn('PUBLISH_AT_IST: ""', release)
                self.assertIn('ALLOW_PUBLIC_PUBLISH: "0"', release)
                self.assertIn('YT_CHANNEL_VERIFY: "1"', release)
                self.assertIn("--confirm-private-upload", release)
                self.assertIn('--video-sha256 "$VIDEO_SHA256"', release)
                self.assertIn('--source-run-id "$SOURCE_RUN_ID"', release)
                self.assertIn('--mode "$MODE"', release)
                self.assertNotIn("continue-on-error", text)
                self.assertNotIn("|| true", release)
                # the exact run is downloaded; nothing resolves "latest"
                self.assertIn("run-id: ${{ inputs.source_run_id }}", download)
                self.assertIn("github-token: ${{ secrets.GITHUB_TOKEN }}", download)
                self.assertNotIn("latest", download)
                # order: validate, verify the source run, download, release
                self.assertLess(steps.index(verify), steps.index(download), names)
                self.assertLess(steps.index(download), steps.index(release), names)
                # YouTube secrets reach only the release step
                for block in steps:
                    if block is not release:
                        self.assertNotIn("YT_REFRESH_TOKEN", block)
                        self.assertNotIn("YT_CLIENT_SECRET", block)

    def test_release_inputs_never_reach_a_shell_as_text(self):
        # Inputs travel through env; an expression inside "run:" would let a value inject commands.
        for name in RELEASE_WORKFLOWS + tuple(BUILD_WORKFLOWS):
            for block in _steps(_text(name)):
                if "run:" not in block:
                    continue
                script = block[block.index("run:"):]
                with self.subTest(workflow=name, step=block.splitlines()[0].strip()):
                    self.assertNotRegex(script, r"\$\{\{\s*(inputs|github\.event)\.")

    def test_documentary_build_retains_rejected_generation_diagnostics_before_job_creation(self):
        steps = _steps(_text("make_longform.yml"))
        build = next(block for block in steps if "name: Build long-form video" in block)
        self.assertIn('AI_STUDIO_LONGFORM_DIAGNOSTICS_DIR: "build/longform-generation-diagnostics"', build)
        annotation = next(block for block in steps if "scripts/annotate_generation_diagnostics.py" in block)
        self.assertIn("if: failure()", annotation)
        artifacts = [block for block in steps if "actions/upload-artifact@" in block
                     and "build/longform-generation-diagnostics/" in block]
        self.assertEqual(len(artifacts), 2)
        self.assertTrue(all("if: always()" in block for block in artifacts))

    def test_documentary_build_and_review_reminder_are_isolated(self):
        build = _text("make_longform.yml")
        reminder = _text("release_documentary_auto.yml")
        self.assertNotRegex(build, r"(?m)^  release:\s*$")
        self.assertIn("workflow_run:", reminder)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", reminder)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", reminder)
        self.assertIn("github.event.workflow_run.repository.full_name == github.repository", reminder)
        self.assertIn("SOURCE_RUN_ID: ${{ github.event.workflow_run.id }}", reminder)
        self.assertIn("REVIEW_REQUIRED", reminder)
        self.assertIn("no upload performed", reminder)
        self.assertIn("Release approved documentary (Private)", reminder)
        for secret in ("YT_REFRESH_TOKEN", "YT_CLIENT_SECRET", "YT_CLIENT_ID"):
            self.assertNotIn(secret, build)
            self.assertNotIn(secret, reminder)
        self.assertNotIn("scripts/upload_documentary_artifact.py", reminder)

    def test_release_evidence_is_kept_for_every_outcome(self):
        for name in RELEASE_WORKFLOWS:
            steps = _steps(_text(name))
            evidence = next(block for block in steps if "actions/upload-artifact@" in block)
            summary = next(block for block in steps if "GITHUB_STEP_SUMMARY" in block)
            with self.subTest(workflow=name):
                self.assertIn("if: always()", evidence)
                self.assertIn("if: always()", summary)
                for item in ("release_report.json", "release_report.md", "youtube-upload-result.json"):
                    self.assertIn(item, evidence)

    def test_every_build_workflow_packages_for_review_and_holds_no_youtube_secret(self):
        for name, mode in BUILD_WORKFLOWS.items():
            text = _text(name)
            steps = _steps(text)
            package = next((block for block in steps if "scripts/package_build_for_review.py" in block), None)
            artifact = next(block for block in steps if "actions/upload-artifact@" in block)
            with self.subTest(workflow=name):
                self.assertIsNotNone(package, "the build produces no shared review package")
                self.assertIn(mode, package)
                expected_condition = "if: always()" if name == "daily-news-auto-short.yml" else "if: success()"
                self.assertIn(expected_condition, package)
                self.assertNotIn("continue-on-error", package)
                self.assertLess(steps.index(package), steps.index(artifact))
                self.assertIn("build/job_*/", artifact)                # the package lives inside the build dir
                self.assertIn("if: always()", artifact)
                if name == "make_shorts.yml":
                    build_workflow = _job_block(text, "build")
                    for secret in ("YT_REFRESH_TOKEN", "YT_CLIENT_SECRET", "YT_CLIENT_ID"):
                        self.assertNotIn(secret, build_workflow)
                elif name == "make_longform.yml":
                    build_workflow = _job_block(text, "build")
                    for secret in ("YT_REFRESH_TOKEN", "YT_CLIENT_SECRET", "YT_CLIENT_ID"):
                        self.assertNotIn(secret, build_workflow)
                elif name != "daily-news-auto-short.yml":
                    for secret in ("YT_REFRESH_TOKEN", "YT_CLIENT_SECRET", "YT_CLIENT_ID"):
                        self.assertNotIn(secret, text)
                self.assertNotIn("release_review_package.py", text)
                self.assertNotIn("run.py upload", text)

    def test_only_reviewed_release_workflows_can_reach_youtube(self):
        holders = sorted(path.name for path in WORKFLOWS
                         if re.search(r"secrets\.YT_(REFRESH_TOKEN|CLIENT_SECRET)", path.read_text(encoding="utf-8")))
        self.assertEqual(holders, sorted((*RELEASE_WORKFLOWS, "automatic-private-release.yml")))
        for path in WORKFLOWS:
            text = path.read_text(encoding="utf-8")
            with self.subTest(workflow=path.name):
                self.assertNotRegex(text, r'PRIVACY:\s*"?(public|unlisted)')
                self.assertNotRegex(text, r'ALLOW_PUBLIC_PUBLISH:\s*"?(1|true|yes)')

    def test_auto_release_watches_only_workflows_that_exist(self):
        """The release fires on `workflow_run` by workflow *name*.

        A rename that misses one side leaves the chain silently dead: the build completes,
        no release run appears, and nobody is told. Both sides are compared here so a rename
        fails locally instead of in production.
        """
        import yaml

        release = yaml.safe_load(_text("automatic-private-release.yml"))
        triggers = release.get("on", release.get(True)) or {}
        watched = set((triggers.get("workflow_run") or {}).get("workflows") or [])
        self.assertTrue(watched, "automatic-private-release.yml watches no workflow")

        declared = {}
        for path in WORKFLOWS:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if isinstance(data, dict) and data.get("name"):
                declared[data["name"]] = path.name

        self.assertEqual(sorted(name for name in watched if name not in declared), [])
        self.assertEqual(declared.get("Daily news Short — build and private release"),
                         "daily-news-auto-short.yml")

    def test_a_hand_started_news_build_releases_itself(self):
        """The operator runs the daily news build by hand and expects it to publish.

        Run 47989720099 was started from the Actions tab on main, built a package, and its
        release run was skipped because the guard accepted scheduled builds only. The news
        build is the one that is meant to publish without a human step, so a hand-started run
        of it may release; the documentary and general-Shorts builds stay schedule-only.
        """
        import yaml

        data = yaml.safe_load(_text("automatic-private-release.yml"))
        guard = data["jobs"]["release"]["if"]

        self.assertIn("github.event.workflow_run.event == 'schedule'", guard)
        self.assertIn("github.event.workflow_run.event == 'workflow_dispatch'", guard)
        self.assertIn("'.github/workflows/daily-news-auto-short.yml'", guard)
        self.assertIn("head_branch == 'main'", guard)
        self.assertIn("head_repository.full_name == github.repository", guard)
        self.assertIn("vars.AUTOMATIC_PRIVATE_RELEASE != 'off'", guard)
        self.assertNotIn("'.github/workflows/make_longform.yml'", guard)
        self.assertNotIn("'.github/workflows/make_shorts.yml'", guard)

    def test_retired_upload_workflow_uploads_nothing(self):
        text = _text("manual-youtube-private-upload.yml")
        self.assertIn("permissions: {}", text)
        self.assertNotIn("secrets.", text)
        self.assertNotIn("python ", text)
        self.assertIn("exit 1", text)
        self.assertIn("release_documentary_private.yml", text)

    def test_each_mode_builds_in_its_own_queue(self):
        groups = {name: re.search(r"^concurrency:\n  group: (\S+)", _text(name), flags=re.M).group(1)
                  for name in BUILD_WORKFLOWS}
        self.assertEqual(len(set(groups.values())), len(groups), groups)

    def test_review_rules_live_in_one_place(self):
        contract = (ROOT / "core" / "review_contract.py").read_text(encoding="utf-8")
        for rule in ("origin is unknown", "cannot be overridden by a reviewer", "license_url", "MIN_NOTE_CHARS"):
            self.assertIn(rule, contract)
        for script in ("apply_review_decisions.py", "release_review_package.py", "validate_review_package.py"):
            text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
            self.assertIn("contract.", text, script)                   # wrappers call the contract, no own rules


class WorkflowStructureTests(unittest.TestCase):
    def test_every_job_has_a_timeout(self):
        for path in WORKFLOWS:
            text = path.read_text(encoding="utf-8")
            jobs = re.findall(r"^    runs-on:", text, flags=re.M)
            timeouts = re.findall(r"^    timeout-minutes:\s*\d+", text, flags=re.M)
            with self.subTest(workflow=path.name):
                self.assertTrue(jobs)
                self.assertEqual(len(jobs), len(timeouts), "a job has no timeout-minutes")

    def test_no_workflow_pins_a_gemini_model_id(self):
        for path in WORKFLOWS:
            with self.subTest(workflow=path.name):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"gemini-\d",
                                    "model ids belong in core/gemini.py or a repository variable")

    def test_model_variables_are_read_from_repository_variables(self):
        for path in WORKFLOWS:
            for line in path.read_text(encoding="utf-8").splitlines():
                match = re.match(r"\s+(GEMINI_MODEL|GEMINI_FALLBACK_MODELS):\s*(.*)$", line)
                if match:
                    with self.subTest(workflow=path.name, variable=match.group(1)):
                        self.assertRegex(match.group(2), r"^\$\{\{ vars\.[A-Z_]+ \}\}$")

    def test_longform_workflows_select_the_longform_profile(self):
        for name in ("make_longform.yml", "manual-live-documentary-e2e.yml", "wan21-documentary-rerender.yml"):
            text = _text(name)
            self.assertIn("GEMINI_PROFILE: longform", text, name)
            self.assertIn("vars.GEMINI_MODEL_LONGFORM", text, name)

    def test_production_workflows_report_and_alert(self):
        for name, pipeline in PRODUCTION.items():
            steps = _steps(_text(name))
            names = [re.search(r"(?:name|uses):\s*(.+)", block).group(1) for block in steps]
            summary = next((b for b in steps if "scripts/write_job_summary.py" in b), None)
            alert = next((b for b in steps if "scripts/alert_on_failure.py" in b), None)
            artifact = next((b for b in steps if "actions/upload-artifact@" in b), None)
            with self.subTest(workflow=name):
                self.assertIsNotNone(summary, "no job summary step")
                self.assertIn("if: always()", summary)                # also after a failure
                self.assertIn("JOB_STATUS: ${{ job.status }}", summary)
                self.assertIn(f"--pipeline {pipeline}", summary)
                self.assertIsNotNone(alert, "no failure alert step")
                self.assertIn("if: failure()", alert)
                self.assertIn("if: always()", artifact)
                self.assertIn("output/run_report.json", artifact)     # the report is kept with the artifact
                self.assertLess(steps.index(summary), steps.index(artifact), names)
                self.assertLess(steps.index(artifact), steps.index(alert), names)

    def test_scheduled_builds_use_bounded_recovery(self):
        for name in ("make_shorts.yml", "daily-news-auto-short.yml"):
            text = _text(name)
            self.assertIn("scripts/build_with_recovery.py", text, name)
            self.assertIn("BUILD_RECOVERY_ATTEMPTS", text, name)
        # A completed build never receives upload credentials. Its dependent job points at
        # the automatic release, which does the judging; it is not a review reminder.
        news = _text("daily-news-auto-short.yml")
        build = _job_block(news, "news-short")
        release = _job_block(news, "release")
        self.assertNotIn("python scripts/run_daily_news_short.py --upload", build)
        self.assertIn('WANT_UPLOAD: "false"', build)
        self.assertIn('UPLOAD_REQUESTED: "false"', build)
        self.assertIn("needs: news-short", release)
        self.assertIn("needs.news-short.outputs.outcome == 'built'", release)
        self.assertIn("AUTOMATIC_PRIVATE_RELEASE", release)
        self.assertNotIn("REVIEW_REQUIRED", release)
        self.assertNotIn("inputs.upload", release)
        self.assertNotIn("scripts/release_news_private_artifact.py", release)
        self.assertNotIn("YT_REFRESH_TOKEN", build)
        self.assertNotIn("YT_CLIENT_SECRET", build)
        self.assertNotIn("YT_REFRESH_TOKEN", release)

    def test_state_is_saved_even_when_the_build_fails(self):
        for name in ("make_shorts.yml", "daily-news-auto-short.yml"):
            save = next(b for b in _steps(_text(name)) if "persist_state.py save" in b)
            self.assertIn("if: always()", save, name)

    def test_scripts_referenced_by_workflows_exist(self):
        for path in WORKFLOWS:
            for script in re.findall(r"python (scripts/[a-z_]+\.py)", path.read_text(encoding="utf-8")):
                self.assertTrue((ROOT / script).is_file(), f"{path.name} runs missing {script}")


@unittest.skipUnless(shutil.which("git"), "git is required")
class StateBranchCredentialTests(unittest.TestCase):
    """The temporary clone must get the checkout's credential without it touching argv."""
    HOST = "https://github.com/"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "checkout"
        self.other = self.root / "temp-clone"
        for directory in (self.repo, self.other):
            directory.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=directory, check=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/example/repo.git"],
                       cwd=self.repo, check=True)
        clean = {key: "" for key in ("STATE_PUSH_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")}
        for item in (patch.dict(os.environ, clean),):
            item.start()
            self.addCleanup(item.stop)

    def auth_env(self):
        from scripts import persist_state
        with patch.object(persist_state, "ROOT", self.repo):
            return persist_state._auth_env("origin")

    def header_seen_by_temp_clone(self, env):
        result = subprocess.run(["git", "config", "--get-all", f"http.{self.HOST}.extraheader"],
                                cwd=self.other, env={**os.environ, **env}, capture_output=True, text=True)
        return result.stdout.strip()

    def test_checkout_v4_layout_header_in_git_config(self):
        subprocess.run(["git", "config", "--local", f"http.{self.HOST}.extraheader",
                        "AUTHORIZATION: basic djQtdG9rZW4="], cwd=self.repo, check=True)
        self.assertEqual(self.header_seen_by_temp_clone(self.auth_env()), "AUTHORIZATION: basic djQtdG9rZW4=")

    def test_checkout_v6_layout_header_in_a_separate_included_file(self):
        credentials = self.root / "runner-temp" / "git-credentials-1234.config"
        credentials.parent.mkdir()
        credentials.write_text(f'[http "{self.HOST}"]\n\textraheader = AUTHORIZATION: basic djYtdG9rZW4=\n')
        subprocess.run(["git", "config", "--local", f"includeIf.gitdir:{self.repo}/.git.path", str(credentials)],
                       cwd=self.repo, check=True)
        # The includeIf condition does not match the temporary clone on its own ...
        self.assertEqual(self.header_seen_by_temp_clone({}), "")
        # ... so the credentials file is included directly.
        env = self.auth_env()
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "include.path")
        self.assertEqual(self.header_seen_by_temp_clone(env), "AUTHORIZATION: basic djYtdG9rZW4=")

    def test_explicit_token_wins_and_is_never_placed_on_a_command_line(self):
        from scripts import persist_state
        token = "ghs_ExampleTokenValue0123456789abcdef"
        calls = []
        real = subprocess.run

        def spy(command, *args, **kwargs):
            calls.append(list(command))
            return real(command, *args, **kwargs)

        with patch.dict(os.environ, {"GITHUB_TOKEN": token}), patch.object(persist_state, "ROOT", self.repo), \
                patch.object(persist_state.subprocess, "run", side_effect=spy):
            env = persist_state._auth_env("origin")
        expected = "AUTHORIZATION: basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraheader")
        self.assertEqual(self.header_seen_by_temp_clone(env), expected)
        flat = " ".join(" ".join(command) for command in calls)
        self.assertNotIn(token, flat)
        self.assertNotIn(expected.split()[-1], flat)

    def test_no_credential_means_no_extra_environment(self):
        self.assertEqual(self.auth_env(), {})

    def test_git_errors_are_scrubbed_before_printing(self):
        from scripts import persist_state
        text = persist_state._scrub("fatal: unable to access 'https://x-access-token:ghs_abcdefghijklmnopqrstuvwxyz0123@"
                                    "github.com/o/r/': AUTHORIZATION: basic QUJDREVGRw== denied")
        self.assertNotIn("ghs_abcdefghijklmnopqrstuvwxyz0123", text)
        self.assertNotIn("QUJDREVGRw==", text)

    def test_unreachable_remote_is_an_error_not_an_empty_state(self):
        """A network failure must not look like 'no state branch yet' (that would disable dedupe)."""
        from scripts import persist_state
        subprocess.run(["git", "remote", "set-url", "origin", str(self.root / "does-not-exist.git")],
                       cwd=self.repo, check=True)
        with patch.object(persist_state, "ROOT", self.repo), patch.object(persist_state.time, "sleep"):
            with self.assertRaises(RuntimeError) as caught:
                persist_state._remote_has_branch("origin", "automation-state")
            self.assertIn("Could not query", str(caught.exception))
            # Captured: on a runner an "::error::" line printed by a test would be shown
            # as a failure annotation on a passing check.
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                self.assertEqual(persist_state.main(["restore"]), 1)
            self.assertIn("::error::Automation state restore failed", printed.getvalue())

    def test_missing_branch_on_a_reachable_remote_is_a_clean_empty_start(self):
        from scripts import persist_state
        bare = self.root / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
        subprocess.run(["git", "remote", "set-url", "origin", str(bare)], cwd=self.repo, check=True)
        with patch.object(persist_state, "ROOT", self.repo):
            self.assertFalse(persist_state._remote_has_branch("origin", "automation-state"))
            self.assertEqual(persist_state.main(["restore"]), 0)


class GeminiProfileTests(unittest.TestCase):
    def test_default_profile_is_unchanged(self):
        from core import gemini
        self.assertEqual(gemini.model_chain(environ={}), [gemini.DEFAULT_MODEL, *gemini.DEFAULT_FALLBACK_MODELS])

    def test_longform_profile_keeps_the_order_the_documentary_workflows_used(self):
        from core import gemini
        chain = gemini.model_chain(environ={"GEMINI_PROFILE": "longform", "GEMINI_MODEL": "",
                                            "GEMINI_FALLBACK_MODELS": ""})
        self.assertEqual(chain, ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash",
                                 "gemini-3.7-flash", "gemini-3.8-flash"])

    def test_explicit_variables_override_the_profile(self):
        from core import gemini
        chain = gemini.model_chain(environ={"GEMINI_PROFILE": "longform", "GEMINI_MODEL": "gemini-9.9-pro",
                                            "GEMINI_FALLBACK_MODELS": "none"})
        self.assertEqual(chain, ["gemini-9.9-pro"])

    def test_unknown_profile_falls_back_to_default_and_is_reported(self):
        from core import gemini
        env = {"GEMINI_PROFILE": "documentry"}
        self.assertEqual(gemini.profile_name(env), "default")
        self.assertEqual(gemini.unknown_profile(env), "documentry")
        self.assertIsNone(gemini.unknown_profile({"GEMINI_PROFILE": "longform"}))
        self.assertEqual(gemini.model_chain(environ=env)[0], gemini.DEFAULT_MODEL)


class HealthCheckTests(unittest.TestCase):
    """`run.py doctor` rows added in Phase 1 (model configuration, narration provider)."""

    def checks(self, **patches):
        from core import config, health
        active = [patch.object(config, name, value) for name, value in patches.items()]
        for item in active:
            item.start()
        try:
            return {row["check"]: row for row in health.run_health_check()["checks"]}
        finally:
            for item in active:
                item.stop()

    def test_invalid_pronunciation_map_fails_doctor(self):
        with patch.dict(os.environ, {"TTS_PRONUNCIATION_MAP": "{not json"}):
            row = self.checks()["TTS pronunciation map"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("not valid JSON", row["detail"])
        with patch.dict(os.environ, {"TTS_PRONUNCIATION_MAP": '{"GPU": "G P U"}'}):
            row = self.checks()["TTS pronunciation map"]
        self.assertEqual(row["status"], "PASS")
        self.assertIn("1 entries", row["detail"])

    def test_valid_model_chain_passes_and_names_its_source(self):
        with patch.dict(os.environ, {"GEMINI_MODEL": "", "GEMINI_PROFILE": ""}):
            row = self.checks(GEMINI_MODEL="gemini-a", GEMINI_FALLBACK_MODELS=["gemini-b"])["Gemini model configuration"]
        self.assertEqual(row["status"], "PASS")
        self.assertIn("primary gemini-a, fallbacks gemini-b", row["detail"])
        self.assertIn("built-in 'default' defaults", row["detail"])
        with patch.dict(os.environ, {"GEMINI_MODEL": "gemini-a"}):
            row = self.checks(GEMINI_MODEL="gemini-a", GEMINI_FALLBACK_MODELS=[])["Gemini model configuration"]
        self.assertIn("no fallback model", row["detail"])
        self.assertIn("GEMINI_MODEL override", row["detail"])

    def test_invalid_model_id_fails_the_check(self):
        row = self.checks(GEMINI_MODEL="gemini-a", GEMINI_FALLBACK_MODELS=["bad id!"])["Gemini model configuration"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("bad id!", row["detail"])

    def test_unknown_profile_is_a_warning(self):
        with patch.dict(os.environ, {"GEMINI_PROFILE": "documentry"}):
            rows = self.checks()
        self.assertEqual(rows["Gemini model profile"]["status"], "WARN")
        with patch.dict(os.environ, {"GEMINI_PROFILE": "longform"}):
            self.assertNotIn("Gemini model profile", self.checks())

    def test_narration_provider_levels(self):
        from core import voice
        cases = (({"edge": True, "chatterbox": False, "espeak-ng": False}, "PASS"),
                 ({"edge": False, "chatterbox": False, "espeak-ng": True}, "WARN"),
                 ({"edge": False, "chatterbox": False, "espeak-ng": False}, "FAIL"))
        for status, expected in cases:
            with self.subTest(status=status), patch.object(voice, "provider_status", return_value=status):
                self.assertEqual(self.checks()["narration provider"]["status"], expected)
        with patch.object(voice, "provider_status", side_effect=RuntimeError("broken install")):
            row = self.checks()["narration provider"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("broken install", row["detail"])


class QualityLogTests(unittest.TestCase):
    def test_final_score_is_printed_after_the_fallback_deduction(self):
        import contextlib
        import io
        from core import pipeline
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "quality_report.json"
            report.write_text(json.dumps({"status": "PASS", "score": 92, "warnings": []}))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                gated = pipeline._apply_fallback_gate(report, {
                    "fallback_card_count": 4, "visual_count": 4, "status": "FAIL", "max_share_allowed": 0.5})
            self.assertEqual(gated["score"], 72)
            self.assertEqual(json.loads(report.read_text())["score"], 72)
            self.assertIn("REVIEW (72/100)", output.getvalue())


class FailureAlertTests(unittest.TestCase):
    ENV = {"GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "42"}

    def test_message_states_the_reason_and_the_run(self):
        from scripts import alert_on_failure
        with patch.dict(os.environ, self.ENV):
            text = alert_on_failure.build_message("make-shorts", {
                "outcome": "failed", "topic": "Why ice floats", "job_id": 7,
                "failure_reason": "FFmpegError: render crashed"})
        self.assertTrue(text.startswith("❌ AI Studio make-shorts failed"))
        self.assertIn("Why ice floats (job #7)", text)
        self.assertIn("Reason: FFmpegError: render crashed", text)
        self.assertTrue(text.endswith("https://github.com/o/r/actions/runs/42"))

    def test_blocked_upload_and_post_upload_failure_are_not_called_a_build_failure(self):
        from scripts import alert_on_failure
        blocked = alert_on_failure.build_message("news", {"outcome": "upload_blocked", "failure_reason": "gate"})
        self.assertIn("built but NOT uploaded", blocked)
        after = alert_on_failure.build_message("news", {
            "outcome": "uploaded", "upload": {"url": "https://youtu.be/x", "privacy": "private"}})
        self.assertIn("uploaded, but a later step failed", after)
        self.assertIn("https://youtu.be/x (private)", after)

    def test_missing_report_still_alerts_and_the_command_never_fails(self):
        from scripts import alert_on_failure
        self.assertIn("No run report was written", alert_on_failure.build_message("x", None))
        with tempfile.TemporaryDirectory() as tmp, patch("core.notify.send") as send:
            self.assertEqual(alert_on_failure.main(["--name", "x", "--report", str(Path(tmp) / "none.json")]), 0)
            send.assert_called_once()
        with patch("core.notify.send", side_effect=RuntimeError("network")):
            self.assertEqual(alert_on_failure.main(["--name", "x"]), 0)


class DocumentaryUploadFailureRecordTests(unittest.TestCase):
    def test_failure_reason_is_written_for_the_summary_and_read_by_the_report(self):
        from core import run_report
        from scripts import upload_documentary_artifact as uploader
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            argv = ["upload_documentary_artifact.py", "--artifact-dir", str(root), "--source-run-id", "123"]
            with patch("sys.argv", argv), patch.object(
                    uploader, "upload_automated_artifact",
                    side_effect=ValueError("Asset licence register must cover every shot exactly once.")):
                self.assertEqual(uploader.main(), 1)
            record = json.loads((root / "youtube-upload-failure.json").read_text())
            self.assertEqual(record["error_type"], "ValueError")
            section = run_report._upload_section({}, root, {}, {}, None, root / "youtube-upload-failure.json")
            self.assertEqual(section["status"], "blocked")
            self.assertIn("licence register", section["reason"])
            # A later success removes the stale failure record.
            with patch("sys.argv", argv), patch.object(uploader, "upload_automated_artifact", return_value={}):
                self.assertEqual(uploader.main(), 0)
            self.assertFalse((root / "youtube-upload-failure.json").exists())

    def test_documentary_uploader_result_is_reported_without_claiming_a_privacy_read_back(self):
        from core import run_report
        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp) / "youtube-upload-result.json"
            result.write_text(json.dumps({"video_id": "vid12345678", "url": "https://www.youtube.com/watch?v=vid12345678",
                                          "privacy_status": "private", "processing_status": "ok"}))
            section = run_report._upload_section({}, Path(tmp), {}, {}, result, None)
        self.assertEqual(section["status"], "uploaded")
        self.assertEqual(section["privacy"], "private")
        self.assertIsNone(section["privacy_verified"])


if __name__ == "__main__":
    unittest.main()


class LongformAutomaticPrivateReleaseTests(unittest.TestCase):
    def test_documentary_build_and_reminder_never_upload_without_review(self):
        build = _text("make_longform.yml")
        reminder = _text("release_documentary_auto.yml")
        self.assertIn("longform-review-${{ github.run_id }}", build)
        self.assertIn("longform-qa-diagnostics-${{ github.run_id }}", build)
        self.assertIn("longform-mp4-${{ github.run_id }}", build)
        self.assertIn("workflow_run:", reminder)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", reminder)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", reminder)
        self.assertIn("REVIEW_REQUIRED", reminder)
        self.assertIn("no upload performed", reminder)
        self.assertNotIn("YT_REFRESH_TOKEN", reminder)
        self.assertNotIn("--machine-only", reminder)
        self.assertNotIn("upload_documentary_artifact.py", reminder)




class DailyNewsAutomaticPrivateReleaseTests(unittest.TestCase):
    def test_news_reminder_is_a_credential_isolated_dependent_job(self):
        text = _text("daily-news-auto-short.yml")
        build = _job_block(text, "news-short")
        reminder = _job_block(text, "release")
        self.assertIn("needs: news-short", reminder)
        self.assertIn("needs.news-short.outputs.outcome == 'built'", reminder)
        self.assertIn("github.ref == 'refs/heads/main'", reminder)
        # The dependent job records the handoff to the automatic release; it is not a
        # review reminder and performs no upload.
        self.assertIn("AUTOMATIC_PRIVATE_RELEASE", reminder)
        self.assertIn("No human review step is required", reminder)
        self.assertNotIn("no upload performed", reminder)
        self.assertNotIn("YT_REFRESH_TOKEN", build)
        self.assertNotIn("YT_REFRESH_TOKEN", reminder)
        self.assertNotIn("scripts/release_news_private_artifact.py", reminder)

    def test_news_release_helper_uses_existing_fail_closed_gate(self):
        helper = (ROOT / "scripts" / "release_news_private_artifact.py").read_text(encoding="utf-8")
        self.assertIn("publish_news_job", helper)
        self.assertIn("exactly one daily-news job", helper)
        gate = (ROOT / "core" / "news_private_release.py").read_text(encoding="utf-8")
        self.assertIn('privacy_status="private"', gate)
        self.assertIn("verify_channel(force=True)", gate)
        self.assertIn("privacy_verified", gate)


if __name__ == "__main__":
    unittest.main()


class RecordedFailureTailTests(unittest.TestCase):
    """Run 52479622110: "[Unclassified] No failure detail was recorded".

    The build output held the reason; the job row did not. Recovery classified
    the recovering job's own missing inputs (verification_gap, sync_defect)
    instead of the real cause. The log tail is now handed to the classifier and
    annotated when the job carries no error text.
    """

    def test_tail_is_compact_and_keeps_the_last_lines(self):
        from scripts.build_with_recovery import _failure_tail
        text = "\n".join(f"line{i}" for i in range(12))
        self.assertEqual(_failure_tail(text, lines=3), "line9 | line10 | line11")

    def test_empty_output_degrades_to_an_empty_string(self):
        from scripts.build_with_recovery import _failure_tail
        self.assertEqual(_failure_tail(""), "")
        self.assertEqual(_failure_tail(None), "")


class NewsSkipIsNotSuccessTests(unittest.TestCase):
    """Run 52488738582: an English dispatch skipped and concluded SUCCESS.

    "No story was corroborated by eligible independent sources" is a legitimate
    outcome for the schedule, but a dispatch that asks for a video and produces
    none must not be green — that is how the Daily News pipeline went days
    without output while every run looked healthy.
    """

    def test_dispatch_guard_is_wired(self):
        workflow = open(".github/workflows/daily-news-auto-short.yml", encoding="utf-8").read()
        self.assertIn("Refuse to report success when a dispatch produced no video", workflow)
        self.assertIn("github.event_name == 'workflow_dispatch'", workflow)
        self.assertIn("steps.result.outputs.outcome == 'skipped'", workflow)
        self.assertIn("::error title=Daily news Short not produced::", workflow)
        # The guard reads the recorded reason, so the annotation is actionable.
        self.assertIn("skip_reason", workflow)


class PackageCertificationHandoffTests(unittest.TestCase):
    """Run 52501938797: a complete MP4 failed certification it could not measure.

    The package audit listed final_mp4, captions, QA report and scorecard, and
    narration QA measured WER 0.000, yet the run failed with

      unresolved verification_gap: independent QA could not evaluate the
      mandatory gate 'artifact_binding'

    The manifest that binds the bytes is written by the packaging step, which
    runs after the build step. Certification therefore moves to that step — and
    is never dropped.
    """

    def _report(self, rows):
        return {"remaining_blockers": rows}

    def test_binding_gap_without_a_package_is_deferred(self):
        import tempfile
        from pathlib import Path
        from scripts.build_with_recovery import _awaiting_package
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "job_1"
            job.mkdir()
            artifact = job / "final.mp4"
            artifact.write_bytes(b"video")
            report = self._report([{"class": "verification_gap",
                                    "detail": "independent QA could not evaluate the mandatory gate "
                                              "'artifact_binding'"}])
            self.assertTrue(_awaiting_package(report, artifact))

    def test_any_other_blocker_still_fails_here(self):
        import tempfile
        from pathlib import Path
        from scripts.build_with_recovery import _awaiting_package
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "job_1"
            job.mkdir()
            artifact = job / "final.mp4"
            artifact.write_bytes(b"video")
            mixed = self._report([{"class": "verification_gap", "detail": "artifact_binding"},
                                  {"class": "sync_defect", "detail": "no scene list"}])
            self.assertFalse(_awaiting_package(mixed, artifact))
            only_sync = self._report([{"class": "sync_defect", "detail": "no scene list"}])
            self.assertFalse(_awaiting_package(only_sync, artifact))

    def test_an_existing_package_is_never_deferred(self):
        import tempfile
        from pathlib import Path
        from scripts.build_with_recovery import _awaiting_package
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "job_1"
            (job / "shared_review_package").mkdir(parents=True)
            artifact = job / "final.mp4"
            artifact.write_bytes(b"video")
            report = self._report([{"class": "verification_gap", "detail": "artifact_binding"}])
            self.assertFalse(_awaiting_package(report, artifact))

    def test_output_render_cannot_hide_existing_package_in_job_directory(self):
        import tempfile
        from pathlib import Path
        from scripts.build_with_recovery import _awaiting_package
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "build" / "job_5"
            (job / "shared_review_package").mkdir(parents=True)
            video = Path(tmp) / "output" / "shorts_5.mp4"
            video.parent.mkdir()
            video.write_bytes(b"video")
            report = self._report([{"class": "verification_gap", "detail": "artifact_binding"}])
            report["package_dir"] = str(job)
            self.assertFalse(_awaiting_package(report, video))

    def test_packaging_enforces_the_gates_it_can_measure(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from scripts import package_build_for_review as packager
        with tempfile.TemporaryDirectory() as tmp:
            build, video = Path(tmp) / "job_1", Path(tmp) / "shorts_1.mp4"
            build.mkdir()
            video.write_bytes(b"video")
            with patch("src.scene_repair.load_build_inputs", return_value={}), \
                 patch("src.scene_repair.run_final_qa",
                       return_value={"status": "FAIL",
                                     "blocking_failures": ["artifact_binding: no SHA-256 recorded"]}):
                self.assertEqual(packager._certify_package(build, video), 2)
            with patch("src.scene_repair.load_build_inputs", return_value={}), \
                 patch("src.scene_repair.run_final_qa",
                       return_value={"status": "UNAVAILABLE", "error": "no renderable artifact"}):
                self.assertEqual(packager._certify_package(build, video), 1)
            with patch("src.scene_repair.load_build_inputs", return_value={}), \
                 patch("src.scene_repair.run_final_qa", return_value={"status": "PASS"}):
                self.assertEqual(packager._certify_package(build, video), 0)
