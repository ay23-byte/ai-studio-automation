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
