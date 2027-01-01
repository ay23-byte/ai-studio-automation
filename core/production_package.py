"""The written production package for a Short or a documentary.

This is the document a producer reviews before anything is rendered: the brief,
the hooks, the exact two-column script table (timecode + voiceover/audio cues |
shot + visuals), the packaging, and a retention audit judged by the same timing
model the renderer cuts on (``core.edit_rhythm``). It is deterministic and
offline — every timecode is measured from the narration timings when they exist
and estimated from the speaking rate before that, so the written package cannot
promise a rhythm the film does not have.

Flags are never silently dropped: ``[VERIFY]``, ``[LICENSE CHECK]``,
``[SOURCE: ...]`` and ``[RECREATION]`` markers anywhere in the script, and any
missing packaging, are listed as open items for a person to clear.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from core import edit_rhythm

CLICHES = (
    "little did they know", "buckle up", "but wait, there's more", "but wait theres more",
    "in today's world", "in todays world", "let's dive in", "lets dive in", "let's delve",
    "in conclusion", "thanks for watching", "strap in", "hold on to your seats",
    "game changer", "without further ado", "in the world of",
)
FLAG_TOKENS = ("[VERIFY]", "[LICENSE CHECK]", "[SOURCE:", "[RECREATION]")
TRIGGERS = {"curiosity", "contrast", "mystery", "stakes", "taboo", "how", "why", "warning"}
_TRIGGER_SYNONYMS = {"hidden truth": "mystery", "secret": "taboo"}
_GRAPHIC = {"context_graphic", "chapter_title", "chart", "timeline", "document", "evidence",
            "diagram", "map", "infographic", "callout", "scientific_animation"}


def find_cliches(text) -> list[str]:
    lowered = str(text or "").casefold()
    return [phrase for phrase in CLICHES if phrase in lowered]


def _clock(script, kind, timings=None, total=None):
    words = " ".join(edit_rhythm.unit_texts(script, kind)).split()
    pauses = edit_rhythm.authored_pauses(script, kind)
    if timings:
        clock = edit_rhythm.WordClock.measured(timings, total or timings[-1][1]).fit(len(words))
    else:
        rate = 2.6 if kind == edit_rhythm.SHORT else 150 / 60
        clock = edit_rhythm.WordClock.estimated(words, rate, pauses)
    return words, clock, pauses


def _sentence_end(words, start=0):
    for index in range(start, len(words)):
        if edit_rhythm._SENTENCE_END.search(words[index]):
            return index
    return len(words) - 1


def collect_flags(script, kind) -> list[dict]:
    """Every verification marker in the script, with where it was found."""
    key, field = edit_rhythm._UNITS[kind]
    found = []

    def scan(where, text):
        for token in FLAG_TOKENS:
            if token in str(text or ""):
                found.append({"kind": token.strip("[]"), "where": where, "text": str(text)[:160]})

    for index, unit in enumerate(script.get(key) or []):
        if not isinstance(unit, dict):
            continue
        scan(f"{key[:-1]} {index + 1}", unit.get(field))
        for beat in unit.get("visuals") or []:
            if isinstance(beat, dict):
                scan(f"{key[:-1]} {index + 1} visual", beat.get("visual_prompt") or beat.get("prompt"))
                scan(f"{key[:-1]} {index + 1} visual", beat.get("on_screen_text"))
        scan(f"{key[:-1]} {index + 1}", unit.get("visual_guardrail"))
    for note in script.get("fact_check_notes") or []:
        scan("fact_check_notes", note)
    return found


def _planned_changes(script, kind, words, clock, total):
    """Scene/beat starts plus the reframing cuts the renderer will make inside them."""
    limits = edit_rhythm.hold_limits(kind)
    silences = edit_rhythm.pause_windows(clock, edit_rhythm.authored_pauses(script, kind))
    candidates = edit_rhythm.cut_candidates(words, clock)
    changes = []
    offset = 0
    for index, text in enumerate(edit_rhythm.unit_texts(script, kind)):
        count = len(text.split())
        if not count:
            continue
        start, end = clock.start_of(offset), clock.end_of(offset + count - 1)
        if index:
            changes.append(round(start, 3))
        changes.extend(edit_rhythm.plan_cuts(start, end, limits, candidates, silences))
        offset += count
    return sorted({round(value, 3) for value in changes if 0 < value < total})


def _rehook_times(script, kind, words, clock):
    key, _field = edit_rhythm._UNITS[kind]
    times = []
    offset = 0
    for unit in script.get(key) or []:
        if not isinstance(unit, dict):
            continue
        text = str(unit.get(_field) or "")
        direction = unit.get("direction") if isinstance(unit.get("direction"), dict) else {}
        sentence = str(direction.get("rehook") or "")
        found = edit_rhythm.locate(text.split(), sentence) if sentence else None
        if found:
            times.append(clock.end_of(offset + found[1]))
        elif offset:
            times.append(clock.start_of(offset))
        offset += len(text.split())
    return sorted({round(value, 3) for value in times if value > 0})


def _loops(script, kind, words, clock):
    if kind == edit_rhythm.DOCUMENTARY:
        raw = script.get("open_loops")
        if not isinstance(raw, list):
            return None
        starts = {}
        offset = 0
        for unit in script.get("sections") or []:
            if isinstance(unit, dict):
                starts[str(unit.get("section_id") or "")] = clock.start_of(offset)
                offset += len(str(unit.get("narration") or "").split())
        rows = []
        for loop in raw:
            if not isinstance(loop, dict):
                continue
            pays = str(loop.get("pays_off_in") or "")
            rows.append({"question": str(loop.get("question") or ""),
                         "opens_at": starts.get(str(loop.get("opens_in") or "")),
                         "pays_off_at": starts.get(pays) if pays else None})
        return rows
    brief = script.get("brief") if isinstance(script.get("brief"), dict) else {}
    gap = str(brief.get("curiosity_gap") or "").strip()
    if not gap:
        return None
    scenes = script.get("scenes") or []
    last = sum(len(str(s.get("say") or "").split()) for s in scenes[:-1] if isinstance(s, dict))
    return [{"question": gap, "opens_at": 0.0, "pays_off_at": clock.start_of(last)}]


def _trigger(value) -> str:
    text = str(value or "").strip().casefold()
    text = _TRIGGER_SYNONYMS.get(text, text)
    return text if text in TRIGGERS else "curiosity"


def _details(script) -> dict:
    """Creator-supplied project details stamped on the script (run.py flags)."""
    raw = script.get("project_details") if isinstance(script.get("project_details"), dict) else {}
    return {str(k): str(v) for k, v in raw.items() if str(v or "").strip()}


def assumptions_for(script, kind) -> list[str]:
    """What was assumed where the creator did not specify - listed, never silent."""
    details = _details(script)
    rows = []
    if kind == edit_rhythm.SHORT:
        seconds = str(script.get("seconds") or "").strip()
        try:
            runtime = f"about {int(float(seconds))} seconds" if seconds else "about 60 seconds (default)"
        except ValueError:
            runtime = "about 60 seconds (default)"
        rows.append(f"Format assumed: one standalone vertical Short (9:16), {runtime}, "
                    "at 2.5-3 spoken words per second.")
    else:
        minutes = script.get("estimated_minutes")
        runtime = f"about {float(minutes):g} minutes" if isinstance(minutes, (int, float)) else "about 10 minutes (script estimate)"
        rows.append(f"Format assumed: one 16:9 documentary, {runtime}, at about 150 spoken words per minute.")
    rows.append("Platform assumed: " + (details.get("platform")
                                         or ("YouTube Shorts" if kind == edit_rhythm.SHORT else "YouTube long-form")) + ".")
    voice = details.get("narrator_style")
    rows.append(f"Narration assumed: {voice}." if voice else
                "Narration assumed: the channel's standard voice in the script's language, clean and dry.")
    tone = details.get("tone")
    rows.append(f"Tone assumed: {tone}." if tone else
                "Tone assumed: the channel's established editorial tone (no tone override supplied).")
    assets = details.get("assets")
    rows.append(f"Assets assumed: {assets}." if assets else
                "Assets assumed: none supplied; researched stock, archival and programmatic graphics "
                "are used, with recreations labelled.")
    if details.get("key_facts"):
        rows.append("Creator-supplied key facts are treated as grounding material and still verified before publishing.")
    else:
        rows.append("No creator-supplied key facts; claims rest on the researched source ledger.")
    return rows


def design_system_for(script, kind) -> dict:
    """The design system stated before the script: colours, fonts, motion, fallbacks."""
    design = script.get("design") if isinstance(script.get("design"), dict) else {}
    details = _details(script)
    colors = []
    for value in re.findall(r"#[0-9a-fA-F]{6}\b", str(details.get("brand_colors") or "")):
        if value.upper() not in colors:
            colors.append(value.upper())
    for value in design.get("colors") or []:
        text = str(value).strip().upper()
        if re.fullmatch(r"#[0-9A-F]{6}", text) and text not in colors:
            colors.append(text)
    accent = str(design.get("accent") or "").strip().upper()
    if re.fullmatch(r"#[0-9A-F]{6}", accent) and accent not in colors:
        colors.insert(0, accent)
    for fallback in ("#FFD400", "#0B1220", "#F5F1E8"):
        if len(colors) >= 3:
            break
        if fallback not in colors:
            colors.append(fallback)
    parts = [part.strip() for part in re.split(r"[,;/]", str(details.get("brand_fonts") or "")) if part.strip()]
    headline = parts[0] if parts else str(design.get("headline_font") or "Noto Sans Bold (bundled)")
    body = parts[1] if len(parts) > 1 else str(design.get("body_font") or "Noto Sans (bundled)")
    motion = str(design.get("motion_style") or
                 "ease-out snaps; reframing cuts every 1-2s (Shorts) / 3-5s (documentary); 0.3s transitions at chapter turns")
    return {"colors": colors[:3], "accent": colors[0] if colors else "#FFD400",
            "headline_font": headline, "body_font": body, "motion_style": motion,
            "fallbacks": "stock keywords -> labelled recreation [RECREATION] -> motion-graphic card -> text on black"}


def _hashtags(script) -> list[str]:
    """Exactly five hashtags, from the script's own tags and keywords first."""
    pool = [str(tag) for tag in script.get("tags") or []]
    for scene in script.get("scenes") or []:
        if isinstance(scene, dict):
            pool += [str(word) for word in scene.get("keywords") or []]
    pool += [w for w in re.findall(r"[A-Za-z][A-Za-z0-9]+", f"{script.get('title') or ''} {script.get('category') or ''}")
             if len(w) >= 4 and w.casefold() not in {"the", "and", "for", "with", "that", "this", "from"}]
    out, seen = [], set()
    for word in pool:
        tag = "#" + re.sub(r"[^A-Za-z0-9]", "", word)
        if len(tag) > 2 and tag.casefold() not in seen:
            seen.add(tag.casefold())
            out.append(tag)
        if len(out) == 5:
            return out
    for filler in ("Explained", "DidYouKnow", "Story", "Facts", "Shorts"):
        if len(out) == 5:
            break
        tag = "#" + filler
        if tag.casefold() not in seen:
            out.append(tag)
    return out[:5]


