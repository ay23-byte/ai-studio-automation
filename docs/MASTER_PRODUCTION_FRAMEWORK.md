# Master production framework

The repository's Shorts and documentary generators now implement the master
video-production framework end to end: one timing model drives the written
script package, the renderer's cuts and the retention audit, so a script
cannot promise a rhythm the finished film does not have.

## Commands

```bash
python run.py shorts "Your topic" --category history --seconds 60   # 15-90 s, 9:16
python run.py long   "Your topic" --category auto --minutes 12      # documentary, 16:9
python run.py both   "Your topic" --category auto --minutes 12 --shorts 3
```

Every creator mode also accepts the master prompt's project-details fields as
flags — `--platform`, `--tone`, `--editing-software`, `--audience`,
`--key-facts`, `--assets`, `--narrator-style`, `--brand-colors`, `--brand-fonts`,
`--cta` and `--references`. They are appended to the generation prompt as
creator-supplied grounding (key facts are verified like any other claim;
references are style-only) and stamped on the script as `project_details`, so
the written package can show exactly what was assumed where a field was left
out.

`both` writes the full documentary first, extracts 3-5 standalone Shorts from
its strongest moments (each carrying the exact source sentence it came from,
with its estimated source timecode, and a closing line that points to the film
without sounding like an advertisement), prints the posting order, and only
then builds. Publishing is unchanged: everything still passes the review
package and the authorized/private release gate.

## One timing model (`core/edit_rhythm.py`)

| Rule | Shorts | Documentary |
| --- | --- | --- |
| Hook lands within | 3 s | 15 s |
| Re-hook every | 8-12 s | 60-90 s |
| Visual change every | 1-2 s | 3-5 s |
| Authored pause | 0.5-1 s beat at the reveal (max 2) | 2-3 s breath after a reveal (max 12) |
| Speaking rate | 2.5-3 words/s | about 150 words/min |

The longest hold is configurable: `SHORTS_MAX_VISUAL_HOLD_SECONDS` (2) and
`LONGFORM_MAX_VISUAL_HOLD_SECONDS` (5); `0` turns reframing cuts off. Close
framings (`punch_in`, `tight`) crop at most about 3% from the top of the frame,
so a head near the top of a still keeps its headroom and cap. The same 15-90 s
Shorts range applies everywhere: the CLI (`--seconds`), the generators, the
content-QA limits and every studio Short mode, whose media gate accepts
portrait renders up to 90 seconds. Cuts are
planned on word boundaries from the **measured** narration timings, preferring
clause boundaries, and never through a silence. Extra cuts are reframes inside
the one recorded file of a scene/shot — the asset manifest, licence register
and visual dossier therefore stay valid unchanged. Text-bearing pictures
(cards, charts, slates, timelines, maps, animations) are never cropped; source
pages use a page/push-to-passage pattern; presenter shots only widen and punch
in. A rights-repair card substitution drops that shot's edit list.

### Script fields the model writes (spoken text is never edited)

Shorts scenes: `accent` (the caption word(s) coloured), `sfx` (one named
sound), `beat_after` (the reveal beat), plus top-level `hooks_options`
(spoken line / on-screen text / first frame per option), `brief`
(logline, emotional payoff, curiosity gap), `ending` (`loop` suppresses the
closing call-to-action card so the last line can run into the first), and the
social post copy — `cover` (concept, 2–4 words, colours), `caption`, exactly
five `hashtags` and a `pinned_comment` question. Hero-still image prompts name
their foreground/midground/background layers for the parallax move.

Documentary sections: `direction` (`purpose`, `temperature`, `reveals` —
exact sentences after which the film breathes, `rehook` — the exact re-hook
sentence), `music_cue` (the music mood per section and how it shifts),
top-level `brief` (logline, emotional promise, the single curiosity gap, and
why this angle beats the obvious one), `open_loops` (question / opens in /
pays off in), `pinned_comment` and `end_screen_teaser`, and `packaging`
(3 titles under 60 chars labelled with contrast/mystery/stakes/taboo-style
triggers, 3 thumbnail concepts with subject, expression, framing, background,
2-4 bold words, text colour and a one-glance story, a recommended pairing and
one A/B test). Every chapter is asked for a map beat, a document callout beat
and (at render) a parallax still — never invented to fill the quota; the
package audit flags chapters that miss one. Bracketed delivery cues are never
written inside narration — the voice speaks narration exactly as written;
cues live in these side fields and are printed in the script table
(`[energetic pace]`, `[lower voice]`, `[BREATHE]` rows and MUSIC labels).

## Renderer pieces

- **Parallax (`core/parallax.py`)** — a 2.5D depth move over a still, marked
  for at most one still per Short and one per documentary chapter. It is the
  most expensive framing to render, so it stays a chosen moment. Depth is
  estimated from the frame layout (ground/centre near, edges far); it is not a
  subject cutout, and no depth or segmentation model is downloaded.
- **Maps (`core/map_scene.py`)** — animated location maps drawn from the
  bundled Natural Earth coastline plus gazetteers (`assets/maps/`). Pins use
  bundled coordinates only; script-supplied coordinates are ignored. Places
  missing from the 1:50m list are covered by the 1:10m supplement (Chernobyl
  among them); a place in neither list is named on the map as not plotted.
  There are no political borders. Pins drop in order, then an explicitly
  requested route is drawn.
