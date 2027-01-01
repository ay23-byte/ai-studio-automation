# Shot direction

Add these optional fields to a Short scene or a documentary visual beat. Daily News uses the Shorts editor.

```json
{
  "role": "B-roll",
  "transition": "whip_pan",
  "tracking": {"box": [0.128, 0.456, 0.098, 0.055], "label": "SOUND PULSE"},
  "sfx": [{"sound": "deep hush", "offset": 1}, {"sound": "fast tracker", "offset": 2.7}]
}
```

Role describes the selected asset. Existing asset selection and rights checks still apply. Incoming transitions include whip_pan, push_in, lens_blur, iris, swipe, wipe, dissolve, fade and dip_black. Unknown names keep the editor default. FFmpeg builds without xfade fall back to cuts.

Use seconds from the start of the scene or original beat for offsets. A bare name still works. A riser ends on its cue and can share it with a hit. The existing spacing limits apply. Other available sounds include whoosh, tick, paper, shutter and hush.

For tracking only, install opencv-python-headless (tested with 4.11.0.86). Select a distinct textured target on the first normalized frame after cropping. Supply left, top, width and height as fractions. The CPU tracker estimates translation at fixed scale for one shot. It stops on low confidence. Repeated patterns, occlusion, scale changes or rotation need manual review. A new B-roll source needs its own target.

Inspect render_work/edit_storyboard.json for cut times, source names, planned transitions, absolute cue times and tracking samples [seconds from cut, normalized center x, normalized center y, match score]. The track.ass overlay is composited before captions. Pass work_dir to retain these files in standalone editor calls.

## Rotation, zoom and manual animation

The default template tracker remains available. For a detailed target undergoing rotation and zoom, set `tracking.mode` to `similarity`. The optical flow tracker compares forward and backward matches, rejects outliers, and fits translation, rotation and uniform scale from the first frame. Select a high-contrast object with at least eight corners. Samples contain elapsed seconds, normalized center x and y, retained feature fraction, scale and rotation in degrees. Stop and inspect lost targets. The tracker cannot reliably follow an occluded or deforming object.

To animate a title independently of image features, use the following scene field. Each key gives local seconds and normalized x and y. Positions ease between keys and hold outside the key interval. The exported match score is null for authored movement.

```json
{"tracking":{"mode":"keyframes","label":"ORBIT","keys":[[0,0.3,0.25],[1.2,0.7,0.35],[3,0.5,0.4]]}}
```

## Scientific graphics

A diagram beat with `diagram_type` set to `lunar_phase`, an `on_screen_text` title and a `phase_range` such as [0.25, 0.5] animates an orbit and a shaded sphere. The ends must increase from zero to one within one lunar cycle. Zero is new moon and one half is full moon. The schematic uses a circular orbit and fixed orientation. It is not an ephemeris.

## Private speech review

Kokoro private documentary review checks the local 0.7.0 runtime, model and voice bank digests, selected voice, speech screen and blocking publication status. See core/kokoro_local.py for the pinned inputs. The speaker is still unauthorized for publication. The production profile and release checks remain mandatory.

For independent recognition, install faster-whisper 1.2.1 and JiWER in a separate CPU environment. Set STUDIO_ASR_MODEL to an installed multilingual CTranslate2 model directory. Run `python scripts/review_local_models.py VIDEO.mp4 BUILD_DIR --model asr`. It decodes the final mix via FFmpeg. The build folder must hold voice_timings.json and narration_synthesis_report.json from that export. Results include the model and media digests, raw recognition with word times and error rates. The Hinglish diagnostic also decodes timed phrases with language hints derived from their writing systems. It retains the full unprompted result. Numerals, transliteration and recognition mistakes can all affect scores. These results cannot certify pronunciation or release.

## Bulletin and documentary recovery

When the news template has an attributed detail and a distinct second report, it assigns portrait layouts for the lead, supporting detail, corroboration and publisher credits. Chronology still depends on dated reports. Text that cannot fit uses the existing evidence renderer. Scene metadata records drawn copy for the relevance audit.

Documentary native graphics now use per-scene checkpoint records. A hit requires matching scene inputs, duration, style, renderer code, media digest and source record digest. Map and browser graphics retain their existing render paths. An invalid or missing asset is regenerated in a fresh attempt folder. A successful retry archives the previous failure record in previous_failures.
