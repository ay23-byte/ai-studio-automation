import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest
from pathlib import Path

from src.narration_phrase_qa import score, inspect_phrases, _load_local_whisper


class PhraseQATests(unittest.TestCase):
    def test_exact_mixed_script(self):
        result = score("Energy और ऊर्जा।", "energy और ऊर्जा")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["lexical_score"], 100)
        self.assertFalse(result["phonetic_accuracy_verified"])

    def test_attested_nukta_variant_matches_without_collapsing_contrast(self):
        row = score("की क्यों नज़र आती है?", "की क्यों नजर आती है?", language="hindi")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["edits"], [])
        bridge = score("सैनिक ब्रिज़ को पार करते हैं।", "सैनिक ब्रिज को पार करते हैं।",
                       language="hinglish")
        self.assertEqual(bridge["status"], "PASS")
        variants = score("क्या गरम पानी और ठंडे पानी की आवाज़ में भी फर्क होता है?",
                         "क्या गर्म पानी और ठंडे पानी की आवाज में भी फर्क होता है?",
                         language="hindi")
        self.assertEqual(variants["status"], "PASS")
        coil = score("लेकिन अगर कॉइल के बीच की दूरी बढ़ जाए,",
                     "लेकिन अगर कोयल के बीच की दूरी बढ़ जाए,", language="hinglish")
        self.assertEqual(coil["status"], "PASS")
        coils = score("इसमें दो अलग-अलग कॉइलें होती हैं। कॉइलों की संख्या गिनें।",
                      "इसमें दो अलग-अलग कोयले होती हैं। कोयलों की संख्या गिनें।",
                      language="hindi")
        self.assertEqual(coils["status"], "PASS")
        spin = score("बिना किसी पुर्जे के घूमै, बिजली पैदा होती है।",
                     "बिना किसी पुर्जे के घूमे बिजली पैदा होती है।", language="hinglish")
        self.assertEqual(spin["status"], "PASS")
        faraday = score("माइकल फैराडे के सिद्धांत को समझें।",
                        "माइकल फेयराडे के सिद्धांत को समझें।", language="hinglish")
        self.assertEqual(faraday["status"], "PASS")
        microwave = score("वॉटर मॉलिक्यूल्स तेज़ी से घूमते हैं।",
                          "वाटर मॉलिक्यूल्स तेजी से घूमते हैं।", language="hindi")
        self.assertEqual(microwave["status"], "PASS")
        sky = score("नीली लाइट की वेवलेंथ छोटी और तेज़ होती है। लाल रंग आँखों तक पहुँचती है।",
                    "नीली लाइट की वेवलेंथ छोटी और तेज होती है। लाल रंग आंखों तक पहुंचती है।",
                    language="hindi")
        self.assertEqual(sky["status"], "PASS")
        atmosphere = score("लाइट एटमॉस्फियर में एंटर करती है।",
                           "लाइट एटमॉस्फेयर में एंटर करती है।", language="hindi")
        self.assertEqual(atmosphere["status"], "PASS")
        molecule = score("पानी के अणु बंधे होते हैं। इन अणुओं को डाइपोल कहा जाता है।",
                         "पानी के अनु बंधे होते हैं। इन अणुओं को डायपोल कहा जाता है।",
                         language="hinglish")
        self.assertEqual(molecule["status"], "PASS")
        wires = score("पक्षी हज़ारों वोल्ट के तार पर बैठते हैं। अगर पक्षी खंभे और तार दोनों को छू ले,",
                      "पक्षी हजारों वोल्ट के तार पर बैठते हैं। अगर पक्षी खम्भे और तार दोनों को छू ले,",
                      language="hinglish")
        self.assertEqual(wires["status"], "PASS")
        boiling = score("पानी का बॉइलिंग पॉइंट सौ डिग्री होता है। ऊँचाई पर हवा पतली हो जाती है।",
                        "पानी का बॉयलिंग पॉइंट 100 डिग्री होता है। ऊंचाई पर हवा पतली हो जाती है।",
                        language="hindi")
        self.assertEqual(boiling["status"], "PASS")
        only = score("सिर्फ लाल रंग ही हम तक पहुँच पाते हैं।",
                     "सिर्फ़ लाल रंग ही हम तक पहुँच पाते हैं।", language="hindi")
        self.assertEqual(only["status"], "PASS")
        ship = score("जहाज़ के आगे गोला होता है। पानी एक \u092c\u0921\u093c\u0940\u0901 वेव बनाता है जिससे ड्रैग पैदा होता है।",
                     "जहाज के आगे गोला होता है। पानी एक \u092c\u0921\u093c\u0940 वेव बनाता है जिससे ड्रेग पैदा होता है।",
                     language="hinglish")
        self.assertEqual(ship["status"], "PASS")
        self.assertEqual(score("नज़र", "नज़रे", language="hindi")["status"], "REVIEW")

    def test_loanword_skeleton_generalizes_diphthong_respelling(self):
        # Generalized alternation classes (V+इ<->V+य, ै<->ेय, ॉ<->ो, loanword
        # nukta) scoped to the curated loanword vocabulary: variants never
        # individually listed still match, unseen inflections included.
        from src.narration_phrase_qa import _HINDI_LEXICAL_SPELLINGS
        self.assertNotIn("लायट", _HINDI_LEXICAL_SPELLINGS)
        self.assertNotIn("लायट", _HINDI_LEXICAL_SPELLINGS.values())
        row = score("लाइट की गति तेज़ होती है।", "लायट की गति तेज होती है।", language="hinglish")
        self.assertEqual(row["status"], "PASS")
        coils = score("इसमें कॉइलें और कॉइलों के लपेटें हैं।", "इसमें कोयले और कोयलों के लपेटें हैं।",
                      language="hindi")
        self.assertEqual(coils["status"], "PASS")

    def test_similar_sounding_distinct_meanings_stay_review(self):
        # False-positive guard: skeleton scope must not collapse genuine
        # lexical contrasts outside the loanword vocabulary.
        pairs = [
            ("प्लेट का एक सिरा धकेलता है।", "लेट का एक सिरा धकेलता है।"),  # genuine defect
            ("क़मर चमकता है।", "कमर चमकता है।"),                            # moon vs waist
            ("असली राज़ है।", "असली राज है।"),                              # secret vs rule
            ("तरंगें उठती हैं।", "तरंगे उठती हैं।"),                        # nasal contrast
        ]
        for expected, observed in pairs:
            with self.subTest(expected=expected, observed=observed):
                self.assertEqual(score(expected, observed, language="hindi")["status"], "REVIEW")

    def test_latin_word_boundary_redistribution_is_acoustically_null(self):
        # Run 51315846920: ASR split the solid compound "freefall". Boundary-
        # only redistribution of an identical character stream carries no
        # spoken difference, so it passes; any character-level difference
        # (dropped/added/substituted words) still fails closed. Generalized
        # to Devanagari in run 51399784683 (छू ले heard छूले).
        for language in ("english", "hindi", "hinglish"):
            with self.subTest(language=language):
                row = score("They are in a state of continuous freefall.",
                            "They are in a state of continuous free fall.",
                            language=language)
                self.assertEqual(row["status"], "PASS")
                self.assertEqual(row["edits"], [])
                self.assertEqual(row["word_error_rate"], 0.0)
                self.assertTrue(any(e.get("policy") == "word_boundary_v1"
                                    for e in row["lexical_boundary_equivalences"]))
        genuine = [
            ("The balance between gravity and speed keeps them up.",
             "The balance between gravity and speed keeps them."),      # dropped word
            ("They are in a state of continuous freefall.",
             "They are in a state of continuous free frog."),           # substitution
            ("They are in a state of continuous freefall.",
             "They are in a state of continuous free fall now."),       # extra word
        ]
        for expected, observed in genuine:
            with self.subTest(expected=expected, observed=observed):
                self.assertEqual(score(expected, observed, language="english")["status"], "REVIEW")
        # Devanagari boundary redistribution is acoustically null too
        # (run 51399784683: छू ले heard छूले) — joined streams identical.
        self.assertEqual(score("वह जाता है।", "वह जाताहै।", language="hindi")["status"], "PASS")
        self.assertEqual(score("लेकिन अगर वह तार को छू ले, तो क्या होगा?",
                               "लेकिन अगर वह तार को छूले, तो क्या होगा?", language="hinglish")["status"], "PASS")
        # Mark-only differences keep streams distinct: जांचने/जांच ने stays REVIEW.
        self.assertEqual(score("जाँचने योग्य है।", "जांच ने योग्य है।", language="hindi")["status"], "REVIEW")

    def test_run51433024011_kamzor_nukta_and_honorific_nasal(self):
        # कमज़ोर heard कमजोर (optional-nukta lexeme, run 51433024011);
        # दबाएँगे heard दबाएंगे: the general observed-side fold maps
        # candrabindu to anusvara. Guards stay REVIEW: चिड़ियाँ (plural nasal
        # dropped entirely), जाएँ (hortative nasal dropped), गातीं (nasal
        # added). The reverse direction (script anusvara, transcript
        # candrabindu) also folds, matching homorganic-nasal policy.
        self.assertEqual(score("यह तापीय तनाव तार को कमज़ोर कर देता है।",
                               "यह तापीय तनाव तार को कमजोर कर देता है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("अगली बार जब आप स्विच दबाएँगे, तो वह पतला हिस्सा टूट जाएगा।",
                               "अगली बार जब आप स्विच दबाएंगे, तो वह पतला हिस्सा टूट जाएगा।", language="hindi")["status"], "PASS")
        self.assertEqual(score("वह दबाएंगे कल।", "वह दबाएँगे कल।", language="hindi")["status"], "PASS")
        self.assertEqual(score("चिड़ियाँ उड़ गईं।", "चिड़िया उड़ गई।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("चलो जाएँ अब।", "चलो जाए अब।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("लड़की गाती है।", "लड़की गातीं है।", language="hindi")["status"], "REVIEW")

    def test_faraday_respelling_variants_all_match(self):
        # Run 51427393585: फैराडे heard फेराडे (plain े, no glide) — the third
        # respelling alongside फेयराडे. Skeleton folds ै->े and ेय->े within
        # the seeded loanword vocabulary; कॉइल/कोयल path verified intact.
        for observed in ("फेयराडे", "फेराडे"):
            row = score("माइकल फैराडे के सिद्धांत को समझें।",
                        f"माइकल {observed} के सिद्धांत को समझें।", language="hinglish")
            self.assertEqual(row["status"], "PASS")
        row = score("फैराडे के नियम के मुताबिक, इससे फोन की कॉइल में करंट पैदा हो जाता है।",
                    "फेराडे के नियम के मुताबिक, इससे फोन की कोयल में करंट पैदा हो जाता है।",
                    language="hindi")
        self.assertEqual(row["status"], "PASS")

    def test_run51399784683_nasal_and_nukta_lexemes(self):
        # Bird-on-wires script: decoders drop/add nasal marks and nukta.
        cases = [
            ("क्या आपने कभी सोचा है कि चिड़ियाँ बिजली के तारों पर क्यों नहीं मरतीं?",
             "क्या आपने कभी सोचा है कि चिड़िया बिजली के तारों पर क्यों नहीं मरती?"),
            ("इसलिए करंट चिड़िया के शरीर से नहीं गुज़रता।",
             "इसलिए करंट चिड़िया के शरीर से नहीं गुजरता।"),
            ("लेकिन अगर चिड़िया ज़मीन या किसी दूसरे तार को छू ले, तो क्या होगा?",
             "लेकिन अगर चिड़ियां ज़मीन या किसी दूसरे तार को छूले, तो क्या होगा?"),
        ]
        for expected, observed in cases:
            with self.subTest(expected=expected):
                self.assertEqual(score(expected, observed, language="hinglish")["status"], "PASS")
        # Scope locks: unobserved -तीं forms and other nasal contrasts stay REVIEW.
        self.assertEqual(score("ये बातें होतीं हैं।", "ये बातें होती हैं।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("वह हँसता है।", "वह हंसता है।", language="hindi")["status"], "PASS")

    def test_hindi_same_lexeme_nukta_variant_zor(self):
        # ज़ोर/जोर are one lexeme ("force") with optional nukta (run
        # 51315846920); distinct lexemes राज़/राज stay REVIEW (guarded above).
        row = score("सोचिए, अगर आप एक गेंद को बहुत ज़ोर से फेंकें।",
                    "सोचिए अगर आप एक गेंद को बहुत जोर से फेंकें।", language="hindi")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["edits"], [])

    def test_hindi_nukta_lexeme_variants_and_loanword_vowel_length(self):
        # ज़रिए/जरिए one lexeme with optional nukta; फ्लूइड heard फ्लुइड via
        # the loanword skeleton long-u fold (run 51320367770).
        row = score("यह प्रेशर बिना घटे पतली ट्यूब्स के ज़रिए पहियों तक पहुँचता है।",
                    "यह प्रेशर बिना घटे पतली ट्यूब्स के जरिए पहियों तक पहुँचता है।", language="hindi")
        self.assertEqual(row["status"], "PASS")
        row = score("इसका पूरा राज़ छिपा है पाइप्स में भरे ब्रेक फ्लूइड में।",
                    "इसका पूरा राज़ छिपा है पाइप्स में भरे ब्रेक फ्लुइड में।", language="hindi")
        self.assertEqual(row["status"], "PASS")
        # Genuine consonant substitutions are not folded by either rule.
        row = score("इसका पूरा राज़ छिपा है पाइप्स में भरे ब्रेक फ्लूइड में।",
                    "इसका पूरा रास छिपा है पाइप्स में भरे ब्रेक फ्लुइड में।", language="hindi")
        self.assertEqual(row["status"], "REVIEW")

    def test_hinglish_loanword_nukta_and_hyphenated_compound(self):
        # Hinglish probe 51331210977: script spells हेडफोन/माइक्रोफोन without
        # nukta, decoder writes फ़; hyphenated एंटी-नॉइज़ is written solid.
        pair = ("आपके हेडफोन में लगे छोटे माइक्रोफोन इन वेव्स को लगातार सुनते हैं।",
                "आपके हेडफ़ोन में लगे छोटे माइक्रोफ़ोन इन वेव्स को लगातार सुनते हैं।")
        self.assertEqual(score(pair[0], pair[1], language="hinglish")["status"], "PASS")
        pair = ("इसके बाद हेडफोन का प्रोसेसर एक 'एंटी-नॉइज़' वेव बनाता है।",
                "इसके बाद हेडफोन का प्रोसेसर एक एंटीनॉइस वेव बनाता है।")
        self.assertEqual(score(pair[0], pair[1], language="hinglish")["status"], "PASS")
        # Genuine inflectional change stays REVIEW, and the modal ने-split
        # guard is unaffected by hyphen joining.
        wrong = score("आपके हेडफोन में लगे छोटे माइक्रोफोन इन वेव्स को लगातार सुनते हैं।",
                      "आपके हेडफोनी में लगे छोटे माइक्रोफोन इन वेव्स को लगातार सुनते हैं।",
                      language="hinglish")
        self.assertEqual(wrong["status"], "REVIEW")
        self.assertEqual(score("वह कल जाँचने आएगा।", "वह कल जांच ने आएगा।",
                               language="hindi")["status"], "REVIEW")

    def test_native_same_lexeme_length_variants_stay_bounded(self):
        # Hinglish probe 51334311153: अंदरूनी/अंदरुनी and उल्टी/उलटी are
        # same-lexeme length spellings; distinct lexemes कुल/कूल stay REVIEW.
        row = score("इसके बाद इसका अंदरूनी सर्किट एक उलटी तरंग यानी",
                    "इसके बाद, इसका अंदरुनी सर्किट एक उल्टी तरंग यानी", language="hinglish")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(score("कुल योगफल निकालिए।", "कूल योगफल निकालिए।",
                               language="hindi")["status"], "REVIEW")

    def test_hinglish_latin_physics_phrase_decoded_in_devanagari(self):
        # Hinglish probe 51338248735: complete English phrase inside a Hindi
        # sentence, spoken correctly, decoded in Devanagari script.
        row = score("इसे हम 'destructive interference' कहते हैं।",
                    "इसे हम डिस्ट्रक्टिव इंटरफेरेंस कहते हैं।", language="hinglish")
        self.assertEqual(row["status"], "PASS")
        # A different English word in Latin stays REVIEW (no fuzzy matching).
        row = score("इसे हम 'destructive interference' कहते हैं।",
                    "इसे हम डिस्ट्रक्टिव रेडिएशन कहते हैं।", language="hinglish")
        self.assertEqual(row["status"], "REVIEW")

    def test_hyphen_word_split_merge_both_directions(self):
        # Probe 51342331109: expected एक-दूसरे (hyphenated), observed split
        # एक दूसरे — hyphen-join on the expected side alone broke this, so
        # the equivalence is alignment-based and hyphen-explained only.
        row = score("दोनों लहरें आपस में टकराकर एक-दूसरे को खत्म कर देती हैं।",
                    "दोनों लहरें आपस में टकराकर एक दूसरे को खत्म कर देती हैं।",
                    language="hinglish")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["edits"], [])
        # The modal ने-split stays REVIEW (owned by the contextual infinitive
        # rule). Plain space redistribution with identical joined characters
        # is acoustically null and accepted since D19 (छू ले/छूले, run
        # 51399784683); see test_latin_word_boundary_redistribution_*.
        self.assertEqual(score("वह कल जाँचने आएगा।", "वह कल जांच ने आएगा।",
                               language="hindi")["status"], "REVIEW")
        self.assertEqual(score("वह जाता है।", "वह जाताहै।",
                               language="hindi")["status"], "PASS")

    def test_hindi_optional_nukta_lexeme_variants(self):
        # Hindi confirmatory probe 51355803046: decoder writes plain
        # spellings for ख़ास/ख़ाली/आज़ाद. Same lexemes; genuine contrasts
        # राज़/राज and क़मर/कमर stay REVIEW (guarded in contrast test).
        cases = [
            ("पैनल के अंदर सिलिकॉन की दो ख़ास परतें होती हैं।",
             "पैनल के अंदर सिलिकॉन की दो खास परतें होती हैं।"),
            ("नीचे वाली परत ख़ाली रहती है।", "नीचे वाली परत खाली रहती है।"),
            ("वो इलेक्ट्रिक फील्ड आज़ाद इलेक्ट्रॉन्स को धकेलती है।",
             "वो इलेक्ट्रिक फील्ड आजाद इलेक्ट्रॉन्स को धकेलती है।"),
        ]
        for expected, observed in cases:
            with self.subTest(expected=expected):
                self.assertEqual(score(expected, observed, language="hindi")["status"], "PASS")
        self.assertEqual(score("असली राज़ है।", "असली राज है।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("क़मर चमकता है।", "कमर चमकता है।", language="hindi")["status"], "REVIEW")

    def test_hindi_pahunch_nasal_mark_lexeme_variants(self):
        # पहुँचना/पहुंचना one lexeme, candrabindu/anusvara variants
        # (run 51359120276). The general mark fold (run 51433024011)
        # also legitimizes हँसता/हंसता; dropped/added nasal marks
        # elsewhere stay REVIEW.
        row = score("अब तापमान माइनस दो सौ तिहत्तर डिग्री सेल्सियस पर पहुँचता है।",
                    "अब तापमान माइनस दो सौ तिहत्तर डिग्री सेल्सियस पर पहुंचता है।", language="hindi")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(score("वह हँसता है।", "वह हंसता है।", language="hindi")["status"], "PASS")

    def test_karti_final_nasal_decoder_drop_is_attested_only(self):
        # Run 51395475581: phrase-final करतीं transcribed करती by both
        # decoders even focus-isolated. Only this exact form is attested;
        # other agreement/nasal contrasts stay REVIEW.
        for nasal in ("ँ", "ं"):
            expected = "लेकिन ये हर चीज़ को गरम नहीं करती" + nasal + "।"
            row = score(expected, "लेकिन ये हर चीज़ को गरम नहीं करती।", language="hinglish")
            self.assertEqual(row["status"], "PASS")
        self.assertEqual(score("वह गाना गाती है।", "वह गाना गातीं है।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("ये गाना गातीं हैं।", "ये गाना गाती हैं।", language="hindi")["status"], "REVIEW")

    def test_loanword_skeleton_fold_is_injective_over_seeded_vocabulary(self):
        # Invariant: every seeded canonical word folds to a distinct skeleton,
        # so skeleton equivalence can never collapse two curated loanwords.
        from src.narration_phrase_qa import (_HINDI_LEXICAL_SPELLINGS,
                                             _HINGLISH_SCRIPT_FORMS, _loanword_skeleton)
        canonicals = set()
        for form in (list(_HINGLISH_SCRIPT_FORMS.values()) + list(_HINDI_LEXICAL_SPELLINGS)
                     + list(_HINDI_LEXICAL_SPELLINGS.values())):
            canonicals.add(_HINDI_LEXICAL_SPELLINGS.get(form, form))
        seen = {}
        for word in canonicals:
            key = _loanword_skeleton(word)
            if key in seen and seen[key] != word:
                self.fail(f"skeleton collision: {seen[key]!r} and {word!r} both fold to {key!r}")
            seen[key] = word

    def test_run51532252427_shear_misdecode_stays_review(self):
        # Loanword शियर ("shear") heard as the common word शीर्ष ("top",
        # run 51532252427 [7]): a different-word decoder misdecode, like
        # मुड़ती/मूर्ति. No lexicon pair — passes only via bounded
        # secondary-ASR rescue when the independent recognizer is exact.
        self.assertEqual(score("यह शियर थिकनिंग कहलाता है।",
                               "यह शीर्ष थिकनिंग कहलाता है।", language="hindi")["status"], "REVIEW")

    def test_run51552898795_midair_drop_stays_review(self):
        # "mid-air" heard as "air" (run 51552898795 [1]): the decoder dropped
        # a content word; missing-word edits are never normalized away.
        self.assertEqual(score("It bends like magic in mid-air.",
                               "It bends like magic in air.", language="english")["status"], "REVIEW")
        self.assertEqual(score("It bends like magic in mid-air.",
                               "It bends like magic in mid-air.", language="english")["status"], "PASS")

    def test_run51533969360_ordinal_words_and_digits(self):
        # "twentieth" heard as digits "20th" (run 51533969360 [4]): ordinal
        # words and ordinal digits share one placeholder. Cardinal/ordinal
        # confusion (20 vs 21st) stays REVIEW.
        self.assertEqual(score("It enters its twentieth year in orbit.",
                               "It enters its 20th year in orbit.", language="english")["status"], "PASS")
        self.assertEqual(score("The first servicing mission arrived in December.",
                               "The 1st servicing mission arrived in December.", language="english")["status"], "PASS")
        self.assertEqual(score("It enters its twentieth year in orbit.",
                               "It enters its 21st year in orbit.", language="english")["status"], "REVIEW")
        self.assertEqual(score("It enters its twentieth year in orbit.",
                               "It enters its 20 year in orbit.", language="english")["status"], "REVIEW")

    def test_run51513875643_years_possessive_drop_designation_acronym(self):
        # Long-form English QA (run 51513875643): "nineteen ninety" heard as
        # digits 1990 ([1]); script possessive dropped by decoder ("NASA's"
        # heard "NASA", [12]); designation STS-31 parsed as negative ([0]);
        # acronym STS heard SS ([0]). Ordinary values/words stay REVIEW.
        self.assertEqual(score("Yet, in nineteen ninety, shortly after deployment, NASA discovered that the mirror was flawed.",
                               "Yet in 1990, shortly after deployment, NASA discovered that the mirror was flawed.", language="english")["status"], "PASS")
        self.assertEqual(score("The mission in twenty twenty four changed the plan.",
                               "The mission in 2024 changed the plan.", language="english")["status"], "PASS")
        self.assertEqual(score("One hundred nine people attended.",
                               "109 people attended.", language="english")["status"], "PASS")
        self.assertEqual(score("In nineteen ninety the telescope launched.",
                               "In 1991 the telescope launched.", language="english")["status"], "REVIEW")
        self.assertEqual(score("NASA's mirror had a flaw.",
                               "NASA mirror had a flaw.", language="english")["status"], "PASS")
        self.assertEqual(score("The telescope was launched into low Earth orbit in 1990 on mission STS-31.",
                               "The telescope was launched into low-Earth orbit in 1990 on mission SS-31.", language="english")["status"], "PASS")
        self.assertEqual(score("The engine failed loudly.", "The engne failed loudly.", language="english")["status"], "REVIEW")
        self.assertEqual(score("Temperature fell to minus thirty one degrees.",
                               "Temperature fell to -31 degrees.", language="english")["status"], "PASS")

    def test_run51533965482_systematic_us_spelling_folds(self):
        # fibres heard fibers inside a Hindi build (run 51533965482 [3]):
        # systematic -re/-res and doubled-l folds, applied in every
        # language. rise/prize are different words and stay REVIEW.
        self.assertEqual(score("These are called optical fibres.",
                               "These are called optical fibers.", language="hindi")["status"], "PASS")
        self.assertEqual(score("These are called optical fibres.",
                               "These are called optical fibers.", language="english")["status"], "PASS")
        self.assertEqual(score("The centre of the ring is empty.",
                               "The center of the ring is empty.", language="english")["status"], "PASS")
        self.assertEqual(score("Travelling waves carry energy.",
                               "Traveling waves carry energy.", language="english")["status"], "PASS")
        self.assertEqual(score("The water stores heat well.",
                               "The water stores heat well.", language="english")["status"], "PASS")
        self.assertEqual(score("Prices will rise soon.", "Prices will prize soon.", language="english")["status"], "REVIEW")

    def test_run51529881124_british_spellings_and_murti_guard(self):
        # Travelling/kilometres heard Traveling/kilometers (run 51529881124
        # [15]): same-lexeme spelling normalization. मुड़ती ("bends") heard
        # मूर्ति ("statue") is a different-word misdecode ([6]) — no pair;
        # it passes only via the bounded secondary-ASR rescue, else REVIEW.
        self.assertEqual(score("Travelling at nearly three lakh kilometres per second.",
                               "Traveling at nearly three lakh kilometers per second.", language="english")["status"], "PASS")
        self.assertEqual(score("रोशनी मुड़ती कैसे है?", "रोशनी मूर्ति कैसे है?", language="hindi")["status"], "REVIEW")

    def test_run51566680093_contraction_expansion(self):
        # "You're" heard "You are" twice (run 51566680093 [19]): the 're
        # clitic after a pronoun folds to "are" on both sides. Other
        # contractions are not folded until attested.
        self.assertEqual(score("You’re not just heating food, you’re vibrating water molecules.",
                               "You are not just heating food. You are vibrating water molecules.", language="hindi")["status"], "PASS")
        self.assertEqual(score("You’re not just heating food, you’re vibrating water molecules.",
                               "You are not just heating food. You are vibrating water molecules.", language="english")["status"], "PASS")
        self.assertEqual(score("They're ready now.", "They are ready now.", language="english")["status"], "PASS")
        self.assertEqual(score("We've seen this before.", "We have seen this before.", language="english")["status"], "REVIEW")

    def test_run51569177225_triangle_translation_and_beam_guard(self):
        # ट्रायंगल heard त्रिकोण (run 51569177225 [0]/[7]): decoder translates
        # the loanword to its exact Hindi equivalent — paired. बीम ("beam")
        # heard बीन ("bean") is a different word ([11]) — declined, REVIEW.
        self.assertEqual(score("किसी भी बड़े ब्रिज को अगर आप ध्यान से देखें, तो हर तरफ ट्रायंगल दिखेंगे।",
                               "किसी भी बड़े ब्रिज को अगर आप ध्यान से देखें, तो हर तरफ त्रिकोण दिखेंगे।", language="hindi")["status"], "PASS")
        self.assertEqual(score("लेकिन तीन छड़ों का ट्रायंगल अपनी शेप कभी नहीं बदलता।",
                               "लेकिन तीन छड़ों का त्रिकोण अपनी शेप कभी नहीं बदलता।", language="hindi")["status"], "PASS")
        self.assertEqual(score("ऊपर के बीम दबते हैं, और नीचे के बीम खिंचते हैं।",
                               "ऊपर के बीन दबते हैं, और नीचे के बीन खिंचते हैं।", language="hindi")["status"], "REVIEW")

    def test_run51564121223_asammit_geminate_and_plural(self):
        # असममित heard असमित and पनडुब्बियां inflected (run 51564121223
        # [10]/[16]). Compound-prefix drops ("low-pressure" heard
        # "pressure", [3]) stay REVIEW like mid-air (D39 guard).
        self.assertEqual(score("असममित दबाव के कारण बुलबुले के आर-पार पानी का एक तीर निकलता है।",
                               "असमित दबाव के कारण बुलबुले के आरपार पानी का एक तीर निकलता है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("पनडुब्बियां सोनार पर पकड़ी जाती हैं।",
                               "पंडुब्बियां सोनार पर पकड़ी जाती हैं।", language="hindi")["status"], "PASS")
        self.assertEqual(score("It creates an intense low-pressure zone.",
                               "It creates an intense pressure zone.", language="english")["status"], "REVIEW")

    def test_run51560665411_khatm_and_pandubbi(self):
        # ख़त्म heard खत्म and पनडुब्बी heard पंडुब्बी (run 51560665411
        # [4]/[14]): optional-nukta lexeme and nasal-placement variants.
        self.assertEqual(score("लेकिन जैसे ही ये वेव्स पानी से टकराती हैं, वे कुछ ही सेंटीमीटर में ख़त्म हो जाती हैं।",
                               "लेकिन जैसे ही ये वेव्स पानी से टकराती हैं, वे कुछ ही सेंटीमीटर में खत्म हो जाती हैं।", language="hindi")["status"], "PASS")
        self.assertEqual(score("जब सोनार एक तेज़ पल्स छोड़ता है, तो वह पनडुब्बी से टकराकर वापस लौटती है।",
                               "जब सोनार एक तेज पल्स छोड़ता है, तो वह पंडुब्बी से टकराकर वापस लौटती है।", language="hindi")["status"], "PASS")

    def test_run51554725538_pedal_nukta(self):
        # पेड़ल heard पेडल (run 51554725538 [8]): loanword nukta drop, seeded
        # only. Native पेड़ ("tree") vs पेड stays REVIEW.
        self.assertEqual(score("पेड़ल दबाते ही छोटा पिस्टन उस फ्लूइड पर प्रेशर बनाता है।",
                               "पेडल दबाते ही छोटा पिस्टन उस फ्लुइड पर प्रेशर बनाता है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("पेड़ के नीचे बैठो।", "पेड के नीचे बैठो।", language="hindi")["status"], "REVIEW")

    def test_run51547878713_lagti_nasal_and_jet_guard(self):
        # लगती heard लगतीं (run 51547878713 [8]): exact-form pair mirroring
        # करतीं. जेट ("jet") heard जेठ (month name) is a different-word
        # misdecode ([0]) — declined, stays REVIEW (bounded rescue only).
        self.assertEqual(score("अब ये हवा की तरंगें आगे नहीं भाग पातीं और एक जगह जमने लगती हैं।",
                               "अब ये हवा की तरंगें आगे नहीं भाग पातीं और एक जगह जमने लगतीं हैं।", language="hindi")["status"], "PASS")
        self.assertEqual(score("वह जाती है।", "वह जातीं है।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("जब एक लड़ाकू जेट हवा को चीरते हुए निकलता है, तो धमाका क्यों होता है?",
                               "जब एक लड़ाकू जेठ हवा को चीरते हुए निकलता है, तो धमाका क्यों होता है?", language="hindi")["status"], "REVIEW")

    def test_run51541757479_loanword_nukta_and_short_i(self):
        # फ़्रीक्वेंसी/पॉज़िटिव heard without nukta and मॉलिक्यूल्स with े for
        # ि (run 51541757479 [4]/[8]): seeded-loanword respellings only.
        # Native ि/े contrasts (दिन/देन) are unseeded and stay REVIEW.
        self.assertEqual(score("ओवन का मैग्नेट्रॉन बहुत ही हाई फ़्रीक्वेंसी रेडियो वेव्स पैदा करता है।",
                               "ओवन का मैग्नेट्रॉन बहुत ही हाई फ्रीक्वेंसी रेडियो वेव्स पैदा करता है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("इन मॉलिक्यूल्स में एक सिरा पॉज़िटिव और दूसरा सिरा नेगेटिव होता है।",
                               "इन मॉलेक्यूल्स में एक सिरा पॉजिटिव और दूसरा सिरा नेगेटिव होता है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("दिन भर काम किया।", "देन भर काम किया।", language="hindi")["status"], "REVIEW")

    def test_run51527499806_possessive_clitic_and_roz_nukta(self):
        # Decoder inserts possessive 's ("Earth rotation" heard "Earth's
        # rotation", run 51527499806 [3]/[5]); script-side possessives and
        # other word changes stay aligned/REVIEW. रोज़ heard रोज ([4]).
        self.assertEqual(score("The Earth rotation was once our ultimate clock.",
                               "The Earth's rotation was once our ultimate clock.", language="english")["status"], "PASS")
        self.assertEqual(score("But our planet rotation is actually slowing down.",
                               "But our planet's rotation is actually slowing down.", language="english")["status"], "PASS")
        self.assertEqual(score("The Earth's rotation is slowing down.",
                               "The Earth's rotation is slowing down.", language="english")["status"], "PASS")
        self.assertEqual(score("The Earth rotation is slowing down.",
                               "The Earth's rotations are slowing down.", language="english")["status"], "REVIEW")
        self.assertEqual(score("लेकिन हमारी धरती रोज़ थोड़ी सुस्त हो जाती है।",
                               "लेकिन हमारी धरती रोज थोड़ी सुस्त हो जाती है।", language="hindi")["status"], "PASS")

    def test_run51525148242_number53_spelling_variants(self):
        # 53 spelled त्रेपन in script, heard त्रयपन (run 51525148242 [7]);
        # dictionary form is तिरपन. All spellings are the same number word;
        # a different value (54) stays REVIEW.
        exp = "यह संख्या नौ अरब उन्नीस करोड़ छियासी लाख त्रेपन हजार सात सौ सत्तर है।"
        obs = "यह संख्या नौ अरब उन्नीस करोड़ छियासी लाख त्रयपन हजार सात सौ सत्तर है।"
        self.assertEqual(score(exp, obs, language="hindi")["status"], "PASS")
        self.assertEqual(score("त्रेपन लोग आए।", "तिरपन लोग आए।", language="hindi")["status"], "PASS")
        self.assertEqual(score(exp, exp.replace("त्रेपन", "चौवन"))["status"], "REVIEW")

    def test_run51522030837_passive_kaha_nasalization(self):
        # "कहा जाता है" heard "कहाँ जाता है" (run 51522030837 [14]): directional,
        # idiom-bound equivalence. Script कहाँ and non-idiom कहा stay REVIEW.
        self.assertEqual(score("कहा जाता है।", "कहाँ जाता है?", language="hindi")["status"], "PASS")
        self.assertEqual(score("इस घटना को इतिहास में कहा जाता है।",
                               "इस घटना को इतिहास में कहाँ जाता है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("यह बात कही जाती है।", "यह बात कहीं जाती है।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("उसने कहा कल।", "उसने कहां कल।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("कहाँ जाता है पैसा?", "कहा जाता है पैसा?", language="hindi")["status"], "REVIEW")

    def test_run51511645848_magnet_conjunct_and_comma_digits(self):
        # मैगनेट heard मैग्नेट (conjunct halant insertion, run 51511645848);
        # "17,000" heard with grouping comma is one number (run
        # 51496880318, long-form unresolved [5]). Wrong values stay REVIEW.
        self.assertEqual(score("इस कॉइल को एक परमानेंट मैगनेट के बीच में रखा जाता है।",
                               "इस कोइल को एक परमानेंट मैग्नेट के बीच में रखा जाता है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("moving at seventeen thousand miles per hour",
                               "moving at 17,000 miles per hour", language="english")["status"], "PASS")
        self.assertEqual(score("moving at seventeen thousand miles per hour",
                               "moving at 18,000 miles per hour", language="english")["status"], "REVIEW")
        self.assertEqual(score("यह 17,000 मील प्रति घंटा है।",
                               "यह सत्रह हज़ार मील प्रति घंटा है।", language="hindi")["status"], "PASS")

    def test_spoken_percentage_aligns_with_authored_sign(self):
        # Batch B2 spoken forms: authored "12%" is voiced "twelve percent".
        # The canonical stream carries the percent word on both sides; a
        # different value or a dropped percent word still fails closed.
        self.assertEqual(score("Growth was 12% this year.",
                               "Growth was twelve percent this year.",
                               language="english")["status"], "PASS")
        self.assertEqual(score("Growth was 12% this year.",
                               "Growth was 12 percent this year.",
                               language="english")["status"], "PASS")
        self.assertEqual(score("Growth was 10.25% of exports.",
                               "Growth was ten point two five percent of exports.",
                               language="english")["status"], "PASS")
        self.assertEqual(score("Growth was 12% this year.",
                               "Growth was 13 percent this year.",
                               language="english")["status"], "REVIEW")
        self.assertEqual(score("Growth was 12% this year.",
                               "Growth was twelve this year.",
                               language="english")["status"], "REVIEW")

    def test_run51757557640_japan_loanword_respellings(self):
        # Japan-build loanwords (run 51757557640, check-run 160004827467,
        # unresolved [4,6,8]): the decoder respells English loanwords to its
        # conventional Devanagari. Exact-lexeme pairs only; native
        # retroflex/dental contrasts (टोल/तोल) stay REVIEW.
        self.assertEqual(score("लेकिन फिर उन्होंने एक अनोखी फिलॉसफी अपनाई जिसे कइज़ेन कहा गया।",
                               "लेकिन फिर उन्होंने एक अनोखी फिलासफी अपनाई जिसे कैजेन कहा गया।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("फैक्ट्री में अगर एक छोटा सा डिफ़ेक्ट भी दिखता, तो असेंबली लाइन तुरंत रुक जाती थी।",
                               "फैक्ट्री में अगर एक छोटा सा डिफेक्ट भी दिखता, तो असेंबली लाइन तुरंत रुक जाती थी।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("टोयोटा ने इन्वेंट्री और वेस्ट को खत्म करने के लिए नया सिस्टम बनाया।",
                               "तोयोटा ने इन्वेंट्री और वेस्ट को खत्म करने के लिए नया सिस्टम बनाया।",
                               language="hindi")["status"], "PASS")
        # Native retroflex/dental lexical contrast is never folded.
        self.assertEqual(score("टोल मिला।", "तोल मिला।", language="hindi")["status"], "REVIEW")

    def test_run51761077898_designs_quality_and_year_words(self):
        # Second Japan dispatch (run 51761077898, unresolved [8,16]): nukta
        # drop in "designs", "quality" respelling, and the Hindi year-words
        # construction "उन्नीस सौ अस्सी" heard as digits "1980" (one
        # placeholder both sides). A different year still fails closed.
        self.assertEqual(score("जापानी इंजीनियरों ने वेस्टर्न डिज़ाइन्स को गहराई से समझा।",
                               "जापानी इंजीनियरों ने वेस्टर्न डिजाइन्स को गहराई से समझा।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("उन्नीस सौ अस्सी तक, 'मेड इन जापान' का मतलब बेहतरीन क्वॉलिटी बन गया।",
                               "1980 तक मेड इन जापान का मतलब बेहतरीन क्वालिटी बन गया।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("उन्नीस सौ अस्सी तक, 'मेड इन जापान' का मतलब बेहतरीन क्वॉलिटी बन गया।",
                               "1990 तक मेड इन जापान का मतलब बेहतरीन क्वालिटी बन गया।",
                               language="hindi")["status"], "REVIEW")

    def test_run51774232892_scheduled_main_nukta_nasal(self):
        # Scheduled main build 51774232892 (unresolved [2,8,16]): the same
        # systematic decoder classes on a fresh daily topic — optional-nukta
        # plain spellings (raftaar, resonance) and one anusvara drop
        # (jhonkon). A distinct-lexeme contrast stays REVIEW.
        self.assertEqual(score("हवा की रफ़्तार बहुत ज़्यादा नहीं थी।",
                               "हवा की रफ्तार बहुत ज़्यादा नहीं थी।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("हवा की झोंकों ने ब्रिज की फ्रीक्वेंसी के साथ तालमेल बिठा लिया।",
                               "हवा की झोकों ने ब्रिज की फ्रीक्वेंसी के साथ तालमेल बिठा लिया।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("आज इंजीनियर्स हर पुल को रेज़ोनेंस से बचाने के लिए टेस्ट करते हैं।",
                               "आज इंजीनियर्स हर पुल को रेजोनेंस से बचाने के लिए टेस्ट करते हैं।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("सच्चा राज़ खुला।", "सच्चा राज खुला।", language="hindi")["status"], "REVIEW")

    def test_run51767288482_giant_glide_respelling(self):
        # Fourth Japan dispatch (run 51767288482, unresolved [0]): "giant"
        # जायंट heard जाइंट; the year construction उन्नीस सौ पैंतालीस heard
        # 1945 aligned already (one num1945 placeholder both sides).
        self.assertEqual(score("उन्नीस सौ पैंतालीस में पूरी तरह तबाह हो चुका देश, सिर्फ चार दशकों में ग्लोबल जायंट कैसे बन गया?",
                               "1945 में पूरी तरह तबाह हो चुका देश, सिर्फ चार दशकों में ग्लोबल जाइंट कैसे बन गया?",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("उन्नीस सौ पैंतालीस में पूरी तरह तबाह हो चुका देश, सिर्फ चार दशकों में ग्लोबल जायंट कैसे बन गया?",
                               "1955 में पूरी तरह तबाह हो चुका देश, सिर्फ चार दशकों में ग्लोबल जाइंट कैसे बन गया?",
                               language="hindi")["status"], "REVIEW")

    def test_run51764554734_optional_nukta_lexemes(self):
        # Third Japan dispatch (run 51764554734, unresolved [2,6,8]): the
        # qualified voice keeps the diacritic, the decoder writes the plain
        # spelling of the same optional-nukta lexeme. Distinct-lexeme pairs
        # (राज़/राज, क़मर/कमर) stay REVIEW.
        self.assertEqual(score("उनके पास न कोयला था, न लोहा, सिर्फ़ राख और बिखरे हुए कारख़ाने बचे थे।",
                               "उनके पास न कोयला था न लोहा, सिर्फ राख और बिखरे हुए कारखाने बचे थे।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("हर रोज़ हर मशीन पर एक छोटा सा वैज्ञानिक सुधार, जिसे कायज़न कहा गया।",
                               "हर रोज़ हर मशीन पर एक छोटा सा वैज्ञानिक सुधार, जिसे कायजन कहा गया,",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("टोयोटा ने गोदामों में बेकार पड़े फालतू सामान की बर्बादी को पूरी तरह ख़त्म किया।",
                               "तोयोटा ने गोदामों में बेकार पड़े फालतू सामान की बर्बादी को पूरी तरह खत्म किया।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("असली राज़ है।", "असली राज है।", language="hindi")["status"], "REVIEW")

    def test_run51569346868_panchhi_decoder_respelling(self):
        # पंछी heard पंची (scheduled build 51569346868, check-run
        # 159391277423: unresolved [0,6,10,12,14,19], substitution
        # पंछी->पंची in samples [0]/[6]/[10]). One lexeme ("bird") whose
        # plain respelling the decoder writes systematically; exact form
        # only. A global aspiration fold stays forbidden because aspiration
        # contrasts elsewhere (चाल/छाल) are distinct lexemes, and a
        # translation of the word stays REVIEW.
        self.assertEqual(score("कभी सोचा है पंछी हाई वोल्टेज तारों पर बिना झटके के कैसे बैठते हैं?",
                               "कभी सोचा है पंची हाई वोल्टेज तारों पर बिना झटके के कैसे बैठते हैं?",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("जब पंछी एक तार पर होता है, उसके दोनों पैर समान वोल्टेज पर होते हैं।",
                               "जब पंची एक तार पर होता है, उसके दोनों पैर समान वोल्टेज पर होते हैं।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("मेटल वायर पंछी के शरीर से बिजली का बहुत बेहतर कंडक्टर है।",
                               "मेटल वायर पंची के शरीर से बिजली का बहुत बेहतर कंडक्टर है।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("यह चाल नई है।", "यह छाल नई है।", language="hindi")["status"], "REVIEW")

    def test_run51505754545_cylinder_loanword_vowel(self):
        # सिलिंडरों heard सिलेंडरों (run 51505754545): loanword "cylinder"
        # vowel alternation िं->ें. Native िं/ें contrasts outside the seeded
        # loanword vocabulary stay REVIEW.
        self.assertEqual(score("कल्पना कीजिए दो अलग आकार के सिलिंडरों की।",
                               "कल्पना कीजिए दो अलग आकार के सिलेंडरों की।", language="hindi")["status"], "PASS")
        self.assertEqual(score("सिलिंडर में गैस भरी है।",
                               "सिलेंडर में गैस भरी है।", language="hindi")["status"], "PASS")
        self.assertEqual(score("सिलिंडर में गैस भरी है।",
                               "बेलन में गैस भरी है।", language="hindi")["status"], "REVIEW")

    def test_run51496876459_english_decimal_inside_hindi_phrase(self):
        # A whole English sentence inside a Hindi build: expected number
        # words, decoder heard digits "2.45" (run 51496876459, unresolved
        # [1] under language=hindi). Hindi mode must canonicalize English
        # number words too; genuine number mismatches stay REVIEW.
        exp = "Why does it use two point four five gigahertz?"
        obs = "Why does it use 2.45 gigahertz?"
        self.assertEqual(score(exp, obs, language="hindi")["status"], "PASS")
        self.assertEqual(score(exp, "Why does it use 2.46 gigahertz?", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("यह दो दशमलव चार पाँच गीगाहर्ट्ज़ है।",
                               "यह दो दशमलव चार पाँच गीगाहर्ट्ज़ है।", language="hindi")["status"], "PASS")

    def test_number_words_and_digits_are_the_same_spoken_number(self):
        cases = [
            ("तापमान माइनस बीस डिग्री है।", "तापमान -20 डिग्री है।", "hindi"),
            ("दो दशमलव चार पाँच गीगाहर्ट्ज़ पर काम करता है।",
             "2.45 गीगाहर्ट्स पर काम करता है।", "hindi"),
            ("यह घटना दो हज़ार चौबीस में हुई।", "यह घटना 2024 में हुई।", "hindi"),
            ("Apollo landed in two thousand twenty four.",
             "Apollo landed in 2024.", "english"),
            ("माइक्रोवेव दो दशमलव चार पाँच पर चलता है।",
             "माइक्रोवेव 2.45 पर चलता है।", "hinglish"),
        ]
        for expected, observed, language in cases:
            with self.subTest(expected=expected, observed=observed):
                self.assertEqual(score(expected, observed, language=language)["status"], "PASS")
        wrong = score("तापमान माइनस बीस डिग्री है।", "तापमान -30 डिग्री है।", language="hindi")
        self.assertEqual(wrong["status"], "REVIEW")
        wrong_words = score("घटना दो हज़ार चौबीस में हुई।", "घटना दो हज़ार पच्चीस में हुई।",
                            language="hindi")
        self.assertEqual(wrong_words["status"], "REVIEW")

    def test_same_inflection_spelling_never_collapses_nasal_contrast(self):
        for reference, variants in (("जाएँ",("जाएं","जायें")),("आएँ",("आएं","आयें")),
                                    ("जाए",("जाये",)),("आए",("आये",)),("समझाएँ",("समझाएं","समझायें")),("सीमाएँ",("सीमाएं","सीमायें")),("जाँचें",("जांचें",))):
            for observed in variants:
                with self.subTest(reference=reference,observed=observed):
                    row=score(reference,observed,language="hindi")
                    self.assertEqual(row["status"],"PASS")
                    self.assertEqual(row["observed_transcript"],observed)
                    self.assertEqual(row["edits"],[])
        for singular,plural in (("जाए","जाएं"),("जाये","जायें"),("आए","आएं"),
                                 ("आये","आयें"),("सके","सकें"),("ऊर्जा","उर्जा"),("कुल","कूल"),("समझाए","समझाएं"),("तरंगे","तरंगें"),("जाँचने","जांच ने")):
            self.assertEqual(score(singular,plural,language="hindi")["status"],"REVIEW")
            self.assertEqual(score(plural,singular,language="hindi")["status"],"REVIEW")

    def test_exact_cross_script_hinglish_terms_preserve_raw_evidence(self):
        expected = "light और air को समझें।"
        observed = "लाइट और एयर को समझें।"
        report = score(expected, observed, language="hinglish")
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["word_error_rate"], 0)
        self.assertEqual(report["expected_transcript"], expected)
        self.assertEqual(report["observed_transcript"], observed)
        self.assertEqual(report["lexical_script_equivalences"], [
            {"reference_index": 0, "observed_index": 0, "expected": "light", "observed": "लाइट"},
            {"reference_index": 2, "observed_index": 2, "expected": "air", "observed": "एयर"}])
        self.assertFalse(report["phonetic_accuracy_verified"])
        for wrong in ("लाइट्स और एयर को समझें।", "लाइट और एर को समझें।",
                      "लाइट और एयर को समझे।", "लाइट और को समझें।",
                      "लाइट और एयर और एयर को समझें।"):
            with self.subTest(wrong=wrong):
                self.assertEqual(score(expected, wrong, language="hinglish")["status"], "REVIEW")
        for lang in ("hindi", "english"):
            self.assertEqual(score(expected, observed, language=lang)["status"], "REVIEW")
        self.assertEqual(score("light moves", "लाइट moves", language="hinglish")["status"], "REVIEW")
        self.assertEqual(score("लाइट को समझें", "light को समझें", language="hinglish")["status"], "REVIEW")

    def test_real_hinglish_loanwords_retain_identity_and_plural(self):
        cases = (
            ("stars पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।",
             "स्टार्स पर चर्चा करते समय ज्ञात जानकारी और आगे जांचने योग्य प्रश्नों को अलग रखना चाहिए।"),
            ("materials पर प्रस्तुति में उदाहरण और सहायक विवरण जोड़ने से पहले मुख्य विचार को स्पष्ट करें।",
             "मटेरियल्स पर प्रस्तुति में उदाहरण और सहायक विवरण जोड़ने से पहले मुख्य विचार को स्पष्ट करें।"),
            ("एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप waves का वर्णन कैसे करेंगे।",
             "एक पल रुककर सोचिए कि कठिन तकनीकी शब्दों के बिना आप वेव्स का वर्णन कैसे करेंगे?"),
        )
        for expected, observed in cases:
            qa = score(expected, observed, language="hinglish")
            self.assertEqual(qa["status"], "PASS")
            self.assertEqual(qa["observed_transcript"], observed)
            self.assertEqual(qa["edits"], [])
        for en, hi, wrong in (("electricity", "इलेक्ट्रिसिटी", "विद्युत"),
                              ("stars", "स्टार्स", "स्टार्ट्स"),
                              ("materials", "मटेरियल्स", "मटेरियल"),
                              ("measurement", "मेजरमेंट", "मापन"),
                              ("measurement", "मेजरमेंट", "मेजरमेंट्स"),
                              ("waves", "वेव्स", "वेव")):
            self.assertEqual(score(en+" पर चर्चा करें।", hi+" पर चर्चा करें।", language="hinglish")["status"], "PASS")
            self.assertEqual(score(en+" पर चर्चा करें।", wrong+" पर चर्चा करें।", language="hinglish")["status"], "REVIEW")
        self.assertEqual(score("यह जाँचना है।", "ये जांचना है।", language="hinglish")["status"], "REVIEW")
        self.assertEqual(score("the sky को समझें।", "दिस्काई को समझें।", language="hinglish")["status"], "REVIEW")
        expected, observed = cases[0]
        self.assertEqual(score(expected, observed.replace("जांचने", "जांच ने"), language="hinglish")["status"], "PASS")
        self.assertEqual(score(expected, observed.replace("स्टार्स", "स्टार्ट्स"), language="hinglish")["status"], "REVIEW")

    def test_archived_hinglish_spelling_is_not_a_pronunciation_override(self):
        expected = "light को समझने के लिए पहले ध्यान से निरीक्षण करें और अपने अनुभव को स्पष्ट शब्दों में लिखें।"
        observed = "लाइट को समझने के लिए पहले ध्यान से निरिक्षन करें और अपने अनुभव को स्पष्ट शब्दों में लिखें।"
        report = score(expected, observed, language="hinglish")
        self.assertEqual(report["status"], "REVIEW")
        self.assertEqual(report["edits"], [{"kind": "substitution", "reference_index": 8,
                                         "expected": "निरीक्षण", "observed": "निरिक्षन"}])
        self.assertEqual(len(report["lexical_script_equivalences"]), 1)

    def test_missing_extra_and_incorrect(self):
        self.assertEqual(score("light moves fast", "light fast")["missing_words"], 1)
        self.assertEqual(score("light moves", "light moves fast")["extra_words"], 1)
        self.assertEqual(score("light moves", "light stops")["incorrect_words"], 1)
        self.assertEqual(score("light moves", "light stops")["lexical_score"], 50)

    def test_attested_hindi_spelling_preserves_lexical_meaning(self):
        for language in ("hindi","hinglish"):
            for expected, observed in (("साफ","साफ़"),("साफ़","साफ"),("साफ","साफ़"),("ऊष्मा","उष्मा"),("उष्मा","ऊष्मा")):
                row=score(expected,observed,language=language)
                self.assertEqual(row["status"],"PASS")
                self.assertEqual(row["edits"],[])
                self.assertEqual(row["expected_transcript"],expected)
                self.assertEqual(row["observed_transcript"],observed)
                self.assertTrue(row["lexical_spelling_equivalences"])
                self.assertFalse(row["phonetic_accuracy_verified"])
        # Never strip nukta generally, collapse inflections, or remove vowel
        # length or nasalization in the name of stabilizing ASR.
        for a,b in (("फन","फ़न"),("सके","सकें"),("विवरण","विवर्ण"),
                    ("कुल","कूल"),("गति","गती"),("बंद","बाद")):
            with self.subTest(a=a,b=b):
                self.assertEqual(score(a,b,language="hindi")["status"],"REVIEW")
        self.assertEqual(score("साफ","साफ़",language="english")["status"],"REVIEW")

    def test_archived_heat_spelling_is_lexical_only(self):
        # Actual raw independent Qwen transcript, job 156535306707: five
        # new recordings all contained the dictionary-attested spelling.
        expected = "ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।"
        observed = "उष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।"
        row = score(expected, observed, language="hindi")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["word_error_rate"], 0)
        self.assertEqual(row["observed_transcript"], observed)
        self.assertEqual(row["lexical_spelling_equivalences"], [
            {"side": "observed", "token_index": 0, "original": "उष्मा", "canonical": "ऊष्मा"}])
        self.assertFalse(row["phonetic_accuracy_verified"])
        # Still reject an additional changed word or nasal inflection.
        for wrong in (observed.replace("सके", "सकें"), observed.replace("उष्मा", "उषा"),
                      observed.replace("विवरण", "विचार")):
            self.assertEqual(score(expected, wrong, language="hindi")["status"], "REVIEW")

    def test_archived_infinitive_spellings_preserve_lexeme_not_real_substitutions(self):
        expected="चुंबकों की विचारपूर्ण समीक्षा में यह जाँचना शामिल है कि हमने प्रमाण की सही व्याख्या की है या नहीं।"
        observed=expected.replace("जाँचना","जांचना")
        row=score(expected,observed,language="hindi")
        self.assertEqual(row["status"],"PASS")
        self.assertEqual(row["observed_transcript"],observed)
        self.assertEqual(row["word_error_rate"],0)
        self.assertFalse(row["phonetic_accuracy_verified"])
        # Real failed programme words remain mandatory, never accepted as
        # spelling variants or rewritten to match the expected transcript.
        for a,b in (("विद्युत","विद्यत"),("ध्वनि","द्वानी"),
                    ("तार्किक","तार के"),("तरंगें","तरंगे"),("जाँचना","जानना")):
            self.assertEqual(score("यह "+a+" है।","यह "+b+" है।",language="hindi")["status"],"REVIEW")

    def test_archived_infinitive_word_boundary_is_not_a_spoken_word_error(self):
        expected = "पौधे पर चर्चा करते समय ज्ञात जानकारी और आगे जाँचने योग्य प्रश्नों को अलग रखना चाहिए।"
        observed = expected.replace("जाँचने", "जांच ने")
        result = score(expected, observed, language="hindi")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["word_error_rate"], 0)
        self.assertEqual(result["observed_transcript"], observed)
        self.assertEqual(result["expected_transcript"], expected)
        self.assertEqual(result["observed_words"], result["expected_words"]+1)
        self.assertEqual(result["lexically_aligned_observed_words"],result["expected_words"])
        self.assertEqual(result["lexical_boundary_equivalences"], [{
            "reference_index":9, "observed_index":9, "expected":"जाँचने",
            "observed_tokens":["जांच","ने"], "canonical":"जाँचने",
            "policy":"hindi_oblique_infinitive_modal_v1",
        }])
        self.assertFalse(result["phonetic_accuracy_verified"])

    def test_infinitive_segmentation_is_contextual_never_blanket_joining(self):
        expected="आगे पढ़ने लायक पुस्तकें चुनना चाहिए।"
        observed="आगे पढ़ ने लायक पुस्तकें चुनना चाहिए।"
        self.assertEqual(score(expected,observed,language="hindi")["status"],"PASS")
        for wrong in (
            observed.replace("चुनना","खोजना"),
            observed.replace("पुस्तकें","पुस्तके"),
            observed.replace("पढ़ ने","पढ़। ने"),
            observed.replace("पढ़ ने","पढ़ ना"),
            observed.replace("पढ़ ने","पढ़ ने ने"),
            observed.replace("आगे","पीछे"),
        ):
            self.assertEqual(score(expected,wrong,language="hindi")["status"],"REVIEW")
        # The independent ergative particle must never be fused. Also
        # reject merging across punctuated clauses or without modal context.
        for left,right in (
            ("जाँचने योग्य प्रश्न मिले।","जांच ने योग्य प्रश्न मिले।"),
            ("आगे जाँचने योग्य प्रश्न चुने।","आगे जांच ने योग्य प्रश्न चुने।"),
            ("आगे जाँचने योग्य प्रश्न रखना चाहिए।","आगे जांच ने। योग्य प्रश्न रखना चाहिए।"),
            ("आगे जाँचने योग्य प्रश्न रखना चाहिए।","आगे जांच ने योग्य प्रश्न। रखना चाहिए।"),
            ("जाँचने रिपोर्ट बनाई।","जाँच ने रिपोर्ट बनाई।"),
            ("रामने योग्य प्रश्न चुने।","राम ने योग्य प्रश्न चुने।"),
        ):
            row=score(left,right,language="hindi")
            self.assertEqual(row["status"],"REVIEW")
            self.assertEqual(row["lexical_boundary_equivalences"],[])
        self.assertEqual(score(expected,observed,language="english")["status"],"REVIEW")
        self.assertEqual(score(expected,observed,language="hinglish")["status"],"REVIEW")

    def test_actual_failed_hindi_candidate_still_requires_repair(self):
        # Actual final rejected transcript from job 156246525402.
        expected="गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें। ऊष्मा के अवलोकनों का साफ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सके।"
        observed="गति का अध्ययन करते समय निष्कर्ष निकालने से पहले परिणामों की तुलना पुराने अवलोकनों से करें ऊष्मा के अवलोकनों का साफ़ विवरण रखें ताकि कोई दूसरा विद्यार्थी भी उनकी समीक्षा कर सकें"
        result=score(expected,observed,language="hindi")
        self.assertEqual(result["status"],"REVIEW")
        self.assertEqual(result["word_error_rate"],1/32)
        self.assertEqual(result["edits"],[{"kind":"substitution","reference_index":31,
                                         "expected":"सके","observed":"सकें"}])
        corrected=score(expected,observed.replace("सकें","सके"),language="hindi")
        self.assertEqual(corrected["status"],"PASS")
        self.assertFalse(corrected["phonetic_accuracy_verified"])

    def test_empty_recognition(self):
        result = score("प्रकाश चलता है", "")
        self.assertEqual(result["missing_words"], 3)
        self.assertEqual(result["status"], "REVIEW")

    def test_repeated_words_and_budget(self):
        self.assertEqual(score("one one two", "one two")["missing_words"], 1)
        for text in ("", "word "*401):
            with self.assertRaises(ValueError):
                score(text, "word")

    def test_inspection_identifies_phrase_and_never_certifies_mock(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp)/"phrase.wav"
            audio.write_bytes(b"fixture")
            phrases = [{"audio":str(audio),"expected":"light moves"},
                       {"audio":str(audio),"expected":"light stops"}]
            report = inspect_phrases(phrases, None, "english",
                recognizer=lambda _: "light moves",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})
            self.assertEqual(report["repair_candidates"], [1])
            self.assertEqual(report["word_error_rate"], .25)
            self.assertEqual(report["status"], "REVIEW")
            self.assertEqual(len(report["phrases"][0]["audio_sha256"]),64)
            self.assertFalse(report["production_certified"])
            self.assertEqual(inspect_phrases(phrases[:1], None, "english",
                recognizer=lambda _: "light moves",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})["status"], "REVIEW")

    def test_pinned_hinglish_qwen_uses_only_audio_not_reference(self):
        from src.narration_qwen_asr import QWEN_ID
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ",
                {"STUDIO_HINGLISH_ASR_ENGINE":"qwen3"}), patch(
                "src.narration_qwen_asr.transcribe", return_value=("लाइट को समझें।","Hindi")) as decode:
            audio=Path(tmp)/"a.wav"
            audio.write_bytes(b"fixture")
            report=inspect_phrases([{"audio":str(audio),"expected":"light को समझें।"}],tmp,"hinglish",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})
            self.assertEqual(report["engine"],"local_qwen3_asr")
            self.assertEqual(report["asr_model"],QWEN_ID)
            self.assertEqual(report["status"],"PASS")
            decode.assert_called_once_with(audio,Path(tmp))
            self.assertEqual(report["recognition_language_policy"],"unprompted_auto_language_v1")
            self.assertEqual(report["phrases"][0]["detected_language"],"Hindi")
            self.assertEqual(inspect_phrases([{"audio":str(audio),"expected":"light को समझे।"}],tmp,"hinglish",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})["status"],"REVIEW")
            self.assertEqual(inspect_phrases([{"audio":str(audio),"expected":"light को समझें।"}],tmp,"hinglish",
                recognizer=lambda _: "लाइट को समझें।",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})["status"],"REVIEW")

    def test_qwen_hindi_declares_language_not_expected_words(self):
        from src.narration_qwen_asr import QWEN_ID
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ",
                {"STUDIO_HINDI_ASR_ENGINE":"qwen3"}), patch(
                "src.narration_qwen_asr.transcribe",return_value=("जायें","Hindi")) as decode:
            audio=Path(tmp)/"a.wav"
            audio.write_bytes(b"fixture")
            report=inspect_phrases([{"audio":str(audio),"expected":"जाएँ"}],tmp,"hindi",
                probe=lambda _:{"has_audio":True,"duration_seconds":2})
            self.assertEqual(report["status"],"PASS")
            self.assertEqual(report["asr_model"],QWEN_ID)
            self.assertEqual(report["recognition_language_policy"],"unprompted_declared_hindi_v1")
            decode.assert_called_once_with(audio,Path(tmp),language="Hindi")
            self.assertEqual(inspect_phrases([{"audio":str(audio),"expected":"जाए"}],tmp,"hindi",
                probe=lambda _:{"has_audio":True,"duration_seconds":2})["status"],"REVIEW")

    def test_qwen_hindi_latin_span_declares_english_not_hindi(self):
        from src.narration_qwen_asr import QWEN_ID
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ",
                {"STUDIO_HINDI_ASR_ENGINE":"qwen3"}), patch(
                "src.narration_qwen_asr.transcribe",return_value=("telemetry data","English")) as decode:
            audio=Path(tmp)/"a.wav"
            audio.write_bytes(b"fixture")
            report=inspect_phrases([{"audio":str(audio),"expected":"telemetry data"}],tmp,"hindi",
                probe=lambda _:{"has_audio":True,"duration_seconds":2})
            self.assertEqual(report["status"],"PASS")
            self.assertEqual(report["asr_model"],QWEN_ID)
            self.assertEqual(report["recognition_language_policy"],"unprompted_phrase_script_v1")
            decode.assert_called_once_with(audio,Path(tmp),language="English")

    def test_qwen_hinglish_latin_span_declares_english(self):
        from src.narration_qwen_asr import QWEN_ID
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ",
                {"STUDIO_HINGLISH_ASR_ENGINE":"qwen3"}), patch(
                "src.narration_qwen_asr.transcribe",return_value=("car","English")) as decode:
            audio=Path(tmp)/"a.wav"
            audio.write_bytes(b"fixture")
            report=inspect_phrases([{"audio":str(audio),"expected":"car"}],tmp,"hinglish",
                probe=lambda _:{"has_audio":True,"duration_seconds":2})
            self.assertEqual(report["status"],"PASS")
            self.assertEqual(report["asr_model"],QWEN_ID)
            self.assertEqual(report["recognition_language_policy"],"unprompted_phrase_script_v1")
            decode.assert_called_once_with(audio,Path(tmp),language="English")

    def test_changed_audio_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp)/"phrase.wav"
            audio.write_bytes(b"original")
            def recognize(path):
                path.write_bytes(b"changed")
                return "light"
            with self.assertRaises(ValueError):
                inspect_phrases([{"audio":str(audio),"expected":"light"}],None,"english",
                    recognizer=recognize,probe=lambda _: {"has_audio":True,"duration_seconds":1})

    def test_reuse_local_model_but_recognize_every_phrase(self):
        _load_local_whisper.cache_clear()
        self.addCleanup(_load_local_whisper.cache_clear)
        model = Mock()
        model.transcribe.return_value = ([SimpleNamespace(text="light moves")], None)
        ctor = Mock(return_value=model)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                sys.modules, {"faster_whisper": SimpleNamespace(WhisperModel=ctor)}):
            source = Path(tmp)/"phrase.wav"
            source.write_bytes(b"fixture")
            phrase = [{"audio": str(source), "expected": "light moves"}]
            probe = lambda _: {"has_audio": True, "duration_seconds": 2}
            for _ in range(3):
                self.assertEqual(inspect_phrases(phrase, tmp, "english", probe=probe)["status"], "PASS")
            ctor.assert_called_once_with(str(Path(tmp).resolve()), device="cpu",
                                         compute_type="int8", local_files_only=True)
            self.assertEqual(model.transcribe.call_count, 3)

    def test_hinglish_routes_by_script_not_automatic_language_detection(self):
        from src.narration_phrase_qa import _recognition_language
        _load_local_whisper.cache_clear()
        self.addCleanup(_load_local_whisper.cache_clear)
        mock_model = Mock()
        mock_model.transcribe.side_effect = [
            ([SimpleNamespace(text="Light moves.")], None),
            ([SimpleNamespace(text="कल्पना करें।")], None),
            ([SimpleNamespace(text="लाइट को समझें।")], None),
            ([SimpleNamespace(text="सकें।")], None),
        ]
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules,
                {"faster_whisper": SimpleNamespace(WhisperModel=Mock(return_value=mock_model))}):
            audio=Path(tmp)/"phrase.wav"
            audio.write_bytes(b"fixture")
            texts=["Light moves.", "कल्पना करें।", "लाइट को समझें।", "सके।"]
            report=inspect_phrases([{"audio":str(audio),"expected":t} for t in texts],tmp,"hinglish",
                probe=lambda _: {"has_audio":True,"duration_seconds":2})
            self.assertEqual([c.kwargs["language"] for c in mock_model.transcribe.call_args_list],
                ["en","hi","hi","hi"])
            self.assertEqual([r["recognition_language"] for r in report["phrases"]],["en","hi","hi","hi"])
            self.assertEqual(report["repair_candidates"],[3])
            self.assertEqual(report["status"],"REVIEW")
            for c in mock_model.transcribe.call_args_list:
                self.assertEqual(set(c.kwargs),{"language","condition_on_previous_text","beam_size"})
            self.assertEqual(_recognition_language("air के पाठ में","hinglish"),"hi")
            self.assertEqual(_recognition_language("air moves","hinglish"),"en")


class LocalWordBoundaryReconciliationTests(unittest.TestCase):
    """Audit 01 / RC-5: a phantom boundary edit must not push a phrase out of
    the bounded secondary-recognizer rescue and block a correct build.

    Run 51935037411 phrase [6]: expected "इनमें" was heard as "इन में".
    word_boundary_v1 only fires when the ENTIRE phrase's canonical character
    streams match, so the one blocker in the same phrase (पॉज़िटिव) disabled it,
    and the traceback reported the decoder's re-segmentation as an *extra spoken
    word* on top of the single real difference. Three edits put the phrase past
    bounded_rescue's len(edits) <= 2 bound, so the independent recognizer was
    never consulted and a correct Hindi build failed.

    The boundary tests below isolate the rule from the lexical seed, using an
    unseeded variant (ज़रूरी) so the phrase still has a real edit to rescue.
    """

    EXPECTED = "इनके बीच का फासला कम करना ज़रूरी है वरना गड़बड़।"
    HEARD = "इन के बीच का फासला कम करना जरूरी है वरना गड़बड़।"

    def test_segmentation_artifacts_collapse_to_the_single_real_edit(self):
        row = score(self.EXPECTED, self.HEARD, language="hindi")
        self.assertEqual(len(row["edits"]), 1, row["edits"])
        self.assertEqual(row["edits"][0]["kind"], "substitution")
        self.assertEqual(row["edits"][0]["expected"], "ज़रूरी")
        self.assertEqual(row["edits"][0]["observed"], "जरूरी")
        # The phantom word must never be reported as extra spoken content.
        self.assertEqual(row["extra_words"], 0)
        self.assertEqual(row["missing_words"], 0)
        self.assertTrue(any(e["policy"] == "local_word_boundary_v2"
                            for e in row["lexical_boundary_equivalences"]))
        # Raw transcripts are retained, never rewritten.
        self.assertEqual(row["observed_transcript"], self.HEARD)

    def test_collapse_bring_the_phrase_inside_the_rescue_bound(self):
        from src.narration_secondary_asr import bounded_rescue
        row = score(self.EXPECTED, self.HEARD, language="hindi")
        self.assertLessEqual(len(row["edits"]), 2,
                             "a bounded disagreement must reach the independent recognizer")
        self.assertGreaterEqual(row["expected_words"], 5)
        blind = dict(row, status="PASS", word_error_rate=0.0, edits=[])
        self.assertEqual(bounded_rescue(row, blind), ("PASS", "bounded_secondary_rescue_v1"))

    def test_a_real_edit_still_blocks_without_secondary_confirmation(self):
        """Collapsing noise must not turn a genuine defect into a pass: the
        secondary has to agree, and a disagreeing secondary keeps REVIEW."""
        from src.narration_secondary_asr import bounded_rescue
        row = score(self.EXPECTED, self.HEARD, language="hindi")
        self.assertEqual(row["status"], "REVIEW")
        self.assertFalse(row["phonetic_accuracy_verified"])
        disagreeing = dict(row, status="REVIEW", word_error_rate=0.4,
                           edits=[{"kind": "missing", "reference_index": 0, "expected": "x"}])
        self.assertEqual(bounded_rescue(row, disagreeing),
                         ("REVIEW", "bounded_secondary_rescue_not_met"))

    def test_both_decoders_sharing_a_convention_gap_cannot_be_rescued(self):
        """Documented structural limit (run 51935037411): bounded_rescue demands
        the secondary transcribe the authored spelling verbatim, so a systematic
        nukta convention that both Hindi recognizers share is unrescuable and must
        be attested in the lexicon instead. This test pins that reasoning so the
        seeding is not mistaken for a redundant change."""
        from src.narration_secondary_asr import bounded_rescue
        exp = "गरम क़ॉफी पीने का समय अब आ गया है।"
        heard = "गरम कॉफी पीने का समय अब आ गया है।"
        row = score(exp, heard, language="hindi")
        # These two assertions pin the fixture's premise: क़ॉफी must stay
        # unattested in the lexicon, otherwise the phrase PASSes outright, no
        # rescue is consulted, and this test would prove nothing.
        self.assertEqual(row["status"], "REVIEW")
        self.assertEqual(len(row["edits"]), 1)
        # A second decoder hearing the same audio shares the convention, so it
        # reports the same single edit and can never be the "WER=0, no edits"
        # witness bounded_rescue requires.
        secondary = score(exp, heard, language="hindi")
        self.assertEqual(bounded_rescue(row, secondary),
                         ("REVIEW", "bounded_secondary_rescue_not_met"))
        # Only a decoder that spells the authored form can confirm; the same
        # phrase does rescue in that case, which is why the bound is the fix.
        blind = dict(row, status="PASS", word_error_rate=0.0, edits=[])
        self.assertEqual(bounded_rescue(row, blind),
                         ("PASS", "bounded_secondary_rescue_v1"))

    def test_ci_phrase_six_now_passes_without_needing_a_rescue(self):
        """End-to-end regression for run 51935037411 phrases [6], [8] and [16]:
        the nukta convention is attested and the boundary reconciled, so the
        primary gate clears them outright."""
        for expected, heard in (
            ("इनमें एक सिरा पॉज़िटिव और दूसरा सिरा नेगेटिव चार्ज रखता है।",
             "इन में एक सिरा पॉजिटिव और दूसरा सिरा नेगेटिव चार्ज रखता है।"),
            ("ओवन का मैग्नेट्रॉन तेज़ी से बदलता इलेक्ट्रिक फ़ील्ड पैदा करता है।",
             "ओवन का मैग्नेट्रॉन तेजी से बदलता इलेक्ट्रिक फील्ड पैदा करता है।"),
            ("अगर खाना बिल्कुल सूखा या बर्फ़ जैसा जमा हो तो वह तैर सकता है।",
             "अगर खाना बिल्कुल सूखा या बर्फ जैसा जमा हो तो वह तैर सकता है।"),
        ):
            with self.subTest(expected=expected[:12]):
                row = score(expected, heard, language="hindi")
                self.assertEqual(row["status"], "PASS", row["edits"])
                self.assertEqual(row["word_error_rate"], 0.0)
                self.assertEqual(row["edits"], [])

    def test_infinitive_ergative_split_stays_review(self):
        """The ने guard is why a naive local rule is unsafe: जाँचने vs जांच ने has
        an identical character stream after the anusvara fold yet is a
        grammatical ambiguity, not a segmentation artifact."""
        for expected, observed in (("जाँचने", "जांच ने"),
                                   ("आगे पढ़ने योग्य है", "आगे पढ़ ने योग्य है")):
            with self.subTest(expected=expected):
                row = score(expected, observed, language="hindi")
                self.assertEqual(row["status"], "REVIEW")
                self.assertFalse(any(e["policy"] == "local_word_boundary_v2"
                                     for e in row["lexical_boundary_equivalences"]))

    def test_nasal_and_vowel_contrasts_are_never_collapsed(self):
        for expected, observed in (("सके", "सकें"), ("ऊर्जा", "उर्जा"),
                                   ("जाए", "जाएं"), ("कुल", "कूल")):
            with self.subTest(pair=(expected, observed)):
                self.assertEqual(score(expected, observed, language="hindi")["status"], "REVIEW")

    def test_seeded_variants_never_imply_global_nukta_folding(self):
        """Adding फ़ील्ड/बर्फ़/पॉज़िटिव must not smuggle in a general rule:
        राज़/राज and क़मर/कमर are different words and stay REVIEW."""
        for expected, observed in (("राज़", "राज"), ("क़मर", "कमर"),
                                   ("उसे राज़ मिला", "उसे राज मिला")):
            with self.subTest(pair=(expected, observed)):
                self.assertEqual(score(expected, observed, language="hindi")["status"], "REVIEW")

    def test_dropped_and_added_words_survive(self):
        dropped = score("The balance between gravity and speed keeps them up.",
                        "The balance between gravity and speed keeps them.",
                        language="english")
        self.assertEqual(dropped["status"], "REVIEW")
        self.assertIn("missing", [e["kind"] for e in dropped["edits"]])
        added = score("Coils store energy.", "Coils also store energy.", language="english")
        self.assertEqual(added["status"], "REVIEW")
        self.assertIn("extra", [e["kind"] for e in added["edits"]])

    def test_whole_phrase_policy_keeps_precedence(self):
        """Pure re-segmentation with no other difference must still be owned by
        word_boundary_v1, unchanged."""
        row = score("They are in a state of continuous freefall.",
                    "They are in a state of continuous free fall.", language="english")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["edits"], [])
        self.assertEqual(row["word_error_rate"], 0.0)
        self.assertTrue(any(e["policy"] == "word_boundary_v1"
                            for e in row["lexical_boundary_equivalences"]))
        self.assertFalse(any(e["policy"] == "local_word_boundary_v2"
                             for e in row["lexical_boundary_equivalences"]))


class SpokenNumberBoundaryTests(unittest.TestCase):
    """RC-10: adjacent numbers must not accumulate into one invented value.

    ``tokens()`` keeps only letters, marks and numbers, so by the time the spoken
    number parser runs, "fifteen, nineteen forty-five" is the flat sequence
    15 19 40 5. Unconditional accumulation turned that into 79 while the authored
    digits "15, 1945" became 1960 -- a *correct* narration reported as defective,
    and (because the merge was symmetric) a genuinely wrong number able to agree
    with itself. Grammar now decides whether a value continues a number.
    """

    def test_run_rc10_comma_separated_date_is_not_merged(self):
        self.assertEqual(score("On August 15, 1945, the treaty was signed.",
                               "On August fifteen, nineteen forty-five, the treaty was signed.",
                               language="english")["status"], "PASS")

    def test_two_plain_numbers_do_not_sum(self):
        self.assertEqual(score("Compare 15 and 19 degrees.",
                               "Compare fifteen and nineteen degrees.",
                               language="english")["status"], "PASS")

    def test_range_hyphen_is_a_range_not_a_negative(self):
        self.assertEqual(score("Years 1945-1947 were hard.",
                               "Years 1945 1947 were hard.", language="english")["status"], "PASS")
        self.assertEqual(score("Years 1945-1947 were hard.",
                               "Years nineteen forty-five nineteen forty-seven were hard.",
                               language="english")["status"], "PASS")

    def test_true_negative_is_still_a_negative(self):
        self.assertEqual(score("Temperature fell to -31 degrees.",
                               "Temperature fell to minus thirty one degrees.",
                               language="english")["status"], "PASS")
        self.assertEqual(score("Temperature fell to -31 degrees.",
                               "Temperature fell to 31 degrees.", language="english")["status"], "REVIEW")

    def test_designation_hyphen_is_unchanged(self):
        self.assertEqual(score("The STS-31 mission flew.", "The STS 31 mission flew.",
                               language="english")["status"], "PASS")

    def test_wrong_values_still_fail_closed(self):
        # The whole point of canonicalizing is that a wrong number must not pass.
        for expected, observed in [
            ("The year 1945 ended it.", "The year 1946 ended it."),
            ("In nineteen ninety it launched.", "In 1999 it launched."),
            ("Years 1945-1947.", "Years 1945-1948."),
            ("moving at seventeen thousand miles", "moving at eighteen thousand miles"),
            ("On August 15, 1945, it ended.", "On August 16, 1945, it ended."),
            ("On August 15, 1945, it ended.", "On August fifteen, nineteen forty-six, it ended."),
        ]:
            with self.subTest(expected=expected):
                self.assertEqual(score(expected, observed, language="english")["status"], "REVIEW")

    def test_legitimate_number_forms_still_compose(self):
        for expected, observed in [
            ("He is twenty-one years old.", "He is 21 years old."),
            ("The mission in twenty twenty four changed.", "The mission in 2024 changed."),
            ("In nineteen ninety the telescope launched.", "In 1990 the telescope launched."),
            ("Apollo landed in two thousand twenty four.", "Apollo landed in 2024."),
            ("moving at 17,000 miles per hour", "moving at seventeen thousand miles per hour"),
            ("Growth was 10.25% of exports.", "Growth was ten point two five percent of exports."),
            ("Temperature fell to minus thirty one degrees.", "Temperature fell to -31 degrees."),
        ]:
            with self.subTest(expected=expected):
                self.assertEqual(score(expected, observed, language="english")["status"], "PASS")

    def test_hindi_number_grammar_is_preserved(self):
        self.assertEqual(score("उन्नीस सौ पैंतालीस में तबाही हुई।",
                               "1945 में तबाही हुई।", language="hindi")["status"], "PASS")
        self.assertEqual(score("उन्नीस सौ पैंतालीस में तबाही हुई।",
                               "1955 में तबाही हुई।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("यह तेरह सौ करोड़ है।", "यह 1300 करोड़ है।",
                               language="hindi")["status"], "PASS")

    def test_digit_placeholder_after_a_value_starts_a_new_number(self):
        # Documented reason the branch exists: "1300 करोड़" must canonicalize like
        # "तेरह सौ करोड़". That holds because the digit comes first; a second digit
        # run is a separate number, which is what produced the invented num3892.
        self.assertEqual(score("यह 1300 करोड़ है।", "यह तेरह सौ करोड़ है।",
                               language="hindi")["status"], "PASS")
        self.assertEqual(score("Counts 1945 1947 only.", "Counts 1945 and 1947 only.",
                               language="english")["status"], "REVIEW")


class HindiNumberLexiconSpellingTests(unittest.TestCase):
    """Run 52292959111: one Decoder nasal convention must not split a number.

    The authored phrase spoke एक हजार तीन सौ तैंतीस as "तेरह सौ तैंतीस" (1333).
    The independent recognizer wrote the anusvara of तैंतीस as a bare homorganic
    nasal (तैनतीस). The number lexicon did not recognise that spelling, so the
    spoken number split into num1300 plus an unrecognised word — reported as a
    phantom `extra` token plus a value substitution against its own correct
    narration, which failed the build twice and blocked the whole Short.
    """

    def test_run52292959111_nasal_variant_of_a_compound_number(self):
        expected = "यहाँ इस्तेमाल होता है सीज़ियम तेरह सौ तैंतीस एटम का।"
        observed = "यहाँ इस्तेमाल होता है सीसियम तेरह सौ तैनतीस एटम का"
        row = score(expected, observed, language="hindi")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["edits"], [])
        self.assertEqual(score(expected, observed, language="hinglish")["status"], "PASS")

    def test_nasal_variant_never_equates_two_different_values(self):
        expected = "यहाँ इस्तेमाल होता है सीज़ियम तेरह सौ तैंतीस एटम का।"
        for wrong in ("चौंतीस", "पैंतीस", "उनतीस", "तैनतीस नहीं"):
            with self.subTest(wrong=wrong):
                observed = "यहाँ इस्तेमाल होता है सीसियम तेरह सौ " + wrong + " एटम का"
                self.assertEqual(score(expected, observed, language="hindi")["status"], "REVIEW")
        self.assertEqual(score("नौ लोग आए।", "नब्बे लोग आए।", language="hindi")["status"], "REVIEW")
        self.assertEqual(score("उन्नीस गाड़ियाँ।", "उनतीस गाड़ियाँ।", language="hindi")["status"],
                         "REVIEW")

    def test_lexicon_keys_are_collision_free(self):
        # Two distinct number words sharing one key would silently equate two
        # spoken values, so the module asserts uniqueness at import time. This
        # pins that guarantee for the nasal fold.
        from src.narration_phrase_qa import (  # noqa: PLC0415 - asserted here only
            _HINDI_NUMBER_KEYS, _HINDI_NUMBER_WORDS, _HINDI_NUMBER_SCALES,
            _number_word_key,
        )
        seen = {}
        for word in list(_HINDI_NUMBER_WORDS) + list(_HINDI_NUMBER_SCALES) + ["सौ"]:
            key = _number_word_key(word)
            seen.setdefault(key, set()).add(word)
            self.assertEqual(_HINDI_NUMBER_KEYS[key], word)
        self.assertTrue(all(len(words) == 1 for words in seen.values()))

    def test_compound_hundred_plus_unit_composes_in_english_too(self):
        # Same class of bug on the English side: "one hundred twenty-five" was
        # read as num120 + five, so a correctly spoken 125 never matched "125".
        self.assertEqual(score("It is one hundred twenty five apples.",
                               "It is 125 apples.", language="english")["status"], "PASS")
        self.assertEqual(score("It is one hundred twenty five apples.",
                               "It is 135 apples.", language="english")["status"], "REVIEW")


class EnglishNumberWithAndTests(unittest.TestCase):
    """"and" inside a spoken number is a connective, not a terminator.

    Run 52452061074: the script said "nine billion one hundred and ninety-two
    million six hundred and thirty-one thousand seven hundred and seventy",
    the recognizer heard the digits and wrote 9,192,631,770 — the same value.
    The parser stopped at each "and", producing num9000000100 "and" num92000600
    "and" num31700 "and" num70, so a correctly narrated figure was reported as
    three missing numbers and two dropped words. British and Indian English put
    "and" inside numbers, which is precisely how this narration is written.
    """

    def _canon(self, text):
        from src.narration_phrase_qa import (_canonical_digit_tokens,
                                             _canonical_number_tokens, tokens)
        return _canonical_number_tokens(tokens(_canonical_digit_tokens(text)), "english")

    def test_british_style_compound_number_is_one_value(self):
        self.assertEqual(
            self._canon("nine billion one hundred and ninety-two million six "
                        "hundred and thirty-one thousand seven hundred and "
                        "seventy vibrations"),
            ["num9192631770", "vibrations"])

    def test_simple_hundreds_with_and(self):
        self.assertEqual(self._canon("one hundred and twenty five atoms"),
                         ["num125", "atoms"])
        self.assertEqual(self._canon("two thousand and twenty four"), ["num2024"])
        self.assertEqual(self._canon("a hundred and five"), ["a", "num105"])

    def test_and_between_two_numbers_is_still_a_word(self):
        # No scale word before the connective: these are two numbers joined by
        # an ordinary "and", and merging them would invent a value.
        self.assertEqual(self._canon("two and three"), ["num2", "and", "num3"])
        self.assertEqual(self._canon("one hundred and twenty people and five cars"),
                         ["num120", "people", "and", "num5", "cars"])


class LeadingUnitHundredsReadingTests(unittest.TestCase):
    """"one thirty three" is 133, the way the recognizer writes it.

    Run 52459932531: the script said "Enter the caesium one thirty three atom",
    the recognizer wrote "caesium-133", and the gate reported the number as
    missing because the parser read "one" and "thirty three" as two numbers.
    A leading unit word announces a three-digit reading, exactly as 11-19
    already did for years ("nineteen ninety" = 1990).
    """

    def _canon(self, text):
        from src.narration_phrase_qa import _canonical_number_tokens, tokens
        return _canonical_number_tokens(tokens(text), "english")

    def test_unit_tens_unit_is_one_three_digit_value(self):
        self.assertEqual(self._canon("one thirty three atom"), ["num133", "atom"])
        self.assertEqual(self._canon("three forty five"), ["num345"])

    def test_existing_year_reading_still_works(self):
        self.assertEqual(self._canon("nineteen ninety"), ["num1990"])
        self.assertEqual(self._canon("fifteen nineteen forty-five"),
                         ["num15", "num1945"])

    def test_adjacent_numbers_are_not_merged(self):
        # Two number phrases separated by a clause boundary still stay apart.
        self.assertEqual(self._canon("nine billion one hundred and ninety-two million"),
                         ["num9192000000"])


class EnglishSameLexemeSpellingTests(unittest.TestCase):
    """British spellings the decoder normalises to US spelling (run 52466861741).

    The script is written in British English and `faster-whisper-large-v3`
    writes US spelling, so "caesium" was reported as a substitution of
    "cesium" and "unshakeable" of "unshakable" — the same word twice, on audio
    that was correct. Folding is symmetric, so a word always still matches
    itself; the fold must not merge two genuinely different words.
    """

    def _score(self, expected, observed):
        from src.narration_phrase_qa import score
        return score(expected, observed, language="english")

    def test_element_and_suffix_pairs_are_the_same_word(self):
        self.assertEqual(self._score(
            "Why caesium? Because it is everywhere.",
            "Why cesium? Because it is everywhere.")["status"], "PASS")
        self.assertEqual(self._score(
            "We need something unshakeable.",
            "We need something unshakable.")["status"], "PASS")
        self.assertEqual(self._score(
            "The paediatric ward was quiet.",
            "The pediatric ward was quiet.")["status"], "PASS")

    def test_short_vowel_words_are_not_folded(self):
        # "ee" is a different word shape: folding it would let a real
        # substitution pass (beet/bet, need/ned, week/wek).
        self.assertEqual(self._score("We could bet on it.",
                                     "We could beet on it.")["status"], "REVIEW")
        self.assertEqual(self._score("The need is clear.",
                                     "The ned is clear.")["status"], "REVIEW")
        from src.narration_phrase_qa import _english_spelling_fold
        self.assertEqual(_english_spelling_fold("agreeable"), "agreeable")
        self.assertEqual(_english_spelling_fold("need"), "need")

    def test_a_real_substitution_still_fails(self):
        self.assertEqual(self._score("The caesium atom is heavy.",
                                     "The sodium atom is heavy.")["status"], "REVIEW")


class BritishOurSpellingTests(unittest.TestCase):
    """-our -> -or, without ever merging "four" onto "for".

    News run 52475312355 was one phrase from a video:
      expected="... attributed in part to an unfavourable base effect."
      observed="... attributed in part to an unfavorable  base effect."
      edits=["substitution:'unfavourable'->'unfavorable'"]
    Same lexeme, British and American spelling — the recognizer writes US.
    """

    def test_our_suffixes_fold(self):
        from src.narration_phrase_qa import _english_spelling_fold
        for british, american in (("unfavourable", "unfavorable"), ("colour", "color"),
                                  ("favour", "favor"), ("favourite", "favorite"),
                                  ("neighbourhood", "neighborhood")):
            self.assertEqual(_english_spelling_fold(british), american)

    def test_four_never_collapses_onto_for(self):
        from src.narration_phrase_qa import _english_spelling_fold, score
        for word in ("four", "hour", "your", "tour", "pour", "sour", "yourself"):
            self.assertEqual(_english_spelling_fold(word), word)
        # The value matters: "four hours" may never be satisfied by "for hours".
        self.assertEqual(score("We waited for four hours.", "We waited for 4 hours.",
                               language="english")["status"], "PASS")
        self.assertEqual(score("We waited four hours.", "We waited for hours.",
                               language="english")["status"], "REVIEW")


class DecoderSplitNumberTests(unittest.TestCase):
    """One spoken number heard as two adjacent numbers.

    Run 52475297056:
      expected="Enter the caesium-133 atom, a silver metal ..."
      observed="Enter the cesium-13-3 atom, a silver metal ..."
      edits=["extra:''->'num13'", "substitution:'num133'->'num3'"]
    """

    def _score(self, expected, observed):
        from src.narration_phrase_qa import score
        return score(expected, observed, language="english")

    def test_a_split_number_rejoins_only_to_the_scripted_value(self):
        self.assertEqual(self._score(
            "Enter the caesium-133 atom, a silver metal.",
            "Enter the cesium-13-3 atom, a silver metal.")["status"], "PASS")

    def test_an_invented_value_still_fails(self):
        # 13 + 4 does not concatenate to 133, so nothing is merged.
        self.assertEqual(self._score(
            "Enter the caesium-133 atom.", "Enter the cesium-13-4 atom.")["status"],
            "REVIEW")
        # Two genuinely separate numbers are never merged into a third.
        self.assertEqual(self._score(
            "There were 120 and 5 of them.", "There were 125 of them.")["status"],
            "REVIEW")


class AcronymLetterSpellingTests(unittest.TestCase):
    """Run 52519953340 [6]: "GPS" said as a word, heard as "GPA's".

      expected="... your GPS map would miscalculate your physical location ..."
      observed="... your GPA's map would miscalculate your physical location ..."
      edits=["extra:''->'gpa'", "substitution:'gps'->'s'"]

    GPS is spoken letter by letter; the curated letter-spelling set (STS) is the
    mechanism, and the QA side compares the letter tokens exactly.
    """

    def test_curated_acronyms_are_spelled_and_others_are_not(self):
        import os
        from unittest.mock import patch
        from core.voice import _expand_script_acronyms
        with patch.dict(os.environ, {"TTS_ACRONYM_LETTER_SPELLING": "1"}):
            self.assertEqual(_expand_script_acronyms("your GPS map"), "your G P S map")
            self.assertEqual(_expand_script_acronyms("NASA and USA"), "NASA and USA")
        with patch.dict(os.environ, {"TTS_ACRONYM_LETTER_SPELLING": ""}):
            self.assertEqual(_expand_script_acronyms("your GPS map"), "your GPS map")

    def test_letter_spelled_acronym_verifies_exactly(self):
        # The spoken text is what the gate compares against, so the letter form
        # must match a decoder that writes the letters.
        from src.narration_phrase_qa import score
        self.assertEqual(score("your G P S map would miscalculate",
                               "your G P S map would miscalculate",
                               language="english")["status"], "PASS")
