# Unified studio controller (review-only, opt-in)

`python -m src.studio_controller check project/job.json`
`python -m src.studio_controller run project/job.json`
`python -m src.studio_controller status project/job.json`

These commands reuse existing V3, Production V2 and Docuframe modules. They are
**not** registered with scheduled workflows and **never publish a video**.

## Reviewed Code Video V3

Put narration audio and a previously reviewed V3 scene-array JSON next to
`job.json`. Example job:

```json
{
  "version": 1,
  "mode": "auto",
  "content_type": "physics_short",
  "inputs": {"audio": "voice.wav", "scenes": "scenes.json"},
  "options": {"svg": false, "scientific": false, "routed": false}
}
```

To render a validated scene plan with review-only caption estimates, provide
`inputs: {"audio":"voice.wav","scenes":"scenes.json","transcript":"narration.txt"}`.
The alternative `inputs: {"audio":"voice.wav","script":"narration.txt"}`
uses the existing configured model provider to propose validated scene data.
This does **not** verify scientific factual accuracy. `documentary`
produces 16:9; `news_short` and `physics_short` produce 9:16.
Output is `final.mp4`, scene cache `scene_cache/` and checkpoint
`studio_state.json`. A supplied transcript also produces `captions.srt`
and `captions.timing.json`. This timing is proportional text estimation,
**not forced alignment**; reviewers must verify its correspondence to
the recorded speech. The quality inspector reuses existing FFmpeg audio
loudness, silence and clipping metering and the shared review contract's
complete decode check. Neither a passing scan nor SRT timing certifies release. A technical media gate checks H.264, audio,
orientation, and duration. All outputs still require human editorial review.

## Docuframe staged documentary

Run each stage with a separate reviewed job specification in the **same**
project directory. Research job:

```json
{"version":1,"mode":"docuframe","content_type":"documentary",
 "inputs":{"stage":"research","topic":"Japan's post-war reconstruction"},
 "options":{}}
```

For subjects missing from the curated topic catalogue, supply
`"leads":"reviewed_leads.json"` in the research-stage inputs. This is a
JSON array of 3–12 objects with exactly `publisher`, `title` and an HTTPS
`url`, representing distinct publishers. The fetcher retains its
public-network and redirect restrictions. These leads allow research on
new subjects but **do not constitute automatically verified sources**;
claim support and publisher independence still require editorial review.
Research writes `docuframe_job/research_packet.json` and an editorial
review template. Approval of the exact packet, corroboration, publication
dates, factual claims, licensing and sources remains a human review step.

Change `inputs` to `{"stage":"preview","review":"approved_review.json"}`
in a new job file (or explicitly update the current job file), then run
the preview stage. This calls the existing reviewed-dossier converter and
Docuframe preview adapter. For a manually reviewed Hindi or Hinglish
translation, include `"language":"hi"` or `"language":"hinglish"`
and `"localization":"approved_translation.json"` in preview inputs.
The existing localization service must accept the exact original script
SHA-256 and every translated line; it cannot invent translations.
Once the storyboard and stills are reviewed,
run `{"stage":"finish"}` with the explicit flag:

`python -m src.studio_controller run project/finish.json --approve-stills`

The flag requests a local final render, **not** a YouTube upload or automatic
editorial certification. Docuframe's own checks must still pass.

Stage-specific state files `studio_state.research.json`,
`studio_state.preview.json`, and `studio_state.finish.json` prevent
one stage's job digest from invalidating a different reviewed stage.

## Production V2

```json
{"version":1,"mode":"production_v2","content_type":"documentary",
 "inputs":{"dossier":"reviewed_dossier.json"},"options":{}}
```

This reuses the existing V2 renderer and its quality checks, with its
output rooted at `v2_runs/`. It **refuses** `PV2_UPLOAD=1` and fails
if the result did not pass V2's upload-eligibility checks. This interface
does not replace V2's human-reviewed private release command.

## Trust boundaries and recovery

- Paths must be relative and stay within the project workspace, including
  resolved symbolic links. Scripts and scene plans have size limits.
- Only supported declarative scene kinds or the established engine interfaces
  are accepted; arbitrary generated executable Python is never run.