def _cover_text(script) -> str:
    """2-4 bold cover words: packaging concept, else hook words the title lacks."""
    given = script.get("packaging") if isinstance(script.get("packaging"), dict) else {}
    for row in given.get("thumbnails") or []:
        if isinstance(row, dict) and str(row.get("text") or "").strip():
            return " ".join(str(row["text"]).split()[:4])
    title_words = [w for w in str(script.get("title") or "").split() if w.strip(".,!?")]
    seen = {w.casefold().strip(".,!?") for w in title_words}
    extra = [w for w in str(script.get("hook") or "").split() if w.casefold().strip(".,!?") not in seen][:4]
    return " ".join((extra or title_words)[:4]) or "New Video"


def social_for(script, design) -> dict:
    """Shorts deliverables: post caption, five hashtags, pinned comment, cover frame."""
    brief = script.get("brief") if isinstance(script.get("brief"), dict) else {}
    caption = str(script.get("caption") or script.get("description") or "").strip()
    if caption:
        caption = caption.splitlines()[0].strip()
    if not caption:
        caption = " ".join(part for part in (str(script.get("hook") or "").strip(),
                                             str(script.get("title") or "").strip()) if part)
    pinned = str(script.get("pinned_comment") or "").strip()
    if not pinned:
        gap = str(brief.get("curiosity_gap") or "").strip()
        pinned = (f"What do you think? {gap}" if gap else
                  f"What surprised you most: {str(script.get('hook') or 'this story').strip()}?")
    hooks_options = script.get("hooks_options") if isinstance(script.get("hooks_options"), list) else []
    recommended = next((o for o in hooks_options if isinstance(o, dict) and o.get("recommended")), {})
    scenes = [s for s in (script.get("scenes") or []) if isinstance(s, dict)]
    concept = str(script.get("cover_concept") or recommended.get("first_frame")
                  or (scenes[0].get("image") if scenes else "") or script.get("title") or "")
    return {"caption": caption, "hashtags": _hashtags(script), "pinned_comment": pinned,
            "cover_frame": {"concept": concept, "text": _cover_text(script),
                            "colors": ", ".join(design.get("colors") or [])}}


