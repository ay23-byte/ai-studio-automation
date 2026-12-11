# Hindi and Roman Hinglish localization contract

The reviewed Docuframe localizer `src/code_video_docuframe_language.py`
supports `hi` (Hindi, Devanagari) and `hinglish` (Romanized Hindi,
English technical words or mixed-script Hindi-English).

Localization is bound to the SHA-256 of the complete original script,
facts ledger and film plan. A named human reviewer must approve the exact
set of translated `text` and `spoken` fields for every original line.
Research claim/source IDs, visual beats and source attribution are not
translated or rewritten by this operation.

`hi` continues to require Devanagari in every translated line. `hinglish`
may use Roman Hindi, technical English or Devanagari, but requires nonempty
human-reviewed text with Unicode letters. A character-level validator is
not a Hindi language detector and cannot certify linguistic accuracy.
Upstream Docuframe script `lang` remains `hi` for Hindi/Hinglish voice
selection; the spoken text must be tested with the actual voice engine
before production sign-off. Romanized Hindi pronunciation may be poor
without phonetic revisions or a trained multilingual voice.

Reject translation when the underlying reviewed evidence, script digest,
line coverage or reviewer identity changes. English/Hindi localization
cannot bypass research and human publishing approval.
