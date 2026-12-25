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


def compare(reference, recognized, visual, *, language):
    """Compare independent ASR words and OCR samples against expected events."""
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
    passed=(wer<=.2 and len(matches)/n>=.8 and max_error is not None and max_error<=.25
            and p95_error is not None and p95_error<=.15
            and initial_error is not None and initial_error<=.05 and coverage>=.9)
    return {"status":"PASS" if passed else "REVIEW", "language":language,
            "word_error_rate":wer,"matched_word_fraction":len(matches)/n,
            "max_word_boundary_error_seconds":max_error,
            "p95_word_boundary_error_seconds":p95_error,
            "initial_alignment_error_seconds":initial_error,
            "visual_word_presence_fraction":coverage,
            "reference_tokens":n,"recognized_tokens":m,
            "visual_highlight_onset_verified":False}