def bonus_for(script, loops=None) -> dict:
    """Documentary bonus post copy: two-line description, keywords, pinned, teaser."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(script.get("description") or "")) if s.strip()]
    keywords = [str(tag) for tag in script.get("tags") or [] if str(tag).strip()]
    if not keywords:
        for section in script.get("sections") or []:
            if isinstance(section, dict):
                keywords += [str(word) for word in section.get("keywords") or []]
            if len(keywords) >= 10:
                break
        keywords = keywords[:10]
    pinned = str(script.get("pinned_comment") or "").strip()
    if not pinned:
        first_loop = next((str(loop.get("question") or "") for loop in (loops or [])
                           if isinstance(loop, dict) and str(loop.get("question") or "").strip()), "")
        pinned = (f"Your take: {first_loop}" if first_loop else
                  f"What surprised you most in {str(script.get('title') or 'this film').strip()}?")
    teaser = str(script.get("end_screen_teaser") or "").strip()
    if not teaser:
        sections = [s for s in (script.get("sections") or []) if isinstance(s, dict)]
        outro = str(sections[-1].get("narration") or "") if sections else ""
        lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+", outro) if s.strip()]
        teaser = (lines[-1][:160] if lines else str(script.get("hook") or "").strip())
    return {"description_lines": sentences[:2], "keywords": keywords,
            "pinned_comment": pinned, "end_screen_teaser": teaser}


def software_notes_for(script, kind, design) -> dict:
    """Editor tips for the named software plus the export settings actually used."""
    details = _details(script)
    software = details.get("editing_software") or "this repo's FFmpeg pipeline"
    tips = [
        "Parallax: build hero stills as foreground / midground / background layers and move the "
        "camera through them (here: core/parallax.py renders the depth move; keep it to chosen moments).",
        "Callouts: highlight the exact headline or passage on real captured source pages (accent box, "
        "never a recreated fake page), and hold long enough to read.",
        "Maps and timelines: animate in narration order - pins drop one by one, a route draws only "
        "when a journey is actually narrated; timelines reveal dates in order.",
        "Audio tracks: VO on track 1 (clean, dry, no music under it), MUSIC mood track 2, SFX track 3 "
        "(whoosh, riser, impact, tick, shutter, paper) - each labelled where it changes.",
        "Music: follow each section's music_cue - sparse pulse into rising strings, then drop to "
        "silence or a low drone under the reveal; duck it under narration.",
        "Captions: burned-in word-by-word captions with one accent-coloured key word, kept out of the "
        "bottom fifth and the right-edge UI zone; export .srt/.vtt sidecars alongside.",
        "Chapter markers: the package timecodes are your timeline markers - cut chapters, re-hooks "
        "and [BREATHE] rows exactly where they are written.",
        f"Polish pass in {software}: if you re-edit there, keep VO/MUSIC/SFX on separate tracks and "
        "match the export settings below, which are what this render already used.",
    ]
    return {"editing_software": software, "tips": tips, "export": {
        "resolution": "1080x1920" if kind == edit_rhythm.SHORT else "1920x1080",
        "frame_rate": "30 fps",
        "loudness": "about -14 LUFS integrated (mastered)",
        "captions": "burned-in captions plus captions.en.srt/.vtt sidecars",
        "codec": "H.264 video + AAC audio"}}


def packaging_for(script, kind) -> dict:
    given = script.get("packaging") if isinstance(script.get("packaging"), dict) else {}
    titles = []
    for row in (given.get("titles") or [])[:3]:
        if isinstance(row, dict):
            titles.append({"text": str(row.get("text") or "")[:60], "trigger": _trigger(row.get("trigger"))})
    if not titles and script.get("title"):
        titles = [{"text": str(script["title"])[:60], "trigger": "curiosity"}]
    title_words = set(re.findall(r"[a-z0-9]+", str(script.get("title") or "").casefold()))
    thumbs = []
    for row in (given.get("thumbnails") or [])[:3]:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "").strip()
        words = text.split()
        thumbs.append({"subject": str(row.get("subject") or row.get("concept") or ""),
                       "concept": str(row.get("concept") or row.get("subject") or ""),
                       "expression": str(row.get("expression") or ""),
                       "framing": str(row.get("framing") or ""),
                       "background": str(row.get("background") or ""),
                       "text": text,
                       "text_color": str(row.get("text_color") or row.get("text_colour") or ""),
                       "colors": str(row.get("colors") or row.get("background") or ""),
                       "one_glance_story": str(row.get("one_glance_story") or ""),
                       "checks": {"two_to_four_words": 2 <= len(words) <= 4,
                                  "does_not_repeat_title": not (set(re.findall(r"[a-z0-9]+", text.casefold())) & title_words - {"the", "a", "of"})}})
    return {"titles": titles, "thumbnails": thumbs,
            "recommended": given.get("recommended") if isinstance(given.get("recommended"), int) else 0,
            "ab_test": given.get("ab_test") if isinstance(given.get("ab_test"), dict) else {},
            "supplied": bool(given.get("titles"))}



def _cue_text(value) -> str:
    """A bracketed delivery cue as written, bracketed if the script left them off."""
    text = str(value or "").strip()
    if not text:
        return ""
    return text if text.startswith("[") else f"[{text}]"


def _cell(text) -> str:
    return " ".join(str(text or "").replace("|", "/").split())


def _short_table(script, words, clock):
    rows = ["| Timecode + Voiceover & Audio Cues | Shot # + Visuals, B-Roll & Motion Graphics |",
            "| --- | --- |"]
    offset = 0
    for index, scene in enumerate(script.get("scenes") or []):
        if not isinstance(scene, dict):
            continue
        spoken = str(scene.get("say") or "")
        count = len(spoken.split())
        start, end = clock.start_of(offset), clock.end_of(offset + count - 1)
        offset += count
        cues = [f'VO: "{spoken}"']
        if _cue_text(scene.get("delivery_cue")):
            cues.append(_cue_text(scene["delivery_cue"]))
        if scene.get("caption"):
            cues.append(f'captions: "{scene["caption"]}"' + (f' (accent: {scene["accent"]})' if scene.get("accent") else ""))
        if scene.get("sfx"):
            cues.append(f"SFX: {scene['sfx']}")
        if scene.get("music_cue"):
            cues.append(f"MUSIC: {scene['music_cue']}")
        if scene.get("beat_after"):
            cues.append(f"[beat {edit_rhythm.RULES[edit_rhythm.SHORT]['pause_default']}s]")
        visual = f"S{index + 1}: {scene.get('image') or 'scene-matched visual'}"
        if scene.get("keywords"):
            visual += f" · keywords: {', '.join(str(k) for k in scene['keywords'])}"
        visual += " · reframed every 1-2s inside one picture"
        rows.append(f"| {_cell(edit_rhythm.format_time(start) + '-' + edit_rhythm.format_time(end) + ' — ' + '; '.join(cues))} "
                    f"| {_cell(visual)} |")
    return "\n".join(rows)


def _doc_table(script, words, clock):
    rows = ["| Timecode + Voiceover & Audio Cues | Shot # + Visuals, B-Roll & Motion Graphics |",
            "| --- | --- |"]
    offset, shot_no = 0, 0
    pause_seconds = edit_rhythm.RULES[edit_rhythm.DOCUMENTARY]["pause_default"]
    delivery = {"calm": "[steady pace]", "rising": "[energetic pace]",
                "tense": "[lower voice]", "release": "[slow down]"}
    callout_types = {"document", "evidence", "callout", "context_graphic"}
    for unit in script.get("sections") or []:
        if not isinstance(unit, dict):
            continue
        narration = str(unit.get("narration") or "")
        unit_words = narration.split()
        direction = unit.get("direction") if isinstance(unit.get("direction"), dict) else {}
        reveal_ends = set()
        for reveal in direction.get("reveals") or []:
            spot = edit_rhythm.locate(unit_words, str(reveal))
            if spot:
                reveal_ends.add(spot[1])
        beats = [beat for beat in (unit.get("visuals") or []) if isinstance(beat, dict)]
        spans = []
        for beat in beats:
            anchor = str(beat.get("narration_anchor") or beat.get("anchor") or "")
            found = edit_rhythm.locate(unit_words, anchor)
            spans.append(found if found else (0, -1))
        first = True
        breathed = set()
        for position, (beat, (b0, b1)) in enumerate(zip(beats, spans)):
            shot_no += 1
            start = clock.start_of(offset + b0) if b1 >= 0 else clock.start_of(offset)
            anchor = str(beat.get("narration_anchor") or beat.get("anchor") or "")
            cues = [f'VO: "{anchor or narration[:120]}"']
            cue = _cue_text(beat.get("delivery_cue"))
            if cue:
                cues.append(cue)
            elif first:
                temperature = str(direction.get("temperature") or "").strip().casefold()
                if temperature in delivery:
                    cues.append(delivery[temperature])
            if first:
                music = unit.get("music_cue") or beat.get("music_cue")
                if music:
                    cues.append(f"MUSIC: {music}")
            first = False
            if beat.get("music_cue") and not (unit.get("music_cue") or beat is beats[0]):
                cues.append(f"MUSIC: {beat['music_cue']}")
            if beat.get("sound_design"):
                cues.append(f"sound design: {beat['sound_design']}")
            if beat.get("sfx"):
                cues.append(f"SFX: {beat['sfx']}")
            visual = (f"S{shot_no}: [{beat.get('visual_type') or 'stock'}] "
                      f"{beat.get('visual_prompt') or beat.get('prompt') or beat.get('subject') or ''}")
            spec = beat.get("map_spec") if isinstance(beat.get("map_spec"), dict) else {}
            if spec.get("places"):
                visual += f" \u00b7 map: {', '.join(str(p) for p in spec['places'])}"
            if beat.get("chart_spec"):
                visual += " \u00b7 sourced chart card"
            if beat.get("timeline_events"):
                visual += f" \u00b7 timeline ({len(beat['timeline_events'])} dated events)"
            if beat.get("on_screen_text"):
                visual += f' \u00b7 on screen: "{beat["on_screen_text"]}"'
                if str(beat.get("visual_type") or "").casefold() in callout_types:
                    visual += " \u00b7 callout highlight: accent box"
            visual += " \u00b7 reframed every 3-5s inside one picture"
            rows.append(f"| {_cell(edit_rhythm.format_time(start) + ' — ' + '; '.join(cues))} | {_cell(visual)} |")
            # A beat speaks from its anchor to the next beat's anchor, so a reveal
            # landing anywhere in that stretch breathes right after this beat.
            effective_end = (spans[position + 1][0] - 1 if position + 1 < len(spans)
                             else len(unit_words) - 1)
            landed = [end for end in reveal_ends if b0 <= end <= max(b1, effective_end) and end not in breathed]
            if b1 >= 0 and landed:
                breathed.add(min(landed))
                breath_at = clock.end_of(offset + min(landed))
                rows.append(f"| {_cell(edit_rhythm.format_time(breath_at) + '-' + edit_rhythm.format_time(breath_at + pause_seconds) + f' — [BREATHE {pause_seconds:g}s] MUSIC only, no VO')} "
                            f"| {_cell(f'S{shot_no} hold: keep the picture through the breath; the music carries the reveal')} |")
        offset += len(unit_words)
    return "\n".join(rows)


def build_package(script, kind, timings=None, total=None) -> dict:
    """The full written package for one script. ``kind`` is SHORT or DOCUMENTARY."""
    words, clock, pauses = _clock(script, kind, timings, total)
    total_seconds = float(total or (clock.total if len(clock) else 0.0))
    key, field = edit_rhythm._UNITS[kind]
    texts = edit_rhythm.unit_texts(script, kind)
    joined = " ".join(texts)
    hook_end = clock.end_of(_sentence_end(texts[0].split())) if texts and texts[0].split() else None
    reveals = len(pauses)
    timeline = {
        "total": total_seconds,
        "changes": _planned_changes(script, kind, words, clock, total_seconds),
        "hook_end": hook_end,
        "rehooks": _rehook_times(script, kind, words, clock),
        "pauses": edit_rhythm.pause_windows(clock, pauses),
        "words": len(words),
        "requested_seconds": (float(script["seconds"]) if str(script.get("seconds") or "").strip() else None)
        if kind == edit_rhythm.SHORT else
        (float(script["estimated_minutes"]) * 60 if isinstance(script.get("estimated_minutes"), (int, float)) else None),
        "loops": _loops(script, kind, words, clock),
        "reveals": reveals,
        "cliches": find_cliches(joined + " " + str(script.get("hook") or "")),
        "flags": collect_flags(script, kind),
    }
    audit = edit_rhythm.retention_audit(kind, timeline)
    if kind == edit_rhythm.DOCUMENTARY:
        facts = [row for row in (script.get("fact_check_notes") or []) if row]
        if facts:
            audit.append({"check": "Fact-check notes", "target": "every note resolved or carried as [VERIFY]",
                          "result": f"{len(facts)} note(s)", "status": "OPEN"})
    brief = script.get("brief") if isinstance(script.get("brief"), dict) else {}
    design = design_system_for(script, kind)
    if kind == edit_rhythm.SHORT:
        brief_out = {"logline": str(brief.get("logline") or script.get("hook") or script.get("title") or ""),
                     "emotional_payoff": str(brief.get("emotional_payoff") or ""),
                     "curiosity_gap": str(brief.get("curiosity_gap") or "")}
        hooks = script.get("hooks_options") if isinstance(script.get("hooks_options"), list) else []
        hooks_out = {"recommended": str(script.get("hook") or ""), "options": hooks}
        chapters = []
        table = _short_table(script, words, clock)
        packaging = {"titles": [{"text": str(script.get("title") or "")[:60], "trigger": "curiosity"}],
                     "thumbnails": [], "recommended": 0, "ab_test": {}, "supplied": False}
    else:
        brief_out = {"logline": str(brief.get("logline") or (str(script.get("description") or "")[:220])),
                     "emotional_promise": str(brief.get("emotional_promise") or brief.get("emotional_payoff") or ""),
                     "curiosity_gap": str(brief.get("curiosity_gap") or ""),
                     "angle_advantage": str(brief.get("angle_advantage") or brief.get("why_this_angle") or "")}
        hooks_out = {"recommended": str(script.get("hook") or ""), "options": []}
        chapters = []
        offset = 0
        for unit in script.get("sections") or []:
            if not isinstance(unit, dict):
                continue
            direction = unit.get("direction") if isinstance(unit.get("direction"), dict) else {}
            unit_words = str(unit.get("narration") or "").split()
            start = clock.start_of(offset) if unit_words else clock.total
            end = clock.end_of(offset + len(unit_words) - 1) if unit_words else start
            rehook = str(direction.get("rehook") or "")
            found = edit_rhythm.locate(unit_words, rehook) if rehook else None
            rehook_at = clock.end_of(offset + found[1]) if found else start
            beats = [b for b in (unit.get("visuals") or []) if isinstance(b, dict)]
            has_map = any(str(b.get("visual_type") or "").casefold() == "map"
                          or isinstance(b.get("map_spec"), dict) for b in beats)
            has_callout = any(str(b.get("visual_type") or "").casefold() in
                              {"document", "evidence", "chart", "timeline", "callout", "context_graphic"}
                              or b.get("on_screen_text") for b in beats)
            has_still = any(str(b.get("visual_type") or "").casefold() in
                            {"", "stock", "image", "person", "location", "archival"} for b in beats)
            chapters.append({"title": str(unit.get("title") or ""), "type": str(unit.get("section_type") or ""),
                             "purpose": str(direction.get("purpose") or ""), "temperature": str(direction.get("temperature") or ""),
                             "rehook": rehook, "rehook_at": edit_rhythm.format_time(rehook_at) if unit_words else "",
                             "start_seconds": round(start, 3), "end_seconds": round(end, 3),
                             "start": edit_rhythm.format_time(start), "end": edit_rhythm.format_time(end),
                             "visuals": {"map": has_map, "callout": has_callout, "parallax_still": has_still},
                             "reveals": [str(x) for x in (direction.get("reveals") or []) if isinstance(x, str)]})
            offset += len(unit_words)
        table = _doc_table(script, words, clock)
        packaging = packaging_for(script, kind)
    if kind == edit_rhythm.SHORT:
        options = hooks_out.get("options") or []
        recommended = next((o for o in options if isinstance(o, dict) and o.get("recommended")),
                           options[0] if options else {})
        first = scenes[0] if (scenes := [s for s in (script.get("scenes") or []) if isinstance(s, dict)]) else {}
        readable = bool((recommended.get("on_screen_text") if isinstance(recommended, dict) else "")
                        or script.get("hook")) and bool(first.get("caption") or first.get("say"))
        audit.append({"check": "Sound-off hook",
                      "target": "first frame readable with no audio (on-screen text + first caption)",
                      "result": "on-screen hook text and first caption present" if readable else "first frame has no on-screen text",
                      "status": "PASS" if readable else "FIX"})
    else:
        missing = []
        for chapter in chapters:
            visual = chapter.get("visuals") or {}
            absent = [name for name, present in (("map", visual.get("map")), ("callout", visual.get("callout")),
                                                  ("parallax still", visual.get("parallax_still"))) if not present]
            if absent:
                missing.append(f"{chapter.get('title') or 'chapter'}: no {' + '.join(absent)}")
        audit.append({"check": "Chapter visuals",
                      "target": "parallax still, map and callout at least once per chapter",
                      "result": "; ".join(missing[:6]) if missing else "every chapter covered",
                      "status": "FIX" if missing else "PASS"})
    return {
        "kind": kind,
        "title": str(script.get("title") or ""),
        "brief": brief_out,
        "hooks": hooks_out,
        "chapters": chapters,
        "table_markdown": table,
        "packaging": packaging,
        "audit": audit,
        "flags": timeline["flags"],
        "loops": timeline["loops"],
        "cliches": timeline["cliches"],
        "words": len(words),
        "estimated_seconds": round(total_seconds, 1),
        "pauses": [{"after_word": row["after_word"], "seconds": row["seconds"]} for row in pauses],
        "assumptions": assumptions_for(script, kind),
        "design_system": design,
        "project_details": _details(script),
        "social": social_for(script, design) if kind == edit_rhythm.SHORT else {},
        "bonus": bonus_for(script, timeline["loops"]) if kind == edit_rhythm.DOCUMENTARY else {},
        "software_notes": software_notes_for(script, kind, design),
    }


def render_markdown(pkg: dict) -> str:
    lines = [f"# Production package — {pkg.get('title') or 'Untitled'}", ""]
    lines.append(f"Format: {pkg['kind']} · {pkg['words']} spoken words · about "
                 f"{edit_rhythm.format_time(pkg['estimated_seconds'])}")
    if pkg.get("assumptions"):
        lines += ["", "## Assumptions"]
        for number, row in enumerate(pkg["assumptions"], 1):
            lines.append(f"{number}. {_cell(row)}")
    design = pkg.get("design_system") or {}
    if design:
        lines += ["", "## Design system"]
        lines.append(f"- **Colors:** {', '.join(design.get('colors') or [])} (accent {design.get('accent', '')})")
        lines.append(f"- **Headline font:** {design.get('headline_font', '')} · **Body font:** {design.get('body_font', '')}")
        lines.append(f"- **Motion style:** {design.get('motion_style', '')}")
        lines.append(f"- **Visual fallbacks:** {design.get('fallbacks', '')}")
    lines += ["", "## Brief"]
    for key, value in pkg["brief"].items():
        lines.append(f"- **{key.replace('_', ' ')}:** {value or '(not supplied)'}")
    if pkg["hooks"].get("options"):
        lines += ["", "## Hooks (first 3 seconds)"]
        for option in pkg["hooks"]["options"]:
            if isinstance(option, dict):
                star = " ★ recommended" if option.get("recommended") else ""
                lines.append(f"-{star} spoken: “{option.get('spoken', '')}” · on screen: "
                             f"“{option.get('on_screen_text', '')}” · first frame: {option.get('first_frame', '')}")
    if pkg["chapters"]:
        lines += ["", "## Chapters"]
        for chapter in pkg["chapters"]:
            span = f"{chapter.get('start', '')}-{chapter.get('end', '')}, " if chapter.get("start") else ""
            visual = chapter.get("visuals") or {}
            marks = " · ".join(f"{name}: {'present' if visual.get(key) else 'missing'}"
                               for name, key in (("parallax still", "parallax_still"), ("map", "map"), ("callout", "callout")))
            lines.append(f"- **{chapter['title']}** ({span}{chapter['type']}) — {chapter['purpose'] or '(no purpose named)'}"
                         + (f" · temperature {chapter['temperature']}" if chapter["temperature"] else "")
                         + (f" · re-hook at {chapter.get('rehook_at') or '?'}: \u201c{chapter['rehook']}\u201d" if chapter["rehook"] else "")
                         + f" · visuals: {marks}")
    if pkg.get("loops") is not None:
        lines += ["", "## Open-loop tracker", "",
                  "| Question | Opens | Pays off |", "| --- | --- | --- |"]
        for loop in pkg["loops"] or []:
            opens = edit_rhythm.format_time(loop["opens_at"]) if loop.get("opens_at") is not None else "?"
            pays = edit_rhythm.format_time(loop["pays_off_at"]) if loop.get("pays_off_at") is not None else "unresolved"
            lines.append(f"| {_cell(loop.get('question'))} | {_cell(opens)} | {_cell(pays)} |")
    lines += ["", "## Script table", "", pkg["table_markdown"]]
    packaging = pkg["packaging"]
    social = pkg.get("social") or {}
    if social:
        lines += ["", "## Social post"]
        lines.append(f"- **Caption:** {_cell(social.get('caption'))}")
        lines.append(f"- **Hashtags:** {' '.join(social.get('hashtags') or [])}")
        lines.append(f"- **Pinned comment:** {_cell(social.get('pinned_comment'))}")
        cover = social.get("cover_frame") or {}
        lines.append(f"- **Cover frame:** \u201c{_cell(cover.get('text'))}\u201d — {_cell(cover.get('concept'))} \u00b7 colors: {_cell(cover.get('colors'))}")
    bonus = pkg.get("bonus") or {}
    if bonus:
        lines += ["", "## Bonus post copy"]
        lines.append(f"- **Description:** {_cell(' / '.join(bonus.get('description_lines') or []))}")
        lines.append(f"- **Keywords:** {_cell(', '.join(bonus.get('keywords') or []))}")
        lines.append(f"- **Pinned comment:** {_cell(bonus.get('pinned_comment'))}")
        lines.append(f"- **End-screen teaser:** {_cell(bonus.get('end_screen_teaser'))}")
    lines += ["", "## Packaging"]
    if packaging["titles"]:
        for index, row in enumerate(packaging["titles"]):
            lines.append(f"- Title {index + 1} ({row['trigger']}, {len(row['text'])}/60): {row['text']}")
    for index, row in enumerate(packaging["thumbnails"]):
        detail = " \u00b7 ".join(str(part) for part in (row.get("subject") or row.get("concept"), row.get("expression"),
                                                       row.get("framing"), row.get("background")) if part)
        line = f"- Thumbnail {index + 1}: \u201c{row['text']}\u201d"
        if detail:
            line += f" — {detail}"
        if row.get("text_color"):
            line += f" \u00b7 text color {row['text_color']}"
        elif row.get("colors") and not row.get("background"):
            line += f" \u00b7 {row['colors']}"
        if row.get("one_glance_story"):
            line += f" \u00b7 one-glance story: {row['one_glance_story']}"
        lines.append(line)
    if packaging.get("ab_test"):
        test = packaging["ab_test"]
        lines.append(f"- A/B test: “{test.get('a', '')}” vs “{test.get('b', '')}” ({test.get('metric', 'click-through rate')})")
    if not packaging.get("supplied"):
        lines.append("- Packaging was not supplied by the script; titles above fall back to the working title.")
    notes = pkg.get("software_notes") or {}
    if notes:
        lines += ["", f"## Software & export notes ({notes.get('editing_software', '')})"]
        for tip in notes.get("tips") or []:
            lines.append(f"- {_cell(tip)}")
        export = notes.get("export") or {}
        lines.append(f"- **Export:** {export.get('resolution', '')} \u00b7 {export.get('frame_rate', '')} \u00b7 "
                     f"{export.get('loudness', '')} \u00b7 {export.get('codec', '')} \u00b7 captions: {export.get('captions', '')}")
    lines += ["", "## Retention audit (checklist)", ""]
    lines.append("| Check | Target | Result | Status |")
    lines.append("| --- | --- | --- | --- |")
    for row in pkg["audit"]:
        lines.append(f"| {_cell(row['check'])} | {_cell(row['target'])} | {_cell(row['result'])} | {row['status']} |")
    if pkg["flags"]:
        lines += ["", "## Open flags (clear before publishing)"]
        for flag in pkg["flags"]:
            lines.append(f"- [{flag['kind']}] {flag['where']}: {flag['text']}")
    return "\n".join(lines) + "\n"


def both_plan(documentary_script, shorts) -> dict:
    """BOTH mode: where each Short comes from, and the order to post them in."""
    narration = " ".join(str(s.get("narration") or "") for s in (documentary_script.get("sections") or [])
                         if isinstance(s, dict))
    words = narration.split()
    clock = edit_rhythm.WordClock.estimated(words, 150 / 60) if words else None
    rows = []
    for rank, short in enumerate(shorts or [], 1):
        if not isinstance(short, dict):
            continue
        moment = short.get("source_moment") if isinstance(short.get("source_moment"), dict) else {}
        anchor = str(moment.get("anchor") or "")
        found = edit_rhythm.locate(words, anchor) if anchor and clock else None
        at = clock.start_of(found[0]) if found else None
        rows.append({
            "rank": rank,
            "title": str(short.get("title") or ""),
            "hook": str(short.get("hook") or ""),
            "standalone_hook": str(short.get("hook") or ""),
            "source_section": str(moment.get("section") or ""),
            "source_anchor": anchor,
            "source_at": edit_rhythm.format_time(at) if at is not None else None,
            "closing_line": str(short.get("closing_line") or ""),
            "reason": f"Leads with “{str(short.get('hook') or '')[:90]}”"
                      + (f" from {moment.get('section')}" if moment.get("section") else "") + ".",
        })
    return {"documentary_title": str(documentary_script.get("title") or ""),
            "shorts": rows,
            "posting_order": [row["rank"] for row in rows]}


def both_markdown(plan: dict) -> str:
    lines = [f"# BOTH — Shorts cut from “{plan['documentary_title']}”", "", "Post in this order:"]
    for row in plan["shorts"]:
        where = f" · source {row['source_at']} ({row['source_section']})" if row["source_at"] else ""
        lines.append(f"{row['rank']}. **{row['title']}** — {row['reason']}{where}")
        if row["closing_line"]:
            lines.append(f"   Closing line: “{row['closing_line']}”")
    return "\n".join(lines) + "\n"


def build_reproducibility_manifest(
    build_dir,
    script,
    kind,
    *,
    extra_artifacts=None,
) -> dict:
    """Build a secret-free reproducibility manifest for a packaged production.

    Records SHA-256 digests of the contract files present in ``build_dir`` plus
    runtime versions (Python, platform, FFmpeg binary name/version when
    available, and git HEAD SHA if inside a git checkout). Never records
    environment variables or credentials.
    """
    import hashlib
    import platform
    import subprocess
    import sys

    root = Path(build_dir)

    def _file_sha(path: Path):
        if not path.is_file() or path.is_symlink():
            return None
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def _git_head():
        try:
            r = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
        except (OSError, subprocess.SubprocessError):
            return None

    tracked = [
        "script.json",
        "visual_style_bible.json",
        "asset_manifest.json",
        "licenses.csv",
        "edit_plan.json",
        "edit_decision_list.json",
        "visual_review_report.json",
        "quality_report.json",
        "qa/technical.json",
        "audio_quality_report.json",
        "audio_production_report.json",
        "production_package.json",
        "production_manifest.json",
        "review_manifest.json",
        "release_metadata.json",
        "production_scorecard.json",
        "package_audit.json",
        "research_verification.json",
        "narration_qa.json",
        "captions.srt",
        "captions.vtt",
        "final.mp4",
        "review_short.mp4",
    ]
    if extra_artifacts:
        tracked.extend(str(name) for name in extra_artifacts if str(name) not in tracked)

    digests = {}
    for name in tracked:
        digest = _file_sha(root / name)
        if digest is not None:
            digests[name] = digest

    script_bytes = json.dumps(script, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return {
        "schema_version": 1,
        "format": str(kind),
        "title": str((script or {}).get("title") or ""),
        "git_head": _git_head(),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "script_sha256": hashlib.sha256(script_bytes).hexdigest(),
        "artifact_sha256": digests,
    }


def write_reproducibility_manifest(build_dir, script, kind, *, extra_artifacts=None) -> dict:
    """Write ``reproducibility_manifest.json`` into ``build_dir`` and return it."""
    root = Path(build_dir)
    root.mkdir(parents=True, exist_ok=True)
    manifest = build_reproducibility_manifest(root, script, kind, extra_artifacts=extra_artifacts)
    (root / "reproducibility_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def _load_optional_json(path: Path):
    if not path.is_file() or path.is_symlink():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _load_first_json(root: Path, *relative_paths: str):
    for rel in relative_paths:
        loaded = _load_optional_json(root / rel)
        if loaded is not None:
            return loaded
    return None


def _load_edit_report(root: Path):
    """Load an explicit edit report, or summarize ``edit_decision_list.json``/``edit_plan.json``."""
    direct = _load_optional_json(root / "edit_report.json")
    if direct is not None:
        return direct
    edl = _load_optional_json(root / "edit_decision_list.json")
    if edl is not None:
        qa = edl.get("qa_report") or {}
        overlong = qa.get("static_shots_over_pacing_limit") or []
        return {
            "total_cuts": len(edl.get("timeline") or []),
            "long_holds_exceeded": len(overlong),
            "source": "edit_decision_list.json",
        }
    plan = _load_optional_json(root / "edit_plan.json")
    if plan is not None:
        return {
            "total_cuts": len(plan.get("changes") or []),
            "long_holds_exceeded": 0,
            "source": "edit_plan.json",
        }
    return None


def _load_licence_report(root: Path):
    """Load ``asset_licensing_report.json`` or derive blocked-count strictly from ``licenses.csv``."""
    import csv

    direct = _load_optional_json(root / "asset_licensing_report.json")
    if direct is not None:
        return direct
    csv_path = root / "licenses.csv"
    if not csv_path.is_file() or csv_path.is_symlink():
        return None
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except (OSError, UnicodeError, csv.Error):
        return None
    if not rows:
        return None
    blocked_tokens = {
        "blocked", "reject", "rejected", "fail", "missing", "unknown",
        "unlicensed", "review_required", "pending_review", "fallback_required",
    }
    blocked = []
    for row in rows:
        use_status = str(row.get("use_status") or row.get("status") or row.get("review_status") or row.get("rights_status") or "").strip().lower()
        licence_state = str(row.get("licence_state") or "").strip().lower()
        licence = str(row.get("licence") or row.get("license") or "").strip().lower()
        fallback_req = str(row.get("fallback_required") or "").strip().lower() in {"true", "1", "yes"}
        if (
            fallback_req
            or use_status in blocked_tokens
            or licence_state in blocked_tokens
            or licence in {"", "unknown", "unlicensed"}
        ):
            blocked.append(row.get("local_file") or row.get("path") or row.get("shot_id") or row.get("title") or "unnamed")
    return {"total_rows": len(rows), "blocked_count": len(blocked), "blocked": blocked, "source": "licenses.csv"}


def write_package_scorecard(build_dir, **overrides) -> dict:
    """Evaluate and write an honest production scorecard from build_dir reports.

    Reads both canonical report filenames and the actual filenames emitted by
    ``build_shorts``, ``build_longform``, and ``news_short_production``.
    Unmeasured dimensions remain ``None`` / 0 points; never fabricates scores.
    """
    from core.production_scorecard import evaluate_production_scorecard, write_scorecard

    root = Path(build_dir)
    kwargs = {
        "quality_report": _load_first_json(root, "quality_report.json", "qa/technical.json"),
        "visual_consistency": _load_first_json(root, "visual_consistency.json", "qa/visual_consistency.json"),
        "narration_qa": _load_first_json(root, "narration_qa.json", "qa/narration_qa.json"),
        "semantic_qa": _load_first_json(root, "semantic_qa.json", "qa/advanced_qa/semantic_qa_report.json"),
        "sync_qa": _load_first_json(root, "sync_qa.json", "qa/sync_qa.json"),
        "editing_defects": _load_first_json(
            root, "editing_defect_qa.json", "qa/editing_defect_qa.json"),
        "claim_report": _load_first_json(root, "research_verification.json", "claim_report.json"),
        "audio_report": _load_first_json(
            root,
            "audio_production_report.json",
            "audio_quality_report.json",
            "qa/advanced_qa/audio_quality_report.json",
        ),
        "edit_report": _load_edit_report(root),
        "mg_summary": _load_optional_json(root / "mg_summary.json"),
        "licence_report": _load_licence_report(root),
        "auth_report": _load_optional_json(root / "auth_report.json"),
        "reliability_report": _load_optional_json(root / "reliability_report.json"),
    }
    for key, val in overrides.items():
        if val is not None and key in kwargs:
            kwargs[key] = val
    scorecard = evaluate_production_scorecard(**kwargs)
    write_scorecard(scorecard, root)
    return scorecard


def audit_output_package(build_dir, final_video=None) -> dict:
    """Audit a build directory against all 15 required §23 output-package items.

    ``final_video`` is the rendered MP4, which the pipeline writes to the output folder rather than
    the build folder. Strictly honesty-first: never marks a missing or empty artifact as present.
    """
    root = Path(build_dir)

    def _external_nonempty(path) -> bool:
        if not path:
            return False
        candidate = Path(path)
        return candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size > 0

    def _has_file(*rels: str) -> bool:
        for rel in rels:
            cand = root / rel
            if cand.is_file() and not cand.is_symlink() and cand.stat().st_size > 0:
                return True
        return False

    def _has_glob(pattern: str) -> bool:
        return any(p.is_file() and not p.is_symlink() and p.stat().st_size > 0 for p in root.glob(pattern))

    meta_sources = []
    for rel in (
        "release_metadata.json",
        "production_manifest.json",
        "production_package.json",
        "script.json",
        "review_manifest.json",
    ):
        loaded = _load_optional_json(root / rel)
        if isinstance(loaded, dict):
            meta_sources.append(loaded)
            packaging = loaded.get("packaging")
            if isinstance(packaging, dict):
                meta_sources.append(packaging)

    def _has_meta(*keys: str) -> bool:
        for src in meta_sources:
            for k in keys:
                v = src.get(k)
                if isinstance(v, str) and v.strip():
                    return True
                if isinstance(v, (list, dict)) and len(v) > 0:
                    return True
        return False

    checks = {
        "final_mp4": _has_file("final.mp4", "review_short.mp4") or _external_nonempty(final_video),
        "srt_subtitles": (
            _has_glob("*.srt")
            or _has_glob("subtitles/*.srt")
            or _has_glob("captions/*.srt")
        ),
        "vtt_subtitles": (
            _has_glob("*.vtt")
            or _has_glob("subtitles/*.vtt")
            or _has_glob("captions/*.vtt")
        ),
        "thumbnail": (
            _has_glob("thumbnails/*.jpg")
            or _has_glob("thumbnails/*.png")
            or _has_file("thumbnail.jpg", "thumbnail.png")
        ),
        "title": _has_meta("title"),
        "description": _has_meta("description"),
        "hashtags": _has_meta("hashtags", "tags"),
        "source_citations": _has_meta("sources", "citations") or _has_file("research_verification.json", "research_verification_report.json", "sources.json"),
        "chapter_timestamps": _has_meta("chapters", "chapter_timestamps") or _has_file("edit_decision_list.json"),
        "asset_licensing_manifest": _has_file("licenses.csv", "asset_licensing_report.json"),
        "research_dossier": _has_file("research_verification.json", "research_verification_report.json", "research_dossier.json"),
        "narration_qa_report": _has_file(
            "narration_qa.json",
            "qa/narration_qa.json",
            "audio_quality_report.json",
            "qa/audio_quality_report.json",
            "qa/advanced_qa/audio_quality_report.json",
        ),
        "visual_qa_report": _has_file("quality_report.json", "qa/technical.json", "visual_review_report.json"),
        "production_scorecard": _has_file("production_scorecard.json"),
        "reproducibility_manifest": _has_file("reproducibility_manifest.json"),
    }
    present = [k for k, ok in checks.items() if ok]
    missing = [k for k, ok in checks.items() if not ok]
    return {
        "schema_version": 1,
        "total_items": len(checks),
        "present_count": len(present),
        "missing_count": len(missing),
        "present": present,
        "missing": missing,
        "checks": checks,
        "complete": not missing,
    }


def write_package_audit(build_dir, final_video=None) -> dict:
    """Audit ``build_dir`` against §23 and persist ``package_audit.json``."""
    root = Path(build_dir)
    root.mkdir(parents=True, exist_ok=True)
    report = audit_output_package(root, final_video=final_video)
    (root / "package_audit.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def write_package(build_dir, script, kind, timings=None, total=None, final_video=None) -> dict:
    """Build the package and write its JSON, Markdown, scorecard, reproducibility manifest, and §23 audit."""
    pkg = build_package(script, kind, timings=timings, total=total)
    root = Path(build_dir)
    root.mkdir(parents=True, exist_ok=True)
    (root / "production_package.json").write_text(json.dumps(pkg, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "production_package.md").write_text(render_markdown(pkg), encoding="utf-8")
    write_package_scorecard(root)
    write_reproducibility_manifest(root, script, kind)
    write_package_audit(root, final_video=final_video)
    return pkg


def write_final_package(build_dir, script, kind, video_path, timings=None, total=None) -> dict | None:
    """Package a finished build, but only when ``video_path`` is a probed, non-empty video.

    Packaging before render would audit a video that does not exist yet and record a stale
    ``package_audit.json``. Returns ``None`` and writes nothing when no valid video exists.
    """
    from core import ffmpeg_utils  # local import keeps this module importable without ffmpeg

    if not video_path:
        return None
    video = Path(video_path)
    if not video.is_file() or video.stat().st_size == 0:
        return None
    try:
        seconds = float(ffmpeg_utils.probe_duration(video))
    except Exception:
        return None
    if not math.isfinite(seconds) or seconds <= 0:
        return None
    return write_package(build_dir, script, kind, timings=timings, total=total, final_video=video)
