"""Optional local speech alignment. Never substitute ASR text for approved copy."""
import difflib
import hashlib
import json
import math
import os
import re
import unicodedata
from pathlib import Path


def token(text):
    return "".join(c for c in unicodedata.normalize("NFC", text.casefold())
                   if unicodedata.category(c)[0] in "LMN")


def align(tokens, words):
    source = [token(t) for t in tokens]
    heard = [token(w['text']) for w in words]
    pairs = difflib.SequenceMatcher(None, source, heard, autojunk=False)
    return {i+k: words[j+k] for i,j,n in pairs.get_matching_blocks()
            for k in range(n) if source[i+k]}


def measure(root, voice, language, total):
    if os.getenv("STUDIO_ALIGN_SPEECH") != "1":
        return []
    from core.local_evidence import transcribe_mix
    report = transcribe_mix(voice, Path(root), language=language)
    with Path(voice).open("rb") as f:
        report["voice_sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
    words = report['words']
    prev = 0.
    for w in words:
        if not prev <= w['start'] <= w['end'] <= total + .5:
            raise ValueError("Invalid word time in narration alignment")
        prev = w['start']
    (Path(root)/'speech_alignment.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf8')
    return words


def beat_lengths(section, beats, words, cursor):
    """Keep the chapter boundaries, including any presenter or title already on screen."""
    if not words or len(beats) < 2 or not all(b.get('narration_passage') for b in beats):
        return None
    passages = [b['narration_passage'].split() for b in beats]
    copied = [w for row in passages for w in row]
    if copied != section['narration'].split() or not all(passages):
        return None
    start = section['_start']
    end = start + section['_dur']
    matches = align(copied, [w for w in words if start-.5 <= w['start'] < end])
    if len(matches) < .85*len(copied):
        return None
    cuts = [cursor]
    pos = 0
    for row in passages[:-1]:
        pos += len(row)
        if pos not in matches:
            return None
        cuts.append(matches[pos]['start'])
    cuts.append(end)
    lengths = [b-a for a,b in zip(cuts,cuts[1:])]
    return lengths if min(lengths) >= 1 else None


def seconds(value):
    h,m,s = value.split(':')
    return int(h)*3600 + int(m)*60 + float(s)


def _captions(path):
    lines = path.read_text(encoding="utf8").splitlines()
    cues, tokens = [], []
    for i,line in enumerate(lines):
        cols = line.split(',',9)
        if not line.startswith("Dialogue:") or len(cols)!=10 or cols[3]!='Cap':
            continue
        text = re.sub(r"\{[^}]*\}", "", cols[9]).replace(r'\N',' ')
        begin = len(tokens)
        tokens.extend(text.split())
        cues.append((i,cols,begin,len(tokens)))
    return lines, cues, tokens


def refine(path, words, format_time):
    if not words:
        return
    lines, cues, tokens = _captions(path)
    matched = align(tokens, words)
    # Mixed-language recognition and translations can have sparse, misleading matches.
    coverage = len(matched)/max(1,len(tokens))
    changed = 0
    if coverage >= .8:
        for prev,cur in zip(cues,cues[1:]):
            i,a,_,last = prev
            j,b,first,_ = cur
            if first not in matched or last-1 not in matched:
                continue
            left, right = matched[last-1], matched[first]
            t = (left['end']+right['start'])/2
            if (not math.isfinite(t) or abs(seconds(b[1])-t)>1.25
                    or abs(seconds(a[2])-seconds(b[1]))>.12
                    or not seconds(a[1])+.16 <= t <= seconds(b[2])-.16):
                continue
            a[2] = b[1] = format_time(t)
            lines[i],lines[j] = ','.join(a), ','.join(b)
            changed += 1
    if changed:
        path.write_text('\n'.join(lines)+'\n',encoding='utf8')
    path.with_name('caption_refinement.json').write_text(json.dumps(dict(
        matched_tokens=len(matched), caption_tokens=len(tokens), coverage=coverage,
        adjusted_boundaries=changed, status='REVIEW' if coverage < .8 else 'aligned')),encoding='utf8')


def review(path, words):
    """Compare the encoded mix to ASS timings. Retain low coverage and drift."""
    _, cues, tokens = _captions(path)
    matched = align(tokens, words)
    errors = []
    for _, fields, first, last in cues:
        start, end = seconds(fields[1]), seconds(fields[2])
        for index in range(first, last):
            word = matched.get(index)
            if word:
                midpoint = (word['start'] + word['end']) / 2
                outside = round(1000 * max(0., start-midpoint, midpoint-end))
                if outside > 250:
                    errors.append(dict(text=tokens[index], caption_start=start,
                                       caption_end=end, midpoint=midpoint, outside_ms=outside))
    return dict(status="REVIEW", certified=False,
                method="Exact ordered matches between mix ASR and ASS. No pixel verification.",
                captions_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                caption_tokens=len(tokens), matched=len(matched), recognized_tokens=len(words),
                outside_over_250ms=len(errors), exceptions=errors)
