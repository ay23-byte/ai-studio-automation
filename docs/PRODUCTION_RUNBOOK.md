# Production runbook

What to run, what to expect, and what each failure means. Companion documents:
`reports/ROOT_CAUSE_ANALYSIS.md`, `reports/PRODUCTION_READINESS.md`,
`reports/KNOWN_LIMITATIONS.md`, `docs/PRODUCTION_FAILURE_LEDGER_2026-12.md`.

## 1. Dispatch the three pipelines

```bash
# General Shorts (vertical 1080x1920, 15-90 s)
gh workflow run make_shorts.yml --ref <branch> \
  -f language=english -f category=physics -f topic="<topic>"

# Daily News Short (vertical, 30-60 s, real verified news)
gh workflow run daily-news-auto-short.yml --ref <branch> -f language=english

# Documentary (horizontal 1920x1080)
gh workflow run make_longform.yml --ref <branch> \
  -f topic="<topic>" -f category=physics -f minutes=5 -f language=english \
  -f semantic_review=false
```

Required secrets (names only, never values): `GEMINI_API_KEY`, at least one of
`GROQ_API_KEY` / `NVIDIA_API_KEY` / `OPENROUTER_API_KEY` / `CEREBRAS_API_KEY` /
`MISTRAL_API_KEY` / `GITHUB_MODELS_TOKEN` for provider fallback, plus
`YOUTUBE_API_KEY` for the news collector. Publishing additionally needs
`YT_CLIENT_ID` / `YT_CLIENT_SECRET` / `YT_REFRESH_TOKEN` and is **not** used for
acceptance.

## 2. Read the outcome correctly

| Annotation pattern | Meaning | Action |
|---|---|---|
| `Daily news Short skipped: No grounded news script could be written (...)` | Neutral skip. The news workflow exits 0 **without producing a video.** | Treat as failure for acceptance. The parenthesised reason names the exact scene and rule. |
| `Shorts script failed content QA ... \| diagnosis: ... invalid scenes: N` | The script gate refused the draft; the diagnosis names the scenes and the offending token. | If the targeted rewrite also failed, the model is not producing the requested language. Check provider health; re-dispatch. |
| `Independent narration phrase QA failed: unresolved=[...]` | A **real** narration defect (dropped/replaced words) or a recognizer limitation. Compare `expected` vs `observed`: a dropped number or clause is real; a spelling/nasal variant is a decoder convention. | Real defect: re-dispatch. Recognizer convention: extend the attested lexicon **with a citation**, never by loosening the gate. |
| `Long-form research dossier is too thin ... [discovery: gdelt=0, leads=0]` | Discovery returned nothing. | Provider/network problem, not a script problem. Do not lower the source thresholds. |
| `Provider rejections: chapter N via <provider>: ...` | The language repair failed on every configured provider. | Check the provider error text; `Invalid language repair` means the reply did not echo the supplied index. |
| `Stage contract rejected success` | A stage ledger is missing entries; the build refuses to certify. | Look for the first missing stage in the ledger and fix that stage. |

## 3. Local verification (no credentials needed)

```bash
python -m pytest tests/test_narration_phrase_qa.py tests/test_hinglish_generation.py \
                 tests/test_news_language_repair.py tests/test_script_engine.py \
                 tests/test_spoken_numbers.py tests/test_protected_workflow_manifest.py -q
```

The protected-manifest test fails whenever a monitored production module
changes. That is intentional: regenerate with
`python scripts/audit/generate_protected_manifest.py` **and explain the change**
in the commit message.

## 4. Accepting a video

1. Download the run artifact.
2. `ffprobe` the MP4: expected 1080×1920 (shorts/news) or 1920×1080
   (documentary), H.264 + AAC, duration inside the requested range.
3. Watch/listen for the defects the gates target: dropped phrases, black frames,
   frozen footage, caption desync, clipping, silence.
4. Confirm the QA report inside the artifact is a pass.
5. Record run id + artifact in `reports/PIPELINE_ACCEPTANCE_MATRIX.md`.

## 5. When a new class of defect appears

1. Reproduce it locally against the shipped function before changing anything.
2. Prefer a **deterministic** rule (a validator, a canonicalisation) over a
   prompt change, and prefer a targeted repair over a full regeneration.
3. Add the run id to the test docstring.
4. Never relax a gate to make CI green. If a gate blocks a fix, record the
   defect as OPEN and stage the repair (see RC-6 for the pattern).
