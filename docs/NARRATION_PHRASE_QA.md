# PN-005 independent narration phrase inspection

Use a local multilingual CTranslate2 Whisper model and faster-whisper.
No model download or network recognition is performed by this inspector.
Prepare an ordered JSON array of exact rendered phrase audio paths and
immutable expected spoken text, for example:

```json
[{"audio":"output/s0.wav","expected":"Light travels through space."}]
```

Run:

```bash
python -m src.narration_phrase_qa --manifest phrases.json \
  --model /path/to/local/model --language english --report phrase-qa.json
```

Languages: english, hindi, hinglish. A single model inspects all phrases.
Reports contain missing, substituted and extra words, WER, lexical scores,
phrase indices for repair review, and SHA-256 bindings to audio and reference
text. Any lexical discrepancy causes REVIEW (exit 2). No existing report is
overwritten. Model failures raise rather than certifying unseen audio.

The manifest must reflect the intended spoken wording, including explicitly
approved pronunciation aliases. ASR may transcribe equivalent Hinglish words
in a different script or normalize numbers and acronyms. Such disagreements
are candidates for review, not confirmed phonetic errors. Lexical agreement
does not prove correct pronunciation, emotional delivery or voice quality.
PN-006 will integrate bounded regeneration; this CLI does not change the
production voice engine or publish anything. Offline tests inject recognition
fixtures; live inference remains to be tested.
