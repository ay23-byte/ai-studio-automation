"""Mission 03 item 7: the shipped pronunciation lexicon and its resolution rules."""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import pronunciation_lexicon as lexicon

REQUIRED_CATEGORIES = (
    "scientific_terms", "historical_names", "geographical_locations",
    "technical_vocabulary", "acronyms", "numbers_dates",
)


def _entry(**overrides):
    entry = {"written": "Testword", "spoken": "TEST word", "languages": ["english"],
             "note": "run 00000000000 recorded the provider misreading this lexeme."}
    entry.update(overrides)
    return entry


def _lexicon(categories=None, **overrides):
    data = {"schema": lexicon.SCHEMA, "version": "9.9.9",
            "addition_policy": "Every entry needs a note naming its evidence.",
            "categories": {name: [] for name in REQUIRED_CATEGORIES}}
    if categories is not None:
        data["categories"].update(categories)
    # Keyword arguments that name a category populate that category; anything else
    # overrides a top-level field (schema, version, addition_policy).
    for key, value in overrides.items():
        if key in REQUIRED_CATEGORIES:
            data["categories"][key] = value
        else:
            data[key] = value
    return data


class ShippedLexiconTests(unittest.TestCase):
    def test_shipped_file_loads_and_validates(self):
        data = lexicon.load_lexicon()
        self.assertEqual(data["schema"], lexicon.SCHEMA)
        self.assertTrue(data["version"].strip())
        self.assertIn("addition_policy", data)

    def test_every_required_dictionary_class_is_present(self):
        data = lexicon.load_lexicon()
        for name in REQUIRED_CATEGORIES:
            self.assertIn(name, data["categories"], name)

    def test_missing_or_corrupt_file_is_an_error_not_a_silent_disable(self):
        with self.assertRaises(lexicon.LexiconError):
            lexicon.load_lexicon(Path(__file__).parent / "definitely-absent.json")
        broken = Path(__file__).parent / "_broken_lexicon.json"
        broken.write_text("{not json", encoding="utf-8")
        self.addCleanup(broken.unlink)
        with self.assertRaises(lexicon.LexiconError):
            lexicon.load_lexicon(broken)


class ValidationTests(unittest.TestCase):
    def test_unsupported_schema_is_rejected(self):
        with self.assertRaises(lexicon.LexiconError):
            lexicon.validate_lexicon(_lexicon(schema="pronunciation_lexicon_v0"))

    def test_unknown_category_is_rejected(self):
        data = _lexicon()
        data["categories"]["slang"] = [_entry()]
        with self.assertRaises(lexicon.LexiconError):
            lexicon.validate_lexicon(data)

    def test_entry_without_evidence_note_is_rejected(self):
        data = _lexicon(acronyms=[_entry(note="")])
        with self.assertRaises(lexicon.LexiconError) as caught:
            lexicon.validate_lexicon(data)
        self.assertIn("note", str(caught.exception))

    def test_thin_note_is_rejected(self):
        with self.assertRaises(lexicon.LexiconError):
            lexicon.validate_lexicon(_lexicon(acronyms=[_entry(note="it sounds weird")]))

    def test_unsupported_language_is_rejected(self):
        with self.assertRaises(lexicon.LexiconError):
            lexicon.validate_lexicon(_lexicon(acronyms=[_entry(languages=["tamil"])]))

    def test_conflicting_entries_are_rejected_instead_of_shadowed(self):
        data = _lexicon(acronyms=[_entry(written="XRAY", spoken="X RAY"),
                                  _entry(written="XRAY", spoken="EX RAY")])
        with self.assertRaises(lexicon.LexiconError) as caught:
            lexicon.validate_lexicon(data)
        self.assertIn("conflicting", str(caught.exception))

    def test_same_written_form_in_different_languages_may_differ(self):
        data = _lexicon(acronyms=[_entry(written="XRAY", spoken="X RAY", languages=["english"]),
                                  _entry(written="XRAY", spoken="एक्स रे", languages=["hindi"])])
        self.assertEqual(lexicon.substitutions("english", data=data)["XRAY"], "X RAY")
        self.assertEqual(lexicon.substitutions("hindi", data=data)["XRAY"], "एक्स रे")

    def test_markup_cannot_smuggle_itself_into_the_spoken_form(self):
        for bad in ("<break time='50ms'/>", "[silent]", "  "):
            with self.assertRaises(lexicon.LexiconError, msg=bad):
                lexicon.validate_lexicon(_lexicon(acronyms=[_entry(spoken=bad)]))

    def test_spoken_key_is_mandatory(self):
        entry = _entry()
        del entry["spoken"]
        with self.assertRaises(lexicon.LexiconError):
            lexicon.validate_lexicon(_lexicon(acronyms=[entry]))