- A per-workspace OS-backed exclusive file lock rejects concurrent
  runs. Unlike a simple O_EXCL marker, its ownership is released after a
  process exits or crashes. **Do not unlink the lock file**: a remaining
  filename does not mean a running process owns it, and removing it while
  another process holds the inode can cause split-brain rendering.
- After interruption, inspect checkpoints and validate media integrity before
  reusing any result. An in-progress state can only be resumed with identical
  hashed inputs, and previously approved publishing gates stay unchanged.
- Atomic checkpoint files record input-bound SHA-256 and review status. The
  input fingerprint includes narration, scene plan, script, dossier or review
  bytes, as applicable. Changing inputs invalidates the previous checkpoint.
- Media validation is technical only. It does not establish truthfulness,
  copyright permissions, visual relevance, narration quality, or release approval.
- `STILLS_REVIEW_REQUIRED` and `REVIEW_REQUIRED` are *not* production
  certifications. This controller never invokes public or private publishing.


## Opt-in research discovery for new documentary topics

For topics not in the curated source-lead catalogue, the review-only
Docuframe research stage now accepts an explicit discovery flag:

```json
{
  "version": 1,
  "mode": "docuframe",
  "content_type": "documentary",
  "inputs": {
    "stage": "research",
    "topic": "How electromagnetic waves propagate",
    "discover": true
  },
  "options": {}
}
```

Run `python -m src.studio_controller run project/research.json`.
Equivalent standalone command:
`python -m src.code_video_docuframe_run research --workspace project/docuframe_job --topic "How electromagnetic waves propagate" --discover`.

This is an **opt-in candidate discovery feature**, not general factual
verification. It queries two public scholarly metadata indexes (Crossref
and OpenAlex), extracts DOI / publisher landing-page leads, and uses the
existing SSRF-guarded HTML/text fetcher to collect only relevant retrieved
passages. It refuses fewer than three distinct source outlets with usable
passages; it does not manufacture a replacement article or mark a factual
claim established. Search metadata, venue names, exact dates, article
authorship, source independence and source reliability require review.

The output remains `REVIEW_REQUIRED`. The editor must check that each
selected paper is genuinely about the topic, independently published,
accessible, appropriately attributed and supports any proposed claims.
Research packets from an index may be paywalled or irrelevant. Retry with
different reviewed leads rather than bypassing the evidence gate.

Manual `leads` and automatic `discover` are mutually exclusive. The
controller and CLI reject unknown discovery providers and unsafe URLs. No
discovery call is made unless explicitly requested. This feature does not
give the agent authority to write executable code, approve sources, waive
licensing requirements, or upload videos.


## Existing general Shorts engine (review-only)

The canonical original Shorts renderer is now accessible through the same
controller, without duplicating its script engine, asset providers, editor or
source/rights QA. A reviewed scene script is supplied explicitly. For example:

```json
{
  "version": 1,
  "mode": "auto",
  "content_type": "general_short",
  "inputs": {"reviewed_script": "reviewed.json"},
  "options": {"language": "english", "voice_gender": "male"}
}
```

The command `python -m src.studio_controller run project/job.json`
delegates to the existing
`python -m scripts.render_standard_short_review` command in a bounded
subprocess. That script uses the canonical `core.pipeline.build_shorts`
and builds a shared review package. The controller verifies the package is
`REVIEW_REQUIRED`, validates technical/video/audio quality, records the
exact MP4 SHA-256 and saves a workspace checkpoint. A changed MP4 cannot
be silently reused, even if its container still probes successfully.

The mode is **only for `general_short`**. News and scientific Shorts have
separate research, scientific and editorial requirements and must not be
relabeled as a standard Short to evade a gate. This mode explicitly refuses
a YouTube upload and does not provide upload credentials or an upload flag.
No human approval is generated automatically.

Caution: the underlying original build stores working job files in its
existing repository database and `build/job_*` directories. The Studio
Controller places its review bundle under the workspace. Full project
storage isolation, real provider-dependent end-to-end rendering, and
integration of the original daily-news and long-form workflows are
separate Phase 2 acceptance tasks. Only English and Hindi are exposed
through this reviewed Shorts entry point; Hinglish requires separate
real-voice acceptance.
