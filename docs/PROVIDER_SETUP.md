# Provider setup

How to configure each external service, what it costs, and what happens when it is
missing. The project is **zero-paid by default** (`FREE_ONLY_MODE=1`); enabling a paid
provider is an owner decision with a cost cap and is not described as a setup step here.

## 1. Script and research — Google Gemini (free tier)

- Create an API key in Google AI Studio and set `GEMINI_API_KEY` (Actions secret
  `GEMINI_API_KEY`).
- The default model chain lives in `core/gemini.py`
  (`gemini-3.8-flash` → `gemini-3.7-flash` → … → lite models). `GEMINI_PROFILE=longform`
  selects the long-form chain (`gemini-3.1-flash-lite` first); `GEMINI_MODEL` and
  `GEMINI_FALLBACK_MODELS` override both.
- Free-tier quotas apply per project and change over time; a quota error is a provider
  failure, not a reason to swap in a paid model. If generation fails, the build stops
  with an error rather than shipping a template script in production paths.
- Missing key: generation fails closed.

## 2. Narration — Edge TTS, Chatterbox, optional NVIDIA

**Edge TTS (default for Shorts/news, no key).** Network access to Microsoft's endpoint;
voices come from `VOICE_HINDI`, `VOICE_ENGLISH`, `VOICE_FEMALE`,
`VOICE_ENGLISH_FEMALE`. It is free but rate-limited and occasionally returns
`NoAudioReceived`; the pipeline retries voices and fails if narration is incomplete.

**Chatterbox (documentary narrator in CI).**

```bash
pip install chatterbox-tts          # several GB of PyTorch
export TTS_ENGINE=chatterbox
export CHATTERBOX_REFERENCE_AUDIO_PATH=/path/to/reference.wav
export CHATTERBOX_REFERENCE_REQUIRED=true
```

- The reference recording is a **private** asset; never commit it. The `make_shorts`
  workflow can fetch it from a separate private repository (see the workflow's
  "voice recording" step) and a scheduled run that cannot fetch it will fail rather than
  use a robotic voice.
- `ALLOW_CHATTERBOX_ON_CI=true` is required for CI use of Chatterbox.
- Missing reference with `CHATTERBOX_REFERENCE_REQUIRED=true` => fail closed.

**NVIDIA (optional).** `NVIDIA_API_KEY`, `NVIDIA_TTS_ENABLED`, `NVIDIA_TTS_MODEL`,
`NVIDIA_TTS_VOICE`. Off by default.

## 3. Visuals — free sources and local rendering

Keys are optional; a missing key disables that source instead of fabricating footage.

| Source | Variables | Notes |
|---|---|---|
| Pexels/Pixabay-style stills and clips | `PIXABAY_API_KEY` | Free tier; attribution recorded. |
| Coverr | `COVERR_API_KEY` | Free stock clips. |
| US National Archives | `NARA_API_KEY` | Archival footage. |
| Europeana | `EUROPEANA_API_KEY` | Cultural heritage media; rights vary — the licence register records them. |
| DVIDS | `DVIDS_API_KEY`, `DVIDS_API_REFERER` | Military archive; referer must be set. |
| Openverse | `OPENVERSE_CLIENT_ID`, `OPENVERSE_CLIENT_SECRET` | CC-licensed search. |
| Cloudflare images | `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Disabled by zero-paid policy unless explicitly enabled. |
| Local OpenVINO video | `OPENVINO_LTX_MODEL_DIR` | Local model, no key; absent model means no synthetic video. |
| Gemini/Imagen-style generation | same `GEMINI_API_KEY` | Only where the code path allows it; images are labelled and recorded as generated. |

**Paid video (Replicate, MuAPI, similar)** is blocked by `FREE_ONLY_MODE` and by the
zero-paid policy. Do not enable it without a recorded authorization and cost cap.

## 4. YouTube (private upload only)

1. Create an OAuth client (Desktop) in Google Cloud, enable **YouTube Data API v3** and
   **YouTube Analytics API**.
2. Download `client_secret.json` locally (git-ignored) and run:

   ```bash
   python get_refresh_tokens.py
   ```

   It requests `youtube.upload`, `youtube`, `youtube.force-ssl`, `yt-analytics.readonly`
   and `youtube.readonly`, and prints a refresh token.
3. Store `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` as Actions secrets, and
   `YT_CHANNEL_ID` (and optionally `YT_CHANNEL_HANDLE`) as repository variables.
4. Uploads are **PRIVATE only**. The release workflow requires the human approval inputs
   (`confirm_private_upload`, `confirm_prior_attempts_checked`) and verifies the channel
   and privacy via API before recording success.

Never paste the refresh token into an issue, chat or commit. Rotate it if it leaks.

## 5. Notifications (optional)

`TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, `SLACK_WEBHOOK_URL` or
`NOTIFY_WEBHOOK_URL`. Empty values disable alerts; failures are still visible in the run
summary and logs.

## 6. Failure policy

- A provider error is retried a bounded number of times, then recorded.
- A missing/unusable visual becomes a **labelled local graphic card**, never unrelated
  stock passed off as the subject.
- A missing or robotic narrator stops a documentary before rendering (the long-form
  escape hatch produces an unreleasable diagnostic build).
- Provider success is never inferred from a request: media is probed and hashed, and an
  upload is only "uploaded" after the API read-back.
