"""Milestone 1 regression tests for the protected production surface.

These tests read a manifest generated from the audited baseline commit.  They
must stay dependency-free: ``daily-news-shorts.yml`` installs only requests and
Pillow, and protected-workflow integrity must not depend on optional packages.

A failure here means either a protected file changed or the manifest was
regenerated without an explicit, reviewed decision.  Neither case should be
silently accepted as "CI is green".
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "docs" / "audit" / "protected-workflow-manifest.json"
GENERATOR_PATH = ROOT / "scripts" / "audit" / "generate_protected_manifest.py"

EXPECTED_BASELINE = "bdb6f82180a22e5ad7532372c3cbd1dc531d95c9"
EXPECTED_SCHEDULES = {
    "daily-news-auto-short.yml": ["45 2 * * *", "45 13 * * *"],
    "daily-news-shorts.yml": ["30 2 * * *", "30 13 * * *"],
    "make_longform.yml": ["0 13 * * 0"],
    "make_shorts.yml": ["30 3 * * *"],
}
EXPECTED_SECRETS = {
    "CHATTERBOX_REFERENCE_TOKEN", "CEREBRAS_API_KEY", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "COVERR_API_KEY",
    "DISCORD_WEBHOOK_URL", "DVIDS_API_KEY", "DVIDS_API_REFERER", "EUROPEANA_API_KEY",
    "GEMINI_API_KEY", "GITHUB_MODELS_TOKEN", "GITHUB_TOKEN", "GROQ_API_KEY", "KAGGLE_API_TOKEN", "KAGGLE_KEY",
    "KAGGLE_USERNAME", "MISTRAL_API_KEY", "NARA_API_KEY", "NASA_API_KEY", "NVIDIA_API_KEY",
    "OPENALEX_API_KEY", "OPENROUTER_API_KEY", "OPENVERSE_CLIENT_ID", "OPENVERSE_CLIENT_SECRET", "PIXABAY_API_KEY",
    "REPLICATE_API_TOKEN", "SLACK_WEBHOOK_URL", "SMITHSONIAN_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
    "YOUTUBE_API_KEY", "YOUTUBE_DATA_API_KEY", "YT_API_KEY", "YT_CLIENT_ID",
    "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN",
}
EXPECTED_VARIABLES = {
    "STUDIO_SHORTS_FRAME_REVIEW",  # Opt-in final-frame checks for general Shorts.
    "STUDIO_RESEARCH_CATALOGS",  # Optional public research leads only.
    "AUTOMATIC_PRIVATE_RELEASE",
    "CHATTERBOX_REFERENCE_REPO", "GENERAL_SHORTS_VOICE", "TTS_PRONUNCIATION_MAP",
    "BUILD_RECOVERY_ATTEMPTS",
    "DVIDS_API_REFERER",
    "FOOTAGE_CONTACT",
    "GEMINI_FALLBACK_MODELS",
    "GEMINI_FALLBACK_MODELS_LONGFORM",
    "GEMINI_MODEL",
    "GEMINI_MODEL_LONGFORM",
    "KAGGLE_KERNEL_SLUG",
    "NVIDIA_IMAGE_ENABLED",
    "NVIDIA_IMAGE_MODEL",
    "NVIDIA_LLM_MODEL",
    "NVIDIA_TTS_MODEL",
    "NVIDIA_TTS_VOICE",
    "REPLICATE_VIDEO_MODEL",
    "YT_CHANNEL_HANDLE",
    "YT_CHANNEL_ID",
}
EXPECTED_TRIGGERS = {
    "daily-news-auto-short.yml": ["workflow_dispatch", "schedule"],
    "daily-news-shorts.yml": ["schedule", "workflow_dispatch"],
    "make_longform.yml": ["workflow_dispatch", "schedule", "pull_request"],
    "make_shorts.yml": ["workflow_dispatch", "schedule"],
    "release_documentary_auto.yml": ["workflow_run"],
    "release_documentary_private.yml": ["workflow_dispatch"],
    "release_shorts_private.yml": ["workflow_dispatch"],
    "manual-youtube-private-upload.yml": ["workflow_dispatch"],
}
UPLOAD_WORKFLOWS = {"release_documentary_private.yml", "release_shorts_private.yml"}
REVIEW_ONLY_WORKFLOWS = {"make_shorts.yml", "daily-news-auto-short.yml", "release_documentary_auto.yml"}


def _load_generator():
    spec = importlib.util.spec_from_file_location("protected_manifest_generator", GENERATOR_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _load_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ProtectedWorkflowManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = _load_manifest()
        cls.generator = _load_generator()

    def test_baseline_identity_and_schema(self):
        self.assertEqual(self.manifest["schema_version"], 1)
        self.assertEqual(self.manifest["baseline"]["commit"], EXPECTED_BASELINE)
        self.assertEqual(self.manifest["baseline"]["repository"], "ay23-byte/ai-studio-automation")
        self.assertEqual(self.manifest["baseline"]["channel_handle"], "@engineeringphysics-n5g")
        self.assertEqual(self.manifest["invariants"]["production_privacy_status"], "private")
        self.assertFalse(self.manifest["invariants"]["public_publish_allowed_in_protected_workflows"])
        self.assertFalse(self.manifest["invariants"]["automatic_public_release"])

    def test_manifest_matches_a_fresh_read_of_the_checkout(self):
        # The manifest must be reproducible; report the exact stale section.
        generated = self.generator.build_manifest()
        differences = []
        for section in sorted(set(self.manifest) | set(generated)):
            if self.manifest.get(section) == generated.get(section):
                continue
            stored_section = self.manifest.get(section)
            generated_section = generated.get(section)
            if isinstance(stored_section, dict) and isinstance(generated_section, dict):
                changed = [key for key in sorted(set(stored_section) | set(generated_section))
                           if stored_section.get(key) != generated_section.get(key)]
                details = []
                if section == "workflows":
                    for workflow in changed:
                        old_workflow = stored_section.get(workflow, {})
                        new_workflow = generated_section.get(workflow, {})
                        fields = [field for field in sorted(set(old_workflow) | set(new_workflow))
                                  if old_workflow.get(field) != new_workflow.get(field)]
                        details.append(f"{workflow}: {fields}")
                differences.append(f"{section}: {details or changed}")
            else:
                differences.append(section)
        self.assertEqual(self.manifest, generated, "Protected manifest differs in: " + "; ".join(differences))

    REMEDIATION = (
        "This guard is intentional: a protected surface change must be an explicit,"
        " reviewed decision. To accept the change, run"
        " `python scripts/audit/generate_protected_manifest.py` and commit"
        " `docs/audit/protected-workflow-manifest.json` in the same pull request, so"
        " the diff shows exactly which production behaviour moved. Branch pushes listed"
        " in .github/workflows/regenerate-protected-manifest.yml get this automatically;"
        " any other branch can run it with 'gh workflow run"
        " regenerate-protected-manifest.yml -f branch=<branch>'."
    )

    def _drift(self, section: str) -> tuple[list[str], list[str]]:
        """Return (missing_or_removed, hash-changed) for one manifest section."""
        recorded = self.manifest[section]
        missing = [relative for relative in recorded if not (ROOT / relative).is_file()]
        changed = [relative for relative, digest in sorted(recorded.items())
                   if (ROOT / relative).is_file() and _sha(ROOT / relative) != digest]
        return missing, changed

    def test_protected_workflow_file_set_and_hashes_are_unchanged(self):
        expected_paths = {str(p.relative_to(ROOT))
                          for p in (ROOT / ".github" / "workflows").glob("*.yml")
                          if p.name != "chatterbox-audio-validation.yml"}
        expected_paths |= {str(p.relative_to(ROOT))
                           for p in (ROOT / ".github").iterdir() if p.is_file()}
        self.assertEqual(set(self.manifest["immutable_files"]), expected_paths)
        missing, changed = self._drift("immutable_files")
        self.assertFalse(missing, "protected file disappeared: " + ", ".join(missing))
        self.assertFalse(changed,
                         "protected workflow/config file changed: " + ", ".join(changed)
                         + ". " + self.REMEDIATION)

    def test_monitored_production_modules_are_unchanged(self):
        self.assertGreater(len(self.manifest["monitored_files"]), 100)
        for gate in ("src/visual_content_qa.py", "src/final_video_qa.py",
                     "src/scene_repair.py", "src/render_capacity.py"):
            self.assertIn(gate, self.manifest["monitored_files"])
        missing, changed = self._drift("monitored_files")
        # Report every drifted module at once: failing on the first one made a
        # routine change look like a single mystery edit and gave no way to act
        # on it, which is how pull requests ended up stuck red (audit 01).
        self.assertFalse(missing, "production module disappeared: " + ", ".join(missing))
        self.assertFalse(changed,
                         f"{len(changed)} monitored production module(s) changed: "
                         + ", ".join(changed[:40])
                         + (" ..." if len(changed) > 40 else "")
                         + ". " + self.REMEDIATION)

    def test_schedules_are_exactly_the_baseline_schedules(self):
        self.assertEqual(self.manifest["schedules"], EXPECTED_SCHEDULES)
        # The added unscheduled internal voice audition workflow is also protected and audited.
        # Includes the audited manifest-maintenance workflow; no scheduled workflow was added.
        # longform-acceptance.yml, v3-reliability-acceptance.yml, and
        # phase1-reliability-evidence.yml are explicitly audited Phase 1 acceptance/evidence
        # workflows (unscheduled, no secrets, no upload).
        # unified-studio.yml is the Phase 2 unified controller acceptance
        # workflow (unscheduled, no secrets, artifact upload only).
        # research-acceptance.yml is the Phase 4 §7.9 research/claim acceptance
        # workflow (unscheduled, no secrets, artifact upload only).
        # resource-exhaustion-drill.yml is the A01-A12 real-render
        # resource-exhaustion drill (unscheduled, no secrets, artifact upload only).
        # PN-010 adds one explicitly audited, unscheduled, artifact-only test.
        # phase8-acceptance.yml is the Phase 8 matrix workflow (unscheduled,
        # dispatch-only; reads stock-provider secrets like production news).
        self.assertEqual(self.manifest["invariants"]["protected_workflow_count"], 51)
        renderer = self.manifest["workflows"]["renderer-provisioning.yml"]
        self.assertEqual(renderer["schedules"], [])
        self.assertEqual(set(renderer["triggers"]), {"workflow_dispatch", "pull_request"})
        self.assertEqual(renderer["secrets"], [])
        self.assertEqual(renderer["variables"], [])
        self.assertEqual(renderer["upload_lines"], [])
        self.assertEqual(renderer["artifact_names"], ["renderer-smoke"])
        smoke = self.manifest["workflows"]["narration-live-smoke.yml"]
        self.assertEqual(smoke["schedules"], [])
        self.assertEqual(set(smoke["triggers"]), {"workflow_dispatch", "pull_request"})
        self.assertEqual(smoke["secrets"], [])
        self.assertEqual(smoke["variables"], [])
        self.assertEqual(smoke["upload_lines"], [])
        self.assertEqual(smoke["artifact_names"], [
            "narration-live-smoke-aggregate",
            "narration-live-smoke-repeat-1",
            "narration-live-smoke-repeat-2",
            "narration-live-smoke-repeat-3",
        ])
        self.assertEqual(smoke["timeout_minutes"], ["240"])
        workflow_text = (ROOT / ".github" / "workflows" / "narration-live-smoke.yml").read_text(encoding="utf-8")
        self.assertIn("contents: read", workflow_text)
        self.assertIn("persist-credentials: false", workflow_text)
        self.assertIn("run: python -m tools.repeated_narration_smoke", workflow_text)
        self.assertEqual(workflow_text.count("if-no-files-found: error"), 4)
        # PN-016: the full duration matrix is unscheduled and artifact-only.
        matrix = self.manifest["workflows"]["narration-duration-acceptance.yml"]
        self.assertEqual(matrix["schedules"], [])
        self.assertEqual(set(matrix["triggers"]), {"workflow_dispatch", "pull_request"})
        self.assertEqual(matrix["secrets"], [])
        self.assertEqual(matrix["variables"], [])
        self.assertEqual(matrix["upload_lines"], [])
        self.assertEqual(matrix["artifact_names"], [
            "pn016-duration-verdict",
            "pn016-evidence-${{ matrix.language }}-${{ matrix.minutes }}",
            "pn016-summary-${{ matrix.language }}-${{ matrix.minutes }}",
            "pn016-summary-hindi-1",
        ])
        matrix_text = (ROOT / ".github" / "workflows" / "narration-duration-acceptance.yml").read_text(encoding="utf-8")
        self.assertIn("contents: read", matrix_text)
        # Short gates protect the expensive stage. Once a stage starts,
        # retain every case result and require all 18 in the aggregate.
        self.assertNotIn("fail-fast: true", matrix_text)
        self.assertEqual(matrix_text.count("fail-fast: false"), 3)
        self.assertNotIn("actions/cache/", matrix_text)
        self.assertIn('STUDIO_QWEN_CACHE_ONLY: "0"', matrix_text)
        self.assertIn("test \"$FIVE_MINUTE_RESULT\" = success", matrix_text)
        self.assertIn("name: pn016-summary-hindi-1", matrix_text)
        self.assertIn("--hindi-preflight hindi-preflight/case.json", matrix_text)
        self.assertIn("minutes: [1]", matrix_text)
        self.assertIn("minutes: [5]", matrix_text)
        self.assertIn("minutes: [30, 20, 15, 10]", matrix_text)
        self.assertEqual(matrix_text.count("language: [english, hindi, hinglish]"), 3)
        self.assertIn("needs: preflight", matrix_text)
        self.assertIn("if: needs.preflight.result == 'success'", matrix_text)
        self.assertIn("needs: [preflight, five_minute]", matrix_text)
        self.assertIn("needs: [preflight, five_minute, case]", matrix_text)
        self.assertIn('test "$PREFLIGHT_RESULT" = success', matrix_text)
        self.assertIn('test "$MATRIX_RESULT" = success', matrix_text)
        self.assertEqual(matrix_text.count("if-no-files-found: error"), 3)
        motion = self.manifest["workflows"]["remotion-render-acceptance.yml"]
        self.assertEqual(motion["schedules"], [])
        self.assertEqual(set(motion["triggers"]), {"workflow_dispatch", "pull_request"})
        self.assertEqual(motion["secrets"], [])
        self.assertEqual(motion["variables"], [])
        self.assertEqual(motion["upload_lines"], [])
        self.assertEqual(motion["artifact_names"], ["remotion-render-acceptance-${{ github.run_id }}"])
        drill = self.manifest["workflows"]["resource-exhaustion-drill.yml"]
        self.assertEqual(drill["schedules"], [])
        self.assertEqual(set(drill["triggers"]), {"workflow_dispatch"})
        self.assertEqual(drill["secrets"], [])
        self.assertEqual(drill["artifact_names"], ["resource-exhaustion-drill"])
        # Docuframe acceptance is an explicitly audited, unscheduled test workflow.
        acceptance = self.manifest["workflows"]["docuframe-acceptance.yml"]
        self.assertEqual(acceptance["schedules"], [])
        self.assertEqual(set(acceptance["triggers"]), {"workflow_dispatch", "pull_request"})
        self.assertEqual(acceptance["secrets"], [])
        self.assertEqual(acceptance["upload_lines"], [])
        self.assertEqual(self.manifest["workflows"]["v2-animation-integration.yml"]["schedules"], [])
        self.assertEqual(set(self.manifest["workflows"]["v2-animation-integration.yml"]["triggers"]),
                         {"workflow_dispatch", "pull_request"})
        longform = self.manifest["workflows"]["longform-acceptance.yml"]
        self.assertEqual(longform["schedules"], [])
        self.assertEqual(set(longform["triggers"]), {"workflow_dispatch", "pull_request"})
        self.assertEqual(longform["secrets"], [])
        self.assertEqual(longform["upload_lines"], [])
        reliability = self.manifest["workflows"]["v3-reliability-acceptance.yml"]
        self.assertEqual(reliability["schedules"], [])
        self.assertEqual(set(reliability["triggers"]), {"workflow_dispatch", "pull_request"})
        phase1_evidence = self.manifest["workflows"]["phase1-reliability-evidence.yml"]
        self.assertEqual(phase1_evidence["schedules"], [])
        self.assertEqual(set(phase1_evidence["triggers"]), {"workflow_dispatch", "pull_request"})
        self.assertEqual(phase1_evidence["secrets"], [])
        self.assertEqual(phase1_evidence["upload_lines"], [])
        self.assertEqual(reliability["secrets"], [])
        self.assertEqual(reliability["upload_lines"], [])

    def test_secret_and_variable_names_are_unchanged(self):
        self.assertEqual(set(self.manifest["secrets"]), EXPECTED_SECRETS)
        self.assertEqual(set(self.manifest["variables"]), EXPECTED_VARIABLES)
        self.assertEqual(self.manifest["secrets"], sorted(self.manifest["secrets"]))
        self.assertEqual(self.manifest["variables"], sorted(self.manifest["variables"]))

    def test_optional_frame_review_is_scoped_to_general_shorts(self):
        actual = {name for name, workflow in self.manifest["workflows"].items()
                  if "STUDIO_SHORTS_FRAME_REVIEW" in workflow["variables"]}
        self.assertEqual(actual, {"make_shorts.yml"})
        text = Path(".github/workflows/make_shorts.yml").read_text(encoding="utf-8")
        self.assertIn("vars.STUDIO_SHORTS_FRAME_REVIEW || '0'", text)

    def test_documentary_discovery_secrets_are_scoped_to_longform(self):
        # PR #612 adds two optional discovery credentials; no publishing or
        # other production workflow may receive them.
        for secret in ("OPENALEX_API_KEY", "SMITHSONIAN_API_KEY"):
            actual = {name for name, workflow in self.manifest["workflows"].items()
                      if secret in workflow["secrets"]}
            self.assertEqual(actual, {"make_longform.yml"})

    def test_critical_workflow_triggers_are_unchanged(self):
        for name, triggers in EXPECTED_TRIGGERS.items():
            with self.subTest(workflow=name):
                self.assertEqual(self.manifest["workflows"][name]["triggers"], triggers)

    def test_dispatch_inputs_are_still_present(self):
        expected = {
            "make_shorts.yml": {"topic", "category", "channel_profile", "language", "narration_voice", "upload", "force"},
            # acceptance_cycle was added for the production-acceptance matrix (Mission 07): twelve of the 24
            # matrix cases are documentary durations, so a dispatched build must be able to declare itself an
            # acceptance cycle. It is a bounded choice defaulting to "0", which records no case at all, and it
            # grants no release authority -- scheduled and ad-hoc builds cannot advance an acceptance streak.
            "make_longform.yml": {"topic", "category", "semantic_review", "minutes", "language",
                                  "channel_profile", "voice_gender", "presenter_mode", "visual_mode",
                                  "acceptance_cycle"},
            # The news build no longer offers an "upload" input: every run of it is judged
            # and released by the automatic path, so there is nothing to request.
            "daily-news-auto-short.yml": {"language"},
            "release_documentary_private.yml": {"source_run_id", "video_sha256", "review_decisions",
                                                "review_decisions_path", "confirm_private_upload",
                                                "confirm_prior_attempts_checked"},
            "release_shorts_private.yml": {"mode", "source_run_id", "video_sha256", "review_decisions",
                                           "review_decisions_path", "confirm_private_upload",
                                           "confirm_prior_attempts_checked"},
        }
        for name, input_names in expected.items():
            with self.subTest(workflow=name):
                self.assertEqual(set(self.manifest["workflows"][name]["dispatch_inputs"]), input_names)

    def test_all_upload_workflows_force_private_and_disable_public_release(self):
        for name in UPLOAD_WORKFLOWS:
            with self.subTest(workflow=name):
                lines = self.manifest["workflows"][name]["privacy_lines"]
                self.assertIn('PRIVACY: "private"', lines)
                self.assertIn('ALLOW_PUBLIC_PUBLISH: "0"', lines)

    def test_no_workflow_uses_a_public_privacy_literal_or_a_non_private_default(self):
        for name in self.manifest["workflows"]:
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertNotIn('privacyStatus: "public"', text)
                self.assertNotIn('privacy_status="public"', text)
                self.assertNotIn("PRIVACY: public", text)
                self.assertNotIn("PRIVACY: unlisted", text)

    def test_release_workflows_still_target_the_configured_channel(self):
        release_workflows = ["release_documentary_private.yml", "release_shorts_private.yml"]
        for name in release_workflows:
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertIn("@engineeringphysics-n5g", text)
                self.assertIn("YT_REFRESH_TOKEN", text)
        # Each review-only workflow must still say, in its own words, that it does not upload.
        # The news build hands its package to the automatic release instead of asking a person.
        notice = {"make_shorts.yml": "REVIEW_REQUIRED",
                  "release_documentary_auto.yml": "REVIEW_REQUIRED",
                  "daily-news-auto-short.yml": "AUTOMATIC_PRIVATE_RELEASE"}
        for name in REVIEW_ONLY_WORKFLOWS:
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertNotIn("YT_REFRESH_TOKEN", text, name)
                self.assertEqual(self.manifest["workflows"][name]["upload_lines"], [], name)
                self.assertIn(notice[name], text, name)

    def test_private_release_entrypoints_are_monitored(self):
        monitored = set(self.manifest["monitored_files"])
        for path in ("core/uploader.py", "core/publish.py", "core/release_gate.py",
                     "core/news_private_release.py", "scripts/upload_documentary_artifact.py",
                     "scripts/release_review_package.py", "scripts/run_daily_news_short.py",
                     "scripts/release_news_private_artifact.py", "run.py", "run_daily.py"):
            self.assertIn(path, monitored)


if __name__ == "__main__":
    unittest.main(verbosity=2)
