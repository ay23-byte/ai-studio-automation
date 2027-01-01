# Docuframe V2 converter — pinned upstream runtime contract

Pinned upstream: `moiensaboohi/docuframe@b984cd46c5d2c8f5e72e4395c2e106ddcab65952`.

The original V2-to-Docuframe converter had a real integration mismatch
that did not appear in unit tests or the earlier upstream history-short
demo. Docuframe `core/docuframe/voice.py:lines_of` explicitly reads
`take["take"]` and its TTS implementation builds files with numeric
`line["id"]` (`segNN.wav`). The original converter emitted
`take["id"]` and string line IDs such as `scene_1`. This could not
reliably generate voice, aligned captions or MP4 segments.

The corrected converter emits one `T01_main` take with numeric,
sequential line IDs and maps every `film.json` beat to the exact same
numeric line. The internal V2 scene IDs remain validated for uniqueness;
claim IDs, source titles, publishers and URLs are preserved verbatim.
`facts.json` includes the existing dossier topic but no fabricated
publication or verification date. A human approval remains mandatory
before real documentary release.

The existing Docuframe acceptance workflow now runs **two distinct cases**:
the original upstream `history-short` fixture and a new local draft using
V2 source-linked objects drawn solely from that pinned fixture's published
facts sheet. It invokes our real `adapter.prepare`, the upstream
`docuframe check`, `docuframe make --yes --draft` and checks the
generated draft MP4, audio stream, subtitles and manifest. The
`--yes --draft` is restricted to this explicit test fixture: it does not
authorize any user documentary or publish to YouTube.

Only a green workflow with both rendered artifacts and their output
metadata proves this small fixture contract. It does **not** establish
fact-checking for new topics, long documentary pacing, voice quality,
Hindi/Hinglish pronunciation, copyrighted-asset clearance, real research
provider reliability, 5–30 minute production or private release approval.
All those remain open Phase 2–6 acceptance requirements.
