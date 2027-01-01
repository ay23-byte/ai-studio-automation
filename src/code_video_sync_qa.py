"""Independent recognition evidence comparison for narration timing.

No renderer metadata is accepted as visual recognition evidence. A PASS
requires matching independently recognized speech and sampled visual text.
"""
import math
import unicodedata


def tokens(text):
    if not isinstance(text, str):
        raise ValueError("Expected text")
    text = unicodedata.normalize("NFC", text).casefold()
    return "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split()


def _flatten(records):
    if not isinstance(records, list) or not 1 <= len(records) <= 1500:
        raise ValueError("Expected 1–1500 timed records")
    out = []
    previous = 0.0
    for row in records:
        start, end = row["start"], row["end"]
        if any(type(t) not in (int, float) or not math.isfinite(t) for t in (start, end)):
            raise ValueError("Invalid timing")
        if not previous <= start < end <= 1800:
            raise ValueError("Invalid or overlapping timing")
        previous = end
        for token in tokens(row["text"]):
            out.append((token, start, end))
        if len(out) > 1500:
            raise ValueError("Token budget exceeded")
    if not out:
        raise ValueError("No lexical evidence")
    return out


def compare(reference, recognized, visual, *, language, declared_events=None):
    """Compare independent ASR words and OCR samples against expected events.

    ``declared_events`` (optional) are narration-driven element events
    (``src/narration_visual_events.resolve_event_onsets``): each carries the
    ``label`` of an on-screen element and the ``onset``/``end`` seconds of the
    narration words that explain it. When declared, the sampled frames must
    show the label's tokens near its narrated onset — the measurable
    "explains, not decorates" check — and ``visual_highlight_onset_verified``
    stops being a hard-coded False: it is True only when every declared event
    is verified, and any unverified declared event forces REVIEW on top of
    the existing gates (additive strengthening, never a bypass).
    """
    if language not in {"english", "hindi", "hinglish"}:
        raise ValueError("Unsupported language")
    a, b = _flatten(reference), _flatten(recognized)
    # Levenshtein alignment with deterministic backtrace, bounded token count.
    n, m = len(a), len(b)
    dp = [list(range(m+1))] + [[i]+[0]*m for i in range(1,n+1)]
    for i in range(1,n+1):
        for j in range(1,m+1):
            dp[i][j] = min(dp[i-1][j]+1, dp[i][j-1]+1,
                           dp[i-1][j-1]+(a[i-1][0]!=b[j-1][0]))
    i,j=n,m
    matches=[]
    while i or j:
        if i and j and dp[i][j]==dp[i-1][j-1]+(a[i-1][0]!=b[j-1][0]):
            if a[i-1][0]==b[j-1][0]:
                matches.append((a[i-1],b[j-1]))
            i-=1
            j-=1
        elif i and dp[i][j]==dp[i-1][j]+1:
            i-=1
        else:
            j-=1
    wer=dp[n][m]/n
    errors=[max(abs(x[1]-y[1]),abs(x[2]-y[2])) for x,y in matches]

    def _percentile(values, fraction):
        """Nearest-rank percentile; None when nothing matched."""
        if not values:
            return None
        ordered = sorted(values)
        rank = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
        return ordered[rank]

    # Engine C acceptance targets: initial audio/video alignment within
    # 50 ms (first aligned word boundary) and word-boundary error p95
    # within 150 ms, measured independently of the timeline generator.
    p95_error = _percentile(errors, .95)
    initial_error = abs(matches[0][0][1] - matches[0][1][1]) if matches else None
    if not isinstance(visual,list) or len(visual)>1500:
        raise ValueError("Invalid visual samples")
    observed=[]
    for row in visual:
        t=row["timestamp"]
        if type(t) not in (int,float) or not math.isfinite(t) or not 0<=t<=1800:
            raise ValueError("Invalid OCR timestamp")
        observed.append((t,set(tokens(row["text"]))))
    # Require the recognized token to be present in sampled pixels during
    # its expected speech interval; this measures presence, not highlight onset.
    hits=sum(any(x[1]<=t<x[2] and x[0] in words for t,words in observed) for x in a)
    coverage=hits/n
    max_error=max(errors) if errors else None
    # Narration-driven highlight onsets (declared events only; presence alone
    # is measured above, this measures the element at its narrated moment).
    highlight_events = []
    if declared_events is not None:
        if not isinstance(declared_events, list) or len(declared_events) > 64:
            raise ValueError("Invalid declared highlight events")
        for event in declared_events:
            if not isinstance(event, dict) or not {"label", "onset"} <= set(event):
                raise ValueError("Declared highlight events need label and onset")
            label_tokens = set(tokens(str(event["label"])))
            onset = event["onset"]
            end = event.get("end", onset)
            if (type(onset) not in (int, float) or not math.isfinite(onset)
                    or not 0 <= onset <= 1800 or not label_tokens):
                raise ValueError("Invalid declared highlight event")
            window = [row for row in observed
                      if onset - 0.75 <= row[0] <= end + 0.75]
            errors_to_onset = sorted(
                abs(row[0] - onset) for row in window
                if row[1] & label_tokens)
            # Sparse OCR sampling (one frame per word midpoint) widens the
            # search window, but a verified onset must sit within max(0.5 s,
            # half the explaining word's span + 0.25 s) of the narrated start —
            # the midpoint sample of the word itself, plus bounded slack.
            cap = max(0.5, (float(end) - float(onset)) * 0.5 + 0.25)
            errors_to_onset = [error for error in errors_to_onset if error <= cap]
            highlight_events.append({
                "label": str(event["label"])[:80], "onset": float(onset),
                "verified": bool(errors_to_onset),
                "error_seconds": round(errors_to_onset[0], 3) if errors_to_onset else None,
            })
    onsets_ok = all(row["verified"] for row in highlight_events)
    passed=(wer<=.2 and len(matches)/n>=.8 and max_error is not None and max_error<=.25
            and p95_error is not None and p95_error<=.15
            and initial_error is not None and initial_error<=.05 and coverage>=.9
            and onsets_ok)
    return {"status":"PASS" if passed else "REVIEW", "language":language,
            "word_error_rate":wer,"matched_word_fraction":len(matches)/n,
            "max_word_boundary_error_seconds":max_error,
            "p95_word_boundary_error_seconds":p95_error,
            "initial_alignment_error_seconds":initial_error,
            "visual_word_presence_fraction":coverage,
            "reference_tokens":n,"recognized_tokens":m,
            "highlight_events_declared":len(highlight_events),
            "highlight_events":highlight_events,
            "visual_highlight_onset_verified":bool(highlight_events) and onsets_ok}