class ResolutionTests(unittest.TestCase):
    def test_exclusion_entry_is_not_a_substitution(self):
        data = _lexicon(acronyms=[_entry(written="NASA", spoken=None)])
        self.assertEqual(lexicon.substitutions("english", data=data), {})
        self.assertIn("NASA", lexicon.exclusions("english", data=data))

    def test_language_filtering(self):
        data = _lexicon(acronyms=[_entry(written="ONLYHI", spoken="H I", languages=["hindi"])])
        self.assertEqual(lexicon.substitutions("english", data=data), {})
        self.assertIn("ONLYHI", lexicon.substitutions("hindi", data=data))

    def test_category_selection(self):
        data = _lexicon(acronyms=[_entry(written="ONLYACR")])
        self.assertIn("ONLYACR", lexicon.substitutions("english", categories=["acronyms"], data=data))
        self.assertEqual(lexicon.substitutions("english", categories=["numbers_dates"], data=data), {})
        with self.assertRaises(lexicon.LexiconError):
            lexicon.substitutions("english", categories=["nonsense"], data=data)

    def test_resolve_map_precedence_is_lexicon_then_overrides(self):
        data = _lexicon(acronyms=[_entry(written="STS", spoken="S T S")])
        self.assertEqual(lexicon.resolve_map("english", overrides={"STS": "ESS TEE ESS"},
                                            data=data)["STS"], "ESS TEE ESS")
        self.assertEqual(lexicon.resolve_map("english", overrides={"NEW": "n yoo"},
                                            data=data)["NEW"], "n yoo")

    def test_resolve_map_ignores_malformed_overrides(self):
        data = _lexicon()
        resolved = lexicon.resolve_map("english", overrides={"": "x", "y": "", 3: "z", "ok": "OK"},
                                       data=data)
        self.assertEqual(resolved, {"ok": "OK"})

    def test_digest_is_stable_and_sensitive_to_content(self):
        data = _lexicon(acronyms=[_entry(written="AAA", spoken="A A A")])
        other = _lexicon(acronyms=[_entry(written="AAA", spoken="A A B")])
        self.assertEqual(lexicon.lexicon_digest(data), lexicon.lexicon_digest(_lexicon(
            acronyms=[_entry(written="AAA", spoken="A A A")])))
        self.assertNotEqual(lexicon.lexicon_digest(data), lexicon.lexicon_digest(other))

    def test_note_text_does_not_change_the_resolved_digest(self):
        a = _lexicon(acronyms=[_entry(written="AAA", spoken="A A A", note="run 1 evidence here")])
        b = _lexicon(acronyms=[_entry(written="AAA", spoken="A A A", note="run 2 evidence here")])
        self.assertEqual(lexicon.lexicon_digest(a), lexicon.lexicon_digest(b))

    def test_summary_reports_what_a_build_can_cite(self):
        data = _lexicon(acronyms=[_entry(written="AAA", spoken="A A A"),
                                  _entry(written="BBB", spoken=None)])
        summary = lexicon.summary("english", data=data)
        self.assertEqual(summary["schema"], lexicon.SCHEMA)
        self.assertEqual(summary["version"], "9.9.9")
        self.assertEqual(summary["entries"], 2)
        self.assertEqual(summary["substitutions"], 1)
        self.assertEqual(summary["exclusions"], 1)
        self.assertEqual(summary["per_category"]["acronyms"], 2)
        self.assertEqual(len(summary["digest"]), 64)


class AppliedEntryTests(unittest.TestCase):
    def test_only_whole_word_matches_are_reported(self):
        mapping = {"STS": "S T S"}
        self.assertEqual(lexicon.applied_entries("The STS-31 mission", mapping),
                         [{"written": "STS", "spoken": "S T S"}])
        self.assertEqual(lexicon.applied_entries("Restore the postss", mapping), [])

    def test_case_insensitive_match_reports_the_authored_form(self):
        hits = lexicon.applied_entries("the sts mission", {"STS": "S T S"})
        self.assertEqual(hits, [{"written": "STS", "spoken": "S T S"}])

    def test_multiple_entries_are_all_reported(self):
        mapping = {"alpha": "AL pha", "beta": "BAY ta"}
        hits = {hit["written"] for hit in lexicon.applied_entries("alpha and beta", mapping)}
        self.assertEqual(hits, {"alpha", "beta"})


class VoiceIntegrationTests(unittest.TestCase):
    def setUp(self):
        for name in ("TTS_PRONUNCIATION_MAP", "PRONUNCIATION_LEXICON"):
            self._clear(name)
            os.environ.pop(name, None)

    def _clear(self, name):
        self.addCleanup(os.environ.pop, name, None)

    def test_shipped_map_for_a_language(self):
        from core.voice import shipped_pronunciation_map
        resolved = shipped_pronunciation_map("english")
        self.assertEqual(resolved.get("STS"), "S T S")

    def test_no_language_keeps_the_legacy_empty_map(self):
        from core.voice import shipped_pronunciation_map
        self.assertEqual(shipped_pronunciation_map(None), {})

    def test_environment_overrides_the_shipped_lexicon(self):
        os.environ["TTS_PRONUNCIATION_MAP"] = json.dumps({"STS": "ESS TEE ESS"})
        from core.voice import shipped_pronunciation_map
        self.assertEqual(shipped_pronunciation_map("english")["STS"], "ESS TEE ESS")

    def test_documented_opt_out_disables_the_lexicon(self):
        os.environ["PRONUNCIATION_LEXICON"] = "off"
        from core.voice import shipped_pronunciation_map
        self.assertEqual(shipped_pronunciation_map("hindi"), {})

    def test_apply_still_prefers_an_explicit_mapping(self):
        from core.voice import _apply_pronunciation_map
        self.assertEqual(_apply_pronunciation_map("the STS flew", {"STS": "S T S"}),
                         "the S T S flew")
        # A tolerant dict skips non-string entries instead of raising (historical contract).
        self.assertEqual(_apply_pronunciation_map("alpha", {"alpha": 5, "beta": "x"}), "alpha")

    def test_language_argument_reaches_the_shipped_lexicon(self):
        from core.voice import _apply_pronunciation_map
        self.assertEqual(_apply_pronunciation_map("यह 17,000 है", language="hindi"),
                         "यह 17000 है")


if __name__ == "__main__":
    unittest.main()
