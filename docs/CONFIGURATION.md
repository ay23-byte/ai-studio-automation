# Configuration reference

Configuration is environment based. Locally put it in `.env` (loaded by
`dashboard.py`) or export it in the shell; in GitHub Actions it comes from repository
**secrets** (never printed) and **variables**. Nothing here is required for the offline
free paths; empty values fall back to the defaults shown in code.

> Policy: the project is **zero-paid by default**. `FREE_ONLY_MODE=1` blocks paid image/
> video generation. Enabling a paid provider is an owner decision with a cost cap, not a
> configuration tip.

## 1. Runtime locations

| Variable | Default | Purpose |
|---|---|---|
| `AI_STUDIO_DB_PATH` | `db/studio.sqlite` | SQLite job/project database. Tests redirect it to a temp dir. |
| `AI_STUDIO_OUTPUT_DIR` | `output/` | Rendered MP4s and logs. |
| `AI_STUDIO_BUILD_DIR` | `build/` | Per-job stages, evidence, review packages. |
| `AI_STUDIO_STATE_DIR` | `state/` | Duplicate ledger and seen caches. |
| `AI_STUDIO_LOG_DIR` | `<output>/logs` | Run logs. |
| `AI_STUDIO_STATE_BRANCH` | `automation-state` | Branch used by `scripts/persist_state.py`. |
| `AI_STUDIO_RESUME` | on | Guarded resume of an interrupted build; set `0`/`false` to disable. |
| `AI_STUDIO_DB_BACKUPS_KEEP` | `20` (minimum 3) | Number of pre-migration DB backups kept. |

## 2. Providers and keys

