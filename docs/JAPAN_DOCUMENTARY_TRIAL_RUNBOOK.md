# Japan documentary trial — runbook and readiness

Status: **PREPARED, NOT AUTHORIZED, NOT RUN.** No provider request, render, upload or
publishing action described here has been executed for this trial on the current branch.

## 1. What the trial is

One controlled, **free-only** production run of the documentary pipeline using the
committed request at `.github/documentary-production-request.json`:

```json
{
  "topic": "JAPAN: THE MIRACLE OF REBIRTH — How Japan Rose from the Ashes of World War II",
  "category": "history",
  "semantic_review": true,
  "minutes": "18",
  "language": "english",
  "channel_profile": "standard",
  "voice_gender": "male",
  "presenter_mode": "talking_avatar_auto",
  "visual_mode": "video_first",
  "run_request_id": "japan-miracle-claim-integrity-trial-2026-12-03"
}
```

It exists to prove three things that code review cannot: a documentary can pass the
research, claim, source and language gates on a real topic; it renders to a playable
MP4; and the result can be reviewed and, only if separately approved, uploaded
**PRIVATE** with a remote privacy read-back.

## 2. Offline preflight (completed)

| Check | Result | Evidence |
|---|---|---|
| Request parses and every value is an allowed workflow choice | **PASS** | `resolve_documentary_request.py` with a simulated PR event returns `run: true`, `minutes: 18`, `language: english`, `semantic_review: true`. |
| Claim/source/language gates fail closed in code | **PASS (unit)** | `tests/test_claim_integrity*.py`, Hinglish/language gates, `tests/test_documentary_*`; full local suite green. |
| Narration must be present, matching and screened | **PASS (unit + offline FFmpeg)** | voice-stage checks, render identity, `tests/test_narration_signal.py`, `tests/test_render_identity.py`. |
| Review package refuses unbound or stale render evidence | **PASS (unit)** | `tests/test_longform_review_package.py`, `tests/test_review_release_e2e.py`. |
| Private upload records only after channel and privacy read-back | **PASS (unit)** | `tests/test_uploader_private.py`, `tests/test_review_contract.py`. |

None of this replaces a production run: the gates have not been exercised against a
freshly generated 18-minute script on this topic.

## 3. What is still missing before dispatch

These must be answered explicitly by the repository owner. They are not inferred.

1. **Authorization** to spend GitHub Actions runner minutes and call the free providers
   configured in the workflow (Gemini free tier, Edge/Chatterbox TTS, archival sources).
   Zero-paid policy stays in force: no paid model, no paid stock media, no paid voice.
2. **Credential presence.** The workflow needs `GEMINI_API_KEY`, and optionally
   `CLOUDFLARE_*`, `DVIDS_*`, `NARA_*`, `EUROPEANA_*`. Secret listings are not readable
   from this session (HTTP 403), so their presence is **UNVERIFIED**. Earlier PR runs
   reached script generation, which suggests at least one research credential works, but
   visual and voice provider access is unproven.
3. **Diagnostic artifact retention** — how long the failed-run diagnostics and any
   render artifacts may be kept, and whether logs may contain provider text.
4. **Human reviewer** — a named person who will watch the full MP4 and check claims,
   captions, rights and disclosure. Automated QA is not human review.
5. **YouTube decision** — whether a private upload attempt is permitted after review, and
   which test channel is authorized. Without both, the trial stops at the review package.

## 4. Dispatch (only after 1–5 are answered)

Dispatch is deliberately manual:

```bash
gh workflow run make_longform.yml \
  --ref main \
  -f topic="JAPAN: THE MIRACLE OF REBIRTH — How Japan Rose from the Ashes of World War II" \
  -f category=history -f minutes=18 -f language=english \
  -f channel_profile=standard -f voice_gender=male \
  -f presenter_mode=talking_avatar_auto -f visual_mode=video_first \
  -f semantic_review=true
```

Do **not** add `[documentary-run]` to an ordinary commit: that marker triggers a
provider-backed build from a pull request. Prefer a dispatch on a commit whose CI is
already green, and record the exact commit SHA in the trial log.

## 5. Evidence to preserve

- The workflow run URL, commit SHA, request JSON and resolved inputs.
- `research_verification_report.json`, `claim`/source audit output, script JSON,
  `narration_synthesis_report.json`, `documentary_render_identity.json`,
  `visual_review_report.json`, `licenses.csv`, `credits.txt`, `quality_report.json`,
  `audio_quality_report.json`, the MP4 and its SHA-256.
- The review package and its summary, plus the identity of the human reviewer and date.
- Any provider errors, with secrets redacted.

## 6. Result classification

Record exactly one per run, with evidence links:

- **PASS** — gates passed, MP4 plays, identity verified, human review complete.
- **PARTIAL** — some stages verified; name them and the missing ones.
- **BLOCKED** — an external dependency (credentials, channel, cost, authorization) stopped it.
- **FAIL** — a gate or render failed; keep the diagnostics and fix the cause.
- **NOT IMPLEMENTED** — the capability does not exist.

A PRIVATE upload is only **PASS** when a fresh API read-back confirms the video ID,
channel and `privacyStatus: private`. A request that returned an ID is not a success.

## 7. Known limitations to state in any report

- Provider mocks, tones and synthetic fixtures do not prove speech quality, factual
  accuracy, visual relevance or rights.
- Local SHA-256 evidence is not a signature; a writer who controls artifacts and records
  together is not detected.
- Locks and intents are local to a runner; the durable duplicate record is the
  `automation-state` branch ledger, which is only as current as the last successful save.
- If the state save fails after an upload, a later run may not know about it. Inspect
  YouTube (including private videos) before any retry.