- **Sound effects (`core/sound_effects.py`)** — whoosh, riser, impact, tick,
  shutter and paper, synthesised in code (no recordings to license), placed
  sparsely by the edit plan: chapter impacts, map ticks, paper on documents,
  a riser into each breathing moment. The placed cues are recorded on each
  shot, in the documentary EDL rows and in the visual review (which also
  records each shot's `map_spec`), so the paperwork matches the mix.

Shorts captions are white with one accent word in the design colour, kept
clear of the right-edge buttons and the bottom fifth of the frame, and timed
to the measured words of the spoken line.

## The written package (`core/production_package.py`)

Every build writes `production_package.json` and `.md` into the job folder
(and into both review packages as evidence). In order: the assumptions made
for every project-detail field that was not supplied; the design system
(colours, headline/body fonts, motion style, visual fallbacks); the brief;
hooks; the chapter plan with timestamps, re-hook wording and times; the
open-loop tracker table; the exact two-column script table (timecode +
voiceover/audio cues incl. delivery, MUSIC and SFX | shot + visuals, with
`[BREATHE]` as its own music-only row); for Shorts the social post (caption,
five hashtags, pinned comment, cover frame) and for documentaries the bonus
post copy (two-line description, keywords, pinned comment, end-screen
teaser); packaging checks; software notes for the named editing software plus
the export settings actually used; and the retention audit/checklist.
`[VERIFY]`, `[LICENSE CHECK]`, `[SOURCE: ...]` and `[RECREATION]` markers
anywhere in a script surface as open flags — nothing is silently cleared.

Thumbnails now carry 2-4 bold words (the packaging concept text when the
script supplies it, otherwise hook words the title does not already use)
instead of the full title.

## Master prompt coverage

| Master prompt section | Where it lives in this repo |
| --- | --- |
| Project details (mode, topic, platform, runtime, software, tone, audience, facts, assets, narrator, brand, CTA, references) | `run.py` flags on `shorts`/`long`/`both` → generator prompt block (`core/script_engine.py`) → stamped `project_details` → package Assumptions/Design sections |
| Ask-or-assume before writing | Non-interactive builds list every assumption in the package (runtime/platform/voice/tone/assets/facts); the topic itself stays a required CLI argument |
| Accuracy tags `[VERIFY]` `[LICENSE CHECK]` `[SOURCE:]` `[RECREATION]` | Collected from the whole script into the package's open-flags list and audit |
| Voiceover style + delivery cues | Prompts (short concrete sentences, fragments, defined terms); cues as side fields rendered in the table, never spoken |
| Audio layers VO / MUSIC / SFX | Table rows label all three where they change (`music_cue`, `sound_design`, `sfx`); SFX synthesised by `core/sound_effects.py`, music beds by the documentary audio engine |
| Visuals: numbered shots, parallax layers, maps/timelines, callouts, fallbacks | Two-column table; `core/parallax.py`, `core/map_scene.py`, sourced document screenshots; fallback ladder in the design system |
| Packaging rules | Prompt packaging objects + package checks (≤60 chars, triggers, 2–4 words, no title repeat, named colours) |
| Shorts deliverables (brief, 3 hooks, table, caption+5 hashtags+pinned, cover, retention) | `SHORTS_PROMPT` fields + package Social section + audit incl. sound-off hook row |
| Documentary deliverables (brief, packaging, retention map, script table, software notes, audit, bonus) | `LONGFORM_PROMPT` fields + package chapters/tracker/table/software/bonus sections |
| BOTH (documentary first, 3–5 standalone Shorts, source moment, closing line, posting order) | `run.py both` + `core/content_lab.py` extraction + `both_plan` (source timecode, standalone hook, reason per Short) |
| Architecture 01–10 (topic → research → creative direction → script/storyboard → narration/music/SFX → animation → edit → packaging → QC → authorised publishing) | Existing pipeline stages, with this framework's timing model feeding the script, the edit and the audit; publishing stays behind the review/release gate |

## Relation to PR #550

PR #550 ("Integrate master creative director rules into script generation")
adds prompt-only direction lines in the two generator functions. This branch
implements the same rules inside the prompt constants and, crucially, in the
renderer, the timing model and the package — the follow-up work PR #550 lists
as remaining. PR #550 merged into `main` first (it changed only the two generator prompts
and the manifest hash). The merge of `main` into this branch therefore drops
PR #550's duplicate prompt appends — every rule it states already lives in
`SHORTS_PROMPT`/`LONGFORM_PROMPT`, the appended runtime instruction and the
renderer — and absorbs its two unique safeguards into those prompt constants
(distinct sub-areas named in a Short's image direction; planned assets are
never implied to be licensed or verified). The manifest was regenerated after
the resolution, so its hashes describe this branch's files exactly.

## Deliberate limits (by design, not unfinished work)

- Map geography is present-day coastline; a historical period is labelled on
  the map, and historical borders are never invented or drawn.
- The retention audit reports; it does not rewrite narration, because spoken
  text is locked to its source evidence and voice recording. A `FIX` row is
  the package telling the writer what to change before rendering.
- Parallax depth is estimated from the frame layout, not a true subject
  cutout; no depth model is downloaded at render time.
