# External repository integration audit (2026-12-25)

Scope: the four selected upstream repositories and their runtime integration into the
studio. Method: code-path inspection of every install/runtime call site, workflow wiring
review, test-coverage review, and live CI evidence (run IDs cited). Companion contracts
introduced by this audit: `core/upstream_repository.py` (standardized pinned provisioning),
`core/local_capabilities.py` (one availability report routed through the provider contract),
and `core/health.py` capability probes.

## Verdicts at a glance

| # | Repository | Capability | Install path | Runtime call path | Live execution evidence | Fallback behavior |
|---|---|---|---|---|---|---|
| 1 | `moiensaboohi/docuframe` @ `b984cd46` | Curated documentary research/render CLI | `docuframe-acceptance.yml` via `core.upstream_repository` (verified pinned checkout + provenance) | `src/code_video_docuframe.py` adapter (`prepare`/`preview`/`finish`), driven by `src/code_video_docuframe_run.py` from the unified controller (`ENGINE_DOCUFRAME`) | docuframe-acceptance: real upstream CLI renders two fixture films (last green 2026-12-13; re-dispatched on the audit head); research-acceptance green 2026-12-24; unified-studio green 2026-12-22 | `docuframe doctor` gates every stage; binary missing → `FileNotFoundError` fail-closed; health probe `animation:docuframe` WARN (DF-001 hint) |
| 2 | `OpenTalker/SadTalker` @ `ede53c59` | Audio-driven presenter clips | `make_longform.yml` (presenter_mode=sadtalker) via `core.upstream_repository` (was an unpinned `--depth 1` clone — defect fixed) + venv + `download_models.sh` | `core/presenter.py:generate_section_presenter`, called from the longform runtime (`core/pipeline.py`) only with `PRESENTER_ENABLED=1` | Provisioning executes on every presenter-mode longform dispatch; true inference requires a GPU host, so clip generation evidence is fail-closed unit tests + provisioning provenance (honest limit) | Disabled by default → `None` (programmatic presenter path continues); enabled-but-missing repo/checkpoints → `RuntimeError` fail-closed; clip validated by `presenter_quality` |
| 3 | `wide-trace/open-higgsfield` @ `b16a0efe` (client contract); camera workflow adapted from `Autom8AI/Open-Higgsfield-AI` | Hosted image/video generation (paid) + deterministic cinematic prompt planning | No runtime install — the client contract is vendored in `core/higgsfield_client.py` against a pinned upstream snapshot (`config/providers/higgsfield_catalog.json`) | `core/cinematic_shot_planner.py` feeds storyboards (prompt-only); the paid client routes through `core/provider_runtime.py` with budget/cache/circuit-breaker | Contract exercised by 20+ unit tests (pinned snapshot enforcement, retry/cache/NSFW/5xx semantics); **no paid call is ever made** — `enabled=False` by policy | Unconfigured/unauthorized → `ProviderUnavailable` before any request; ambiguous 5xx never retried; cache prevents duplicate paid submissions |
| 4 | `Lightricks/LTX-Video` via OpenVINO GenAI | Local text-to-video backend | `openvino-ltx-local-gpu.yml` exports/caches the INT8 model on a self-hosted Intel Iris Xe runner | `core/openvino_video.py:generate_ltx_video` ← two entry contracts: `core/images.py:generate_ai_video` (AI_VIDEO_PROVIDER=openvino) and `core/asset_studio.py` (explicit provider) | **Zero successful executions to date** (workflow dispatches cancelled 2026-11-10 — needs the user's Intel PC runner online); adapter fail-closed paths unit-tested | Missing model dir/runtime/device → `False` with reason; callers raise fail-closed (`RuntimeError`) and never substitute paid or archival sources; archival prompts refused before provider dispatch |

## Duplicate and conflicting implementations — resolutions in this audit

1. **Unpinned SadTalker clone** (make_longform) vs the pinned-docuframe contract: both
   installs now go through `core/upstream_repository.py` — one verified, provenance-recorded
   provisioning path for every upstream repository.
2. **Dual LTX gating contract**: `core/images.py` gated the *local, zero-cost* openvino
   provider behind `FREE_ONLY_MODE`/`AI_VIDEO_ENABLED` (paid-protection gates), while
   `core/asset_studio.py` dispatched it without them. Resolved: the local openvino branch
   is dispatched before the paid-protection gates (local generation is authorized by its
   model configuration; the adapter still fails closed), paid providers keep both gates,
   and the archival-prompt refusal stays above every provider.
3. **Doc/code upstream mismatch**: `docs/FREE_CINEMA_STUDIO.md` referenced only
   `Autom8AI/Open-Higgsfield-AI` while the paid client pins `wide-trace/open-higgsfield`.
   The doc now names both roles explicitly (prompt-workflow adaptation vs audited client
   contract) and points to the shared provisioning/capability modules.
4. **Availability reporting gap**: docuframe had a health probe; SadTalker, LTX and the
   hosted client did not. All four now appear as `capability:*` rows in
   `python run.py doctor` (WARN when unprovisioned, honest reasons, no secrets).

## Runtime-integration verification (not just installation)

- Install-time: `core/upstream_repository.py` verifies `rev-parse HEAD == pinned commit`
  (fetching the pin explicitly when a shallow clone lacks it) and refuses to switch an
  existing checkout silently. Provenance JSON lands beside every checkout.
- Runtime: each capability keeps its execution adapter (docuframe CLI stages, SadTalker
  inference wrapper, LTX pipeline wrapper, higgsfield client) with fail-closed error
  semantics; `core/local_capabilities.py` reports provisioned/enabled state for routing and
  health; the provider contract (`provider_runtime`) owns retries/budget/cache for the
  hosted client.

## Evidence of successful execution (acceptance trail)

- Docuframe: `docuframe-acceptance.yml` renders the pinned upstream's real fixture film
  plus a V2-converted dossier through our adapter (`adapter.prepare`, upstream
  `docuframe make --yes --draft`, `docuface check`, MP4/subtitle/manifest assertions).
  Re-dispatched on the audit head — run ID recorded in the ledger entry.
- Unified controller routing (incl. docuframe engine): unified-studio run 51021699200
  (2026-12-22, SUCCESS). Docuframe research path: research-acceptance run 51530832925
  (2026-12-24, SUCCESS).
- SadTalker: presenter adapter contract tests (`tests/test_presenter.py`), provisioning
  provenance from the next presenter-mode longform dispatch; GPU inference remains an
  explicit hardware prerequisite (documented, not faked).
- OpenHiggsfield: no live paid call by policy; contract-level verification is the evidence
  (`tests/test_higgsfield_client.py`).
- LTX/OpenVINO: no successful live generation yet — **requires the self-hosted Intel Iris Xe
  runner** (user hardware). Everything verifiable without it is verified; the gap is recorded
  honestly and the acceptance for this capability stays open until a runner-backed execution.
