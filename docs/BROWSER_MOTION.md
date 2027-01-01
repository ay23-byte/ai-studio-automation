# Local browser motion

The shared graphic renderer now has two opt-in engines. General Shorts and Daily News call it for vertical graphics. Documentary shots call it after their existing research and evidence checks. The native renderer remains the default. No cloud account, publishing credential or GPU is needed.

## Setup

Use the repository Python environment, FFmpeg, FFprobe, Node 24 and a locally provisioned Chrome headless shell. The lock file pins the optional browser packages separately from the Remotion application.

```sh
npm ci --prefix browser_motion --ignore-scripts --no-audit --no-fund
export HYPERFRAMES_BROWSER_PATH=/absolute/path/to/chrome-headless-shell
export STUDIO_MOTION_ENGINE=auto
python scripts/benchmark_browser_motion.py build/browser-benchmark
```

Set the environment before starting a build. In PowerShell use `$env:STUDIO_MOTION_ENGINE = "auto"` and set the browser path the same way. The benchmark uses Linux wait4 to measure child resource use. The render path itself has only been exercised on Linux.

## Routing and timing

| Input | Auto engine | Required fields |
| --- | --- | --- |
| comparison | Motion Canvas Core | comparison_spec with title and two nonnegative numeric items named left and right, each with label and value |
| timeline | HyperFrames | title and two or three timeline_events with date and label or event |
| diagram | Motion Canvas Core | title and diagram_type set to acoustic_echo. Include on_screen_text for native fallback. |

Use `motion-canvas` or `hyperframes` to request one engine across supported templates. Motion Canvas Core drives tween and thread timing through Puppeteer and FFmpeg. HyperFrames drives a local GSAP timeline. Both use a fixed HTML layout. User strings are passed as data and assigned through textContent. The template accepts no model-generated JavaScript or asset URLs. The comparison shows supplied values unchanged as the bars animate. The acoustic diagram is schematic.

The caller supplies the measured duration with any transition handles. Each renderer receives the same rounded 30 fps frame budget. FFprobe checks the generated H.264 stream, dimensions, rate and frame count before use. Unsupported specs, long shots and failed renders retain the native path. A fallback is never counted as a successful benchmark. Inspect the MP4 source sidecar for motion_engine. Short checkpoints include the engine selection and template digest.

## Trial

Single three-second, 1080×1920, 90-frame comparison on a shared Linux CPU host with a browser already installed. Includes the Python process, encoding, probing and decoded frame hashing. One run per engine, with concurrent host load. Layouts differ. These numbers are illustrative. RSS is the largest process measurement, not the sum of simultaneous processes.

| Engine | Wall seconds | CPU seconds | Peak process MiB |
| --- | ---: | ---: | ---: |
| Native | 14.30 | 22.77 | 626.7 |
| Motion Canvas Core | 8.57 | 6.23 | 298.3 |
| HyperFrames | 15.25 | 15.06 | 424.4 |

The trial preceded the final vertical safe-area adjustment. Motion Canvas Core used the least CPU. HyperFrames used less CPU and peak process memory than native but took longer on the wall clock. The timeline choice exercises its browser timeline integration. This comparison does not establish a speed advantage for all scene types or a benchmark on Intel Iris Xe. Both engines also encoded separate 1920×1080 clips.

## Licensing and scope

Installed package metadata identifies HyperFrames 0.10.81 as Apache-2.0 and Motion Canvas Core 3.17.2 as MIT. GSAP 3.15.1 declares its own standard no-charge license. Its deployment and redistribution terms require separate review. The lock file does not grant asset, browser, voice, model or publication rights. These renderers have no publishing capability and never alter final QA decisions.
