"""A quote must be verbatim in word, order and spelling — not in line wrapping.

Publisher pages arrive with their own newlines and indentation; a reviewer quoting them
writes one run of spaces. The exact-substring test rejected honest quotes that way, which
sent `facts` to BLOCKED on packages whose content was fine (see the quotes in
docs/audit/diag-release-certification.txt). Only whitespace layout is ignored here.
"""
import unittest

from core.rendered_release_review import valid_quote

PAGE = ("Adani Enterprises plans to raise the money through a public issue of\n"
        "   secured, rated, listed non-convertible debentures, the company said.\n"
        "The issue opens on 9 December and closes on 22 December.")


class QuoteTests(unittest.TestCase):
    def test_a_quote_that_spans_a_line_break_is_accepted(self):
        self.assertTrue(valid_quote({"S1": PAGE}, "S1",
                                    "the company said. The issue opens on 9 December"))

    def test_indentation_and_repeated_spaces_do_not_matter(self):
        self.assertTrue(valid_quote({"S1": PAGE}, "S1",
                                    "public issue of   secured, rated, listed non-convertible"))

    def test_a_changed_word_is_rejected(self):
        self.assertFalse(valid_quote({"S1": PAGE}, "S1",
                                     "The issue opens on 10 December and closes on 22 December"))

    def test_a_paraphrase_is_rejected(self):
        self.assertFalse(valid_quote({"S1": PAGE}, "S1",
                                     "The company will raise money via debentures"))

    def test_a_quote_from_another_source_is_rejected(self):
        self.assertFalse(valid_quote({"S1": PAGE}, "S2", "The issue opens on 9 December"))

    def test_a_trivial_fragment_is_rejected(self):
        self.assertFalse(valid_quote({"S1": PAGE}, "S1", "9 December"))

    def test_a_missing_or_non_text_quote_is_rejected(self):
        self.assertFalse(valid_quote({"S1": PAGE}, "S1", None))
        self.assertFalse(valid_quote({"S1": PAGE}, "S1", ""))
        self.assertFalse(valid_quote({}, "S1", "The issue opens on 9 December and closes"))


if __name__ == "__main__":
    unittest.main()
