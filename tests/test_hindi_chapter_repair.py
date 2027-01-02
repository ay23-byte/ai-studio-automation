import json
from unittest.mock import patch

import pytest

from core import script_engine as engine, llm


def test_known_spelling_preserves_claims_and_phrases():
    text = "यह एक उदाहरण है। " * 10
    draft = {"sections": [{"narration":text}, {"narration":"यह NASA का research data है।", "claim_refs":["C1"]}]}
    with pytest.raises(engine.LongformLanguageError) as caught:
        engine.validate_longform_language(draft, "hindi")
    assert caught.value.chapter_indexes == (1,)
    with patch.object(llm, "complete", side_effect=AssertionError):
        result, _ = engine._try_longform_language_fallback("", "hindi", caught.value, draft)
    assert result["sections"][0] == draft["sections"][0]
    assert result["sections"][1] == {"narration":"यह नासा का research data है।", "claim_refs":["C1"]}
    assert engine._hindi_chapter_spelling("NASA-2 के लिए NASA, फिर NASA data") == "NASA-2 के लिए नासा, फिर NASA data"


def test_hindi_only_sends_remaining_chapter_and_retries_truncated_quota_hint():
    text = "यह एक उदाहरण है। " * 10
    draft = {"sections":[{"narration":text},{"narration":"यह NASA है।"},{"narration":"यह Unknown है।"}]}
    with pytest.raises(engine.LongformLanguageError) as caught:
        engine.validate_longform_language(draft,"hindi")
    error = llm.LLMError("groq","HTTP 429 Please try again in 29")
    response = json.dumps({"sections":[{"index":2,"narration":"यह अज्ञात है।"}]})
    with (patch.object(llm,"configured_providers",return_value=[{"name":"groq"}]),
          patch.object(llm,"complete",side_effect=[error,error,response]) as complete,
          patch.object(engine.time,"sleep") as sleep,
          patch.object(engine.gemini_policy,"record_usage")):
        result, _ = engine._try_longform_language_fallback("", "hindi", caught.value, draft)
    assert result["sections"][1]["narration"] == "यह नासा है।"
    assert complete.call_count == 3
    assert [c.args[0] for c in sleep.call_args_list] == [29,60]
