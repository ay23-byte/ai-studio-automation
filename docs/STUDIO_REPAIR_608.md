# Studio reliability trial — 29 December 2026

Base revision `8da87c30`. Changes and CI are tracked in [PR 608](https://github.com/ay23-byte/ai-studio-automation/pull/608). All local runs omitted upload. The scheduled release workflows were left untouched.

## Failure evidence

| Path | Observation | Change and remaining check |
|---|---|---|
| General Shorts | [Run 52350392506](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52350392506) rejected monolingual text on a Hinglish request before a job existed. Main already had targeted language repair. The fallback loop ignored model_offset when Gemini was unavailable. | Rotate the configured fallback order on repair while retaining every provider. Check the same gate against real multilingual model output. |
| News | Local collection produced 405 candidates and four qualifying clusters. The model-free text cut the first two sentences mid-thought. Chatterbox then failed to import torchaudio. | Fetch four feeds concurrently in stable order. Split actual whitespace, keep complete excerpts and reject overlong headline fragments. Doctor warns when the default required engine is missing. |
| Documentary | [Run 52224783794](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52224783794) had five complete records, four domains and five claims against minimums of eight, five and fifteen. Discovery reported zero leads. The previous code never read the passage cache in that case. | Use fresh topic-matching cached passages even with zero leads, rotate replacement discovery, reject invalid cache dates, retain claim and passage validation. An empty cache cannot supply the missing evidence. |
| Shorts editor | A first general build rejected a timeline as entirely black. A first news build had 8.6% detected black frames. Source clips had usable content before the stock grade. | Preserve native graphic framing and colors. Scan the ungraded source and inspect the finished encode. Keep stock treatment unchanged. |
| Timing | Encoding at 24 fps with at most 240 frames truncated a graphic beyond ten seconds. | Spread the samples over the measured slot and quantize to the nearest 30 fps frame. The 12.5 s regression encodes and counts 375 frames. Very long clips have lower motion sampling density. |

## Production architecture

CLI generation checks configured text providers before paying the research latency. The default model chain and local OpenAI-compatible endpoint share the same content validation. Daily news separately selects corroborated sources and checks attribution and quantities. A saved job owns its script, voice report, measured timings and per-scene checkpoints. The existing planner routes explicit concept animations, structured editorial graphics and sourced footage. The editor consumes scene durations derived from narration and retains provenance sidecars. Final technical inspection and release certification are separate decisions.

Use `python run.py doctor` and `python scripts/production_acceptance.py preflight` before a trial. Configure an existing local endpoint with `OLLAMA_BASE_URL` including the compatible API prefix and `OLLAMA_MODEL`, or use a provisioned provider. A configured endpoint still needs a working model. Never put credentials in version control. Use `python run.py resume --id JOB` only if the recovery guard allows it. Preserve an existing failed MP4 and create a new job for a corrected cut.

## Tool evaluation

This is a source and execution audit of the affected paths. Package mentions do not establish runtime availability. No new production dependency was added.

| Area | Used or retained | Decision on alternatives |
|---|---|---|
| Reliability | Pytest, unittest, existing recovery, validation and logging | act and actionlint could supplement Actions. Ruff and uv are developer tools. Defer Tenacity, Pydantic, Loguru and Prefect until a failure requires replacing an existing function. |
| Research | Gemini, Ollama-compatible routing, GDELT, native RSS/Atom and existing passage extraction | Qwen and Gemma require a locally served model. No local weights tested. Defer LiteLLM, SearXNG, Feedparser, Trafilatura and Sentence Transformers. |
| Narration | Production profile selects Chatterbox for English and Edge for Hindi/Hinglish. Faster Whisper and SpeechBrain are referenced by the verification stack. Offline eSpeak NG was used only for diagnostic renders. | Kokoro, Kokoro-FastAPI, WhisperX, Silero VAD, pyloudnorm and DeepFilterNet need separate voice, timing and licensing tests. |
| Motion | Native Pillow graphics, existing Remotion, Manim and Blender paths | HyperFrames benchmark deferred until all three production builds pass. Compare identical scenes on wall time, RSS, frame count and visual relevance. Motion Canvas, GSAP, Three.js, MapLibre, D3.js, ECharts and Lottie were not adopted. |
| Assets | Local programmatic graphics. Existing Vecteezy import, Wikimedia and stock adapters retained. | NASA, Poly Haven, Natural Earth, Pexels and Pixabay require per-item provenance and access checks. No external stock media was used in the two review cuts. |
| Edit and QA | FFmpeg, FFprobe, libass, existing timing, audio and picture inspection | No second timeline via OpenTimelineIO. No new PyAV, PySceneDetect, OpenCV, OpenCLIP, JiWER, PaddleOCR, ImageHash or VMAF requirement. Reference-based quality measures need an actual reference. |

The generated graphic sidecars record project authorship and Noto font terms. Reviewers should check licenses.csv and credits.txt for each output. Model weights, voice permissions, redistribution and commercial rights for untested providers are unverified. The diagnostic voice does not qualify for release.

## Acceptance limits

GDELT returned HTTP 503 locally. The local environment lacked a configured script service. All 15 CLI requests covering English, Hindi and Hinglish for 30-second Shorts and 5, 10, 15 and 30-minute documentaries stopped at preflight in 0.24–0.46 s. Hindi and Hinglish news script generation without an English fallback also stopped. Edge synthesis encountered TLS errors and timeouts. No multilingual or documentary acceptance pass is claimed. No renderer benchmark, external license clearance or publishing test is implied.

## English MP4 review results

The two original English scripts were prepared manually for the production Shorts renderer. News used the live selection from The Hindu and Business Standard about November industrial production and passed the existing script checker. Editorial text was supplied for this experiment. No end-to-end model authorship or fact certification is claimed. The offline diagnostic voice was eSpeak NG after Edge failed. The documentary's block on robotic speech remains in force.

The first correction removed black frames. The editing gate then found long holds after graphic reveals. The final recut added a gentle camera track within the graphic margins and reused the exact voice and all 11 visual checkpoints. Each candidate was written to a separate output location. FFprobe, full FFmpeg decode, black, freeze, silence, loudness and peak scans were run on the resulting files. Sampled frames show repetitive editorial layouts and captions over the final chart. Motion and audio stream length checks cannot establish word accuracy.

| Check | Echo-Short-Review.mp4 | News-Short-Review.mp4 |
|---|---|---|
| Video | 1080×1920 H.264 30 fps, 35.20 s | 1080×1920 H.264 30 fps, 30.60 s |
| Audio | AAC, 28 ms stream duration difference | AAC, 32 ms stream duration difference |
| Video inspection | PASS 100 | REVIEW 92, similar frames |
| Editing defects | PASS, no frozen segments or flash events | PASS, no frozen segments or flash events |
| Measured black intervals | None | None |
| Audio | REVIEW, −14.14 LUFS, −1.40 dBTP, 1.2 LU range | REVIEW, −14.05 LUFS, −1.44 dBTP, 1.5 LU range |
| Clipped samples and long silence | None | None |
| Metadata overlap | 3 of 6 scenes | 4 of 5 scenes |
| SHA-256 | 60fa5f776052507a245ad3749c08a3520a5e408cf676aec60f9b02e3eea8f226 | 921feca734c354f834333a7f8507c5a870bdff65859d0c4efdb563e5486c3f77 |

CPU-only Linux host, nine logical CPUs reported, software x264. The echo recut including packaging took 134.16 seconds wall time, 0.89 CPU seconds for Python and 208.01 CPU seconds for its children. Python peak RSS was 77 MiB and the largest child reached 1,927 MiB. These are separate peaks, not total concurrent memory. The two renders ran concurrently. This is not an Iris Xe hardware benchmark.

Thumbnail discovery returned repeated HTTP 429 responses from the same host. The patch skips further URLs on that host for the current search. Set STUDIO_LOCAL_THUMBNAILS=1 to compose the three existing local designs without waiting on a network image. External thumbnails are outside the delivered videos and have not been cleared for publication.