| Variable(s) | Used for | Notes |
|---|---|---|
| `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_FALLBACK_MODELS` | Script/research generation | Free-tier eligible. Empty model uses the built-in chain in `core/gemini.py`. |
| `PIXABAY_API_KEY`, `COVERR_API_KEY`, `NARA_API_KEY`, `EUROPEANA_API_KEY`, `DVIDS_API_KEY` | Free archival footage/stills | Optional; missing keys disable that source, they do not fabricate results. |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Free Cloudflare image generation | Disabled by zero-paid policy unless explicitly enabled. |
| `OPENVERSE_CLIENT_ID`, `OPENVERSE_CLIENT_SECRET` | Openverse asset search | Optional. |
| `NVIDIA_API_KEY`, `NVIDIA_TTS_*`, `NVIDIA_IMAGE_*` | Optional NVIDIA services | Off unless enabled. |
| `REPLICATE_API_TOKEN`, `REPLICATE_VIDEO_*` | Optional paid AI video | Blocked by `FREE_ONLY_MODE`; do not enable without authorization. |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` | YouTube upload | Required for any upload; refresh token is a credential. |
| `YT_CHANNEL_ID`, `YT_CHANNEL_HANDLE`, `YT_CHANNEL_VERIFY` | Upload channel verification | When set, an upload refuses a channel mismatch. |

## 3. Narration and voice

| Variable | Meaning |
|---|---|
| `TTS_ENGINE` | `chatterbox` (default in documentary workflows), `edge`, `nvidia_magpie`. |
| `TTS_REQUIRE_ENGINE` | Refuse any other engine. |
| `TTS_REJECT_ROBOTIC_FALLBACK` | Refuse a robotic fallback where allowed. |
| `LONGFORM_ALLOW_ROBOTIC_NARRATION` | Diagnostic escape hatch; the package stays unreleasable. |
| `TTS_RATE`, `TTS_PITCH`, `TTS_OPENING_RATE`, `TTS_CLOSING_RATE` | Delivery shaping. Under `TTS_PROSODY_PROFILE=contextual` they anchor the delivery: the contextual suggestion is applied as a delta bounded by `TTS_CONTEXTUAL_RATE_SPREAD` (default ±3 points, 0–6) and `TTS_CONTEXTUAL_PITCH_SPREAD` (default ±2 Hz, 0–4). |
| `NARRATION_MAX_CHARS_PER_SECOND` | Upper sanity bound on speech rate; non-finite values do not disable it. |
| `TTS_PROSODY_PROFILE` | `contextual` (delivery cues per phrase), `documentary` (restrained explanatory pacing), unset (flat defaults). |
| `TTS_FIXED_DELIVERY` | `1` under the contextual profile uses explicit rate/pitch exactly as configured, with no contextual variation (the qualified flat envelope). |
| `TTS_ENGLISH_SPOKEN_FORMS` | `1` reads deterministic English spoken forms to the voice (numbers, thousands separators, decimals, percentages, four-digit years; `core/spoken_numbers.py`). English production sessions enable it. Authored scripts, captions and the gate's expected transcript are never rewritten; the phrase QA canonicalizes digits and number words on both sides. Ambiguous tokens (`5G`, `CO2`, `v2.1`, non-thousands grouping) are left as written. |
| `CHATTERBOX_REFERENCE_AUDIO_PATH`, `CHATTERBOX_REFERENCE_REQUIRED` | Voice reference and whether a missing reference is fatal. |
| `CHATTERBOX_CFG_WEIGHT`, `CHATTERBOX_PLAYBACK_SPEED`, `CHATTERBOX_TORCH_THREADS` | Chatterbox tuning. |
| `LONGFORM_TARGET_WPM` | Draft word budget for documentaries. The documentary workflow uses 145 WPM for English and 185 WPM for other languages. Local runs can set this environment variable to match their delivery settings. The measured audio runtime still gates rendering. |

## 4. Documentary and Shorts shape

| Variable | Meaning |
|---|---|
| `LONGFORM_LANGUAGE`, `LONGFORM_VISUAL_MODE` | Language and `video_first`/`image_first`. |
| `LONGFORM_MIN_MEASURED_RUNTIME_FRACTION`, `LONGFORM_MAX_MEASURED_RUNTIME_FRACTION` | Measured runtime bounds (defaults 0.80 / 1.10). |
| `LONGFORM_MAX_SHOT_SECONDS`, `LONGFORM_WORDS_PER_VISUAL_BEAT` | Shot planning. |
| `SHORTS_MAX_VISUAL_HOLD_SECONDS`, `LONGFORM_MAX_VISUAL_HOLD_SECONDS` | Longest hold before a reframing cut inside a shot (defaults 2s / 5s, 0 = off). See `docs/MASTER_PRODUCTION_FRAMEWORK.md`. |
| `VISUAL_SEMANTIC_CHECK`, `VISUAL_SEMANTIC_MAX_SHOTS` | Semantic screening of visuals. |
| `SOURCE_EVIDENCE_REQUIRE_SCREENSHOT` | Require real source-page screenshots for data/document beats. |
| `SHORTS_LANGUAGE`, `SHORTS_SUBTITLE_LANGUAGE`, `SHORTS_SCRIPT_ATTEMPTS` | Shorts generation. |
| `SUBTITLE_LANGUAGE`, `SUBTITLE_PRESET`, `SUBTITLE_FONT_LATIN`, `SUBTITLE_FONT_DEVANAGARI` | Captions. |
| `VISUAL_FALLBACK_CARDS`, `VISUAL_FALLBACK_MAX_SHARE` | Labelled fallback graphics and their maximum share. |

## 5. Publishing and release

| Variable | Meaning |
|---|---|
| `PRIVACY` | Upload privacy; workflows force `private`. |
| `ALLOW_PUBLIC_PUBLISH` | Must stay `0` for any automated path; public release is a separate human decision. |
| `UPLOAD_REQUESTED` | Whether a build legacy path requests an upload; review-first workflows ignore it. |
| `PLAYLIST_PRIVACY`, `PUBLISH_AT_IST` | Playlist and scheduling controls; scheduling is disabled in strict private release. |
| `CHANNEL_NAME` | Channel used in prompts, metadata and playlist names. |
| `TOPIC_CATEGORIES` | Topic rotation used by schedulers. |

## 6. Notifications and CI state

| Variable | Meaning |
|---|---|
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, `SLACK_WEBHOOK_URL`, `NOTIFY_WEBHOOK_URL` | Optional failure alerts. Empty disables them. |
| `GITHUB_TOKEN`, `STATE_PUSH_TOKEN` | Credentials used by `persist_state.py` to read/write the `automation-state` branch. Prefer the workflow's `GITHUB_TOKEN`. |
| `GITHUB_RUN_ID`, `GITHUB_REPOSITORY`, `GITHUB_SHA`, `GITHUB_STEP_SUMMARY` | Provided by Actions; used in evidence fingerprints and run summaries. |

## 7. Behaviour when configuration is missing

- Missing optional provider keys disable that provider; the pipeline falls back to
  free/local sources or a labelled graphic card. It never substitutes unrelated media
  silently.
- Missing `GEMINI_API_KEY` fails script generation with a clear error. The daily-news
  writer alone has a model-free attributed template fallback that must pass the same
  grounding checks (`NEWS_TEMPLATE_FALLBACK`, enabled unless set to `0`/`false`).
- Missing FFmpeg/FFprobe stops rendering and real-media tests.
- Missing YouTube credentials stop release; there is no unauthenticated upload path.
- Missing `automation-state` access stops state save; it never falls back to `main`.

## 8. What not to configure

- Do not commit `.env`, OAuth tokens, refresh tokens or API keys.
- Do not set `ALLOW_PUBLIC_PUBLISH=1` in an automated workflow.
- Do not disable `FREE_ONLY_MODE` without an explicit, recorded owner decision.
- Do not point `AI_STUDIO_DB_PATH` or build/output roots into another user's tree or a
  shared public directory.
