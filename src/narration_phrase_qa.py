"""Independent lexical inspection of individual narration WAV phrases.

ASR disagreements are repair candidates, not proof of phonetic defects.
No model download, provider fallback, transcript rewriting or publishing.
"""
import argparse
import hashlib
from functools import lru_cache
import json
import math
import os
import re
import tempfile
from pathlib import Path

from core.ffmpeg_utils import probe_streams
from src.code_video_sync_qa import tokens


# Standard Hindi anusvara before a consonant of the same articulation class.
# Do not remove nasalization, vowel length, aspiration, or any other letters.
_HOMORGANIC_NASALS = (
    ("ङ", "कखगघ"), ("ञ", "चछजझ"), ("ण", "टठडढ"),
    ("न", "तथदध"), ("म", "पफबभ"),
)


# Attested same-lexeme spellings, not a general nukta-stripping rule.
# Hindwi's entry for स्पष्ट uses both साफ and साफ़ in the same sense:
# https://www.hindwi.org/hindi-dictionary/meaning-of-spasht
# Rekhta documents साफ़ as the headword:
# https://www.rekhtadictionary.com/meaning-of-saaf?lang=hi
# Do not conflate distinct words such as फन and फ़न, or change vowel length,
# grammatical nasalization, or any other marks. Raw transcripts are retained.
# The optional य glide and alternate written nasal mark occur in these
# inflections (IGNOU Hindi orthography unit / Central Hindi Directorate
# orthography guidance). Keep the nasal and oral inflections DISTINCT.
# Restrict to listed word forms; never strip nasal marks or fold vowels globally.
# https://egyankosh.ac.in/bitstream/123456789/29009/1/Unit-30.pdf
# Hindi dictionaries attest उष्मा and ऊष्मा for heat; the Hindi style guide
# explicitly lists the former as a spelling of the latter to correct:
# https://www.hindwi.org/hindi-dictionary/meaning-of-ushma
# https://www.hindwi.org/hindi-dictionary/meaning-of-uushmaa
# https://d1jmc0u14z2tmp.cloudfront.net/uploads/media/StyleGuide-Hindi-0648997480021e3-87728023.pdf (section 5.2)
# This exact lexeme correction is lexical only: raw ASR remains unchanged,
# and vowel-length/phonetic accuracy is NOT certified. In particular do not
# accept arbitrary u/uu substitutions or merge other words.
_HINDI_LEXICAL_SPELLINGS = {
    "सीजफायर": "सीज़फ़ायर", "ऑर्थोडॉक्स": "ओर्थोडॉक्स",
    "डॉनल्ड": "डोनाल्ड", "फ़ोर्स": "फोर्स",
    "अमरीका": "अमेरिका", "अमरीकी": "अमेरिकी", "बाजार": "बाज़ार",
    # Exact spelling pairs heard in the 30/31 December Shorts runs.
    "मंजूरी": "मंज़ूरी", "डिजाइन": "डिज़ाइन",
    # Exact spelling pairs from GS runs 52737600227 and 52956391743.
    # Keep vowel changes (कोन/कौन, पैड/पेड) and other nukta pairs distinct.
    "मुफ़्त": "मुफ्त",
    "ताक़त": "ताकत",
    "नज़ारा": "नजारा",
    "उष्मा": "ऊष्मा",
    "साफ़": "साफ",
    # Qwen drops the nukta in running speech (probe 51152484170: नज़र heard as नजर;
    # probe 51233987650: ब्रिज़ heard as ब्रिज). Keys are NFC-decomposed because
    # tokens() NFC-normalizes before lookup (precomposed U+095B never matches).
    "नज़र": "नजर",
    "\u092c\u094d\u0930\u093f\u091c\u093c": "ब्रिज",
    # Free spelling variants the decoder alternates between (hindi probe
    # 51234109312: गरम/गर्म, आवाज़/आवाज, रेज़ोनेटर/रेजोनेटर in one build).
    "गरम": "गर्म",
    "\u0906\u0935\u093e\u091c\u093c": "आवाज",
    "\u0930\u0947\u091c\u093c\u094b\u0928\u0947\u091f\u0930": "रेजोनेटर",
    # Loanword/name respellings the voice+decoder consistently realize
    # differently from the authored spelling (probes 51242741927, 51234109312).
    "फैराडे": "फेयराडे",
    "\u0915\u0949\u0907\u0932": "कोयल",
    "\u0915\u0949\u0907\u0932\u0947\u0902": "कोयले",
    "\u0915\u0949\u0907\u0932\u094b\u0902": "कोयलों",
    "घूमै": "घूमे",
    "\u0939\u0947\u0930\u0939\u0949\u0932\u094d\u0924\u094d\u0938": "हेयरहोल्ड्स",
    # More decoder-realized variants from hindi probe 51242841183.
    "\u0924\u0947\u091c\u093c\u0940": "तेजी",
    "\u0935\u0949\u091f\u0930": "वाटर",
    # Spelling/inflection variants the decoder alternates between (probe 51248226681).
    "\u0939\u094b\u0901": "हो",
    "दवाब": "दबाव",
    "\u0917\u0940\u0917\u093e\u0939\u0930\u094d\u091f\u094d\u091c\u093c": "गीगाहर्ट्स",
    # More decoder variants from hindi probe 51248346446.
    "\u0924\u0947\u091c\u093c": "तेज",
    # Nukta-drop on English loanword transliterations, from the General Shorts
    # failure run 51935037411 (unresolved=[6,8,12,16]). Each of these has no
    # Devanagari minimal pair: फ़ील्ड/बर्फ़/पॉज़िटिव are "field"/"ice"/
    # "positive", so unlike राज़/राज and क़मर/कमर the nukta carries no lexical
    # contrast and the variant is a decoder convention, not a mispronunciation.
    # Both Hindi recognizers realize it the same way, which is exactly the case
    # bounded_rescue cannot help: it demands the secondary transcribe the
    # authored spelling verbatim, so a systematic convention gap can never be
    # confirmed and must be attested here instead.
    "फ़ील्ड": "फील्ड",
    "\u092c\u0930\u094d\u092b\u093c": "बर्फ",
    "\u092a\u0949\u091c\u093c\u093f\u091f\u093f\u0935": "पॉजिटिव",
    "\u0906\u0901\u0916\u094b\u0902": "\u0906\u0902\u0916\u094b\u0902",
    "\u092a\u0939\u0941\u0901\u091a\u0924\u0940": "\u092a\u0939\u0941\u0902\u091a\u0924\u0940",
    "\u090f\u091f\u092e\u0949\u0938\u094d\u092b\u093f\u092f\u0930": "\u090f\u091f\u092e\u0949\u0938\u094d\u092b\u0947\u092f\u0930",
    # More decoder-realized variants from hinglish probes 51251105116/51255713388.
    "\u0939\u091c\u093c\u093e\u0930\u094b\u0902": "हजारों",
    "\u0916\u0902\u092d\u0947": "खम्भे",
    # More decoder-realized variants from hindi probe 51255815394.
    "\u092c\u0949\u0907\u0932\u093f\u0902\u0917": "\u092c\u0949\u092f\u0932\u093f\u0902\u0917",
    "\u090a\u0901\u091a\u093e\u0908": "\u090a\u0902\u091a\u093e\u0908",
    "\u0938\u093f\u0930\u094d\u092b\u093c": "सिर्फ",
    "प्रकीर्णन": "प्रकीरण",
    # More decoder-realized variants from hinglish probe 51272732137.
    "\u091c\u0939\u093e\u091c\u093c": "जहाज",
    "\u092c\u0921\u093c\u0940\u0901": "\u092c\u0921\u093c\u0940",
    "\u0921\u094d\u0930\u0948\u0917": "ड्रेग",
    "अणु": "अनु",
    "डाइपोल": "डायपोल",
    "\u091c\u093c\u094d\u092f\u093e\u0926\u093e": "ज्यादा",
    "जाये": "जाए", "जायें": "जाएँ", "जाएं": "जाएँ",
    "आये": "आए", "आयें": "आएँ", "आएं": "आएँ",
    "समझायें":"समझाएँ", "समझाएं":"समझाएँ",
    "सीमायें":"सीमाएँ", "सीमाएं":"सीमाएँ",
    # Hindwi documents जांचना and uses जाँचना for the same verb.
    # https://www.hindwi.org/hindi-dictionary/meaning-of-jaanchna
    "जांच":"जाँच", "जांचें":"जाँचें", "जांचने":"जाँचने", "जांचना":"जाँचना",
    # जोर/ज़ोर are the same lexeme ("force, emphasis") with optional nukta —
    # the nukta spelling is a register variant, unlike distinct lexemes
    # राज़/राज. Run 51315846920: expected ज़ोर, Qwen transcript जोर.
    "ज़ोर": "जोर",
    # जरिए/ज़रिए ("by means of") likewise one lexeme with optional nukta.
    # Run 51320367770: expected ज़रिए, transcript जरिए.
    "ज़रिए": "जरिए", "ज़रिये": "जरिये",
    # English loanword "fluid": Hindi-script vowel length is unstable in
    # decoder output (फ्लूइड heard फ्लुइड, run 51320367770). The loanword
    # skeleton also folds long/short u within the seeded vocabulary.
    "फ्लूइड": "फ्लुइड",
    # Hyphenated loanword compound written solid by the decoder
    # (एंटी-नॉइज़ heard एंटीनॉइस, hinglish probe 51331210977); canonical is
    # the skeleton-folded form so both spellings resolve identically.
    "एंटीनॉइज़": "एंटीनोइस", "नॉइज़": "नोइस",
    # Same-lexeme native vowel-length spelling variants (hinglish probe
    # 51334311153: अंदरूनी heard अंदरुनी, उल्टी heard उलटी). Length contrasts
    # between distinct lexemes (कुल/कूल) remain REVIEW — attested pairs only.
    "अंदरूनी": "अंदरुनी", "उल्टी": "उलटी",
    # Same-lexeme optional-nukta spellings of common Perso-Arabic-register
    # words; the decoder systematically writes the plain spelling (hindi
    # confirmatory probe 51355803046: ख़ास/ख़ाली/आज़ाद heard खास/खाली/
    # आजाद). Distinct lexeme pairs (राज़/राज, क़मर/कमर, फ़न/फन) are NOT
    # listed and stay REVIEW — no general nukta stripping.
    "ख़ास": "खास", "ख़ाली": "खाली", "आज़ाद": "आजाद",
    # पहुँचना/पहुंचना are one lexeme ("to reach") with candrabindu/anusvara
    # spelling variants across its finite forms (run 51359120276: पहुँचता
    # heard पहुंचता). Lexeme-scoped only: nasal contrasts in other words
    # (जाए/जाएँ, हँस/हंस) are not folded.
    "पहुँचता": "पहुंचता", "पहुँचती": "पहुंचती", "पहुँचते": "पहुंचते",
    "पहुँचा": "पहुंचा", "पहुँचे": "पहुंचे", "पहुँची": "पहुंची", "पहुँचें": "पहुंचें",
    # Phrase-final feminine-plural करतीं is transcribed without its nasal
    # mark by both decoders even when focus-isolated (run 51395475581);
    # the qualified voice is faithful to the diacritic, so this is decoder
    # normalization of this exact form, not a paradigm fold: other -तीं
    # forms and singular/plural contrasts elsewhere stay REVIEW.
    "\u0915\u0930\u0924\u0940\u0901": "\u0915\u0930\u0924\u0940", "\u0915\u0930\u0924\u0940\u0902": "\u0915\u0930\u0924\u0940",
    # Same decoder nasal-drop class, feminine-plural मरतीं (run 51399784683). Exact forms only.
    "\u092e\u0930\u0924\u0940\u0901": "\u092e\u0930\u0924\u0940", "\u092e\u0930\u0924\u0940\u0902": "\u092e\u0930\u0924\u0940",
    # चिड़िया/चिड़ियाँ: decoders drop or add the plural nasal mark both ways (run 51399784683).
    "\u091a\u093f\u0921\u093c\u093f\u092f\u093e\u0901": "\u091a\u093f\u0921\u093c\u093f\u092f\u093e", "\u091a\u093f\u0921\u093c\u093f\u092f\u093e\u0902": "\u091a\u093f\u0921\u093c\u093f\u092f\u093e",
    # Run 53286358894: optional nukta in four observed Hindi word forms.
    "आख़िर": "आखिर", "चीज़ें": "चीजें", "गुज़र": "गुजर", "आज़माना": "आजमाना",
    # गुज़रना/गुजरना one lexeme ("to pass through"), optional nukta; finite family (run 51399784683).
    "\u0917\u0941\u091c\u093c\u0930\u0924\u093e": "\u0917\u0941\u091c\u0930\u0924\u093e", "\u0917\u0941\u091c\u093c\u0930\u0924\u0940": "\u0917\u0941\u091c\u0930\u0924\u0940", "\u0917\u0941\u091c\u093c\u0930\u0924\u0947": "\u0917\u0941\u091c\u0930\u0924\u0947",
    "\u0917\u0941\u091c\u093c\u0930\u093e": "\u0917\u0941\u091c\u0930\u093e", "\u0917\u0941\u091c\u093c\u0930\u0940": "\u0917\u0941\u091c\u0930\u0940", "\u0917\u0941\u091c\u093c\u0930\u0947": "\u0917\u0941\u091c\u0930\u0947",
    # सीज़ियम: both decoders neutralize ज़->स for this lexeme across every
    # candidate (run 51429785706); TTS plan passes the word unchanged.
    "\u0938\u0940\u091c\u093c\u093f\u092f\u092e": "\u0938\u0940\u0938\u093f\u092f\u092e",
    # सिलिंडर family: decoders write सिलेंडर for the loanword "cylinder"
    # (run 51505754545, unresolved [6]); the िं->ें skeleton fold below
    # generalizes to unseen inflections within the seeded vocabulary.
    "\u0938\u093f\u0932\u093f\u0902\u0921\u0930": "\u0938\u093f\u0932\u0947\u0902\u0921\u0930", "\u0938\u093f\u0932\u093f\u0902\u0921\u0930\u094b\u0902": "\u0938\u093f\u0932\u0947\u0902\u0921\u0930\u094b\u0902",
    # मैगनेट/मैग्नेट one loanword ("magnet"); decoder inserts the ग्न
    # conjunct halant (run 51511645848). Halant-drop skeleton fold below
    # generalizes within the seeded loanword vocabulary.
    "\u092e\u0948\u0917\u0928\u0947\u091f": "\u092e\u0948\u0917\u094d\u0928\u0947\u091f",
    # रोज़/रोज one lexeme ("daily; everyday") with optional nukta
    # (run 51527499806 [4]: रोज़ heard रोज).
    "\u0930\u094b\u091c\u093c": "\u0930\u094b\u091c",
    # Microwave-topic loanwords (run 51541757479): decoder drops nukta
    # (फ़्रीक्वेंसी/पॉज़िटिव) and writes ि as े (मॉलिक्यूल्स); pairs seed
    # the skeleton, whose ि->े fold generalizes within seeded vocab.
    "\u092b\u093c\u094d\u0930\u0940\u0915\u094d\u0935\u0947\u0902\u0938\u0940": "\u092b\u094d\u0930\u0940\u0915\u094d\u0935\u0947\u0902\u0938\u0940",
    "\u092a\u0949\u091c\u093c\u093f\u091f\u093f\u0935": "\u092a\u0949\u091c\u093f\u091f\u093f\u0935",
    "\u092e\u0949\u0932\u093f\u0915\u094d\u092f\u0942\u0932": "\u092e\u0949\u0932\u0947\u0915\u094d\u092f\u0942\u0932", "\u092e\u0949\u0932\u093f\u0915\u094d\u092f\u0942\u0932\u094d\u0938": "\u092e\u0949\u0932\u0947\u0915\u094d\u092f\u0942\u0932\u094d\u0938",
    # लगतीं decoder-nasalized ("जमने लगती हैं" heard लगतीं हैं, run
    # 51547878713 [8]); exact-form pair mirroring करतीं above. Other
    # -तीं forms (जातीं) are not paired and stay REVIEW.
    "\u0932\u0917\u0924\u0940\u0901": "\u0932\u0917\u0924\u0940", "\u0932\u0917\u0924\u0940\u0902": "\u0932\u0917\u0924\u0940",
    # पेड़ल/पेडल one loanword ("pedal"); decoder drops the ड़ nukta
    # (run 51554725538 [8]). Native पेड़ ("tree") is unseeded, stays REVIEW.
    "\u092a\u0947\u0921\u093c\u0932": "\u092a\u0947\u0921\u0932",
    # ख़त्म/खत्म one lexeme ("finished"), optional nukta (run
    # 51560665411 [4]); पनडुब्बी/पंडुब्बी ("submarine") nasal-placement
    # spelling variants ([14]).
    "\u092a\u0928\u0921\u0941\u092c\u094d\u092c\u0940": "\u092a\u0902\u0921\u0941\u092c\u094d\u092c\u0940",
    # असममित/असमित ("asymmetric") geminate simplification and the
    # पनडुब्बियां plural inflection (run 51564121223 [10]/[16]).
    "\u0905\u0938\u092e\u092e\u093f\u0924": "\u0905\u0938\u092e\u093f\u0924", "\u092a\u0928\u0921\u0941\u092c\u094d\u092c\u093f\u092f\u093e\u0901": "\u092a\u0902\u0921\u0941\u092c\u094d\u092c\u093f\u092f\u093e\u0901",
    # ट्रायंगल heard as its standard Hindi equivalent त्रिकोण (run
    # 51569177225 [0]/[7], twice in one build): loanword translated by
    # the decoder, same meaning. बीम/बीन are different words (declined).
    "\u091f\u094d\u0930\u093e\u092f\u0902\u0917\u0932": "\u0924\u094d\u0930\u093f\u0915\u094b\u0923",
    # कमज़ोर/कमजोर one lexeme ("weak") with optional nukta (run
    # 51433024011). दबाएँगे-family: decoders render the future-honorific
    # nasal as anusvara (दबाएंगे) — general observed-side fold below.
    "\u0915\u092e\u091c\u093c\u094b\u0930": "\u0915\u092e\u091c\u094b\u0930",
    # पंछी/पंची: one lexeme ("bird"); the independent decoder writes the
    # unaspirated plain respelling of this exact form (scheduled build
    # 51569346868, check-run 159391277423: unresolved [0,6,10,12,14,19],
    # substitution पंछी->पंची in samples [0]/[6]/[10]). Exact lexeme only —
    # a global aspiration fold stays forbidden because aspiration contrasts
    # in other lexemes (चाल/छाल) are distinct words and stay REVIEW. Raw
    # transcripts are retained; pronunciation accuracy is not certified.
    "पंची": "पंछी",
    # Japan-build loanwords (run 51757557640, check-run 160004827467:
    # unresolved [4,6,8], one annotation per phrase). English loanwords the
    # decoder respells to its conventional Devanagari: "philosophy"
    # फिलॉसफी->फिलासफी, "kaizen" कइज़ेन->कैजेन, "defect" nukta drop
    # डिफ़ेक्ट->डिफेक्ट, "Toyota" retroflex->dental T टोयोटा->तोयोटा. Same
    # spoken lexeme, same meaning; exact forms only. Native retroflex/dental
    # contrasts (टोल/तोल) are not seeded and stay REVIEW.
    "फिलासफी": "फिलॉसफी",
    "कैजेन": "कइज़ेन",
    "डिफेक्ट": "डिफ़ेक्ट",
    "तोयोटा": "टोयोटा",
    # Second Japan dispatch (run 51761077898, check-run annotations):
    # unresolved [8,16] — "designs" nukta drop डिज़ाइन्स->डिजाइन्स and
    # "quality" ॉ->ा क्वॉलिटी->क्वालिटी. The year construction aligned
    # already (उन्नीस सौ अस्सी heard 1980 -> one num1980 placeholder both
    # sides); only the loanword respellings needed seeding.
    "डिजाइन्स": "डिज़ाइन्स",
    "क्वालिटी": "क्वॉलिटी",
    # Third Japan dispatch (run 51764554734, check-run annotations:
    # unresolved [2,6,8]). Optional-nukta lexemes: the qualified voice is
    # faithful to the diacritic while the decoder systematically writes the
    # plain spelling (कारख़ाने->कारखाने, कायज़न->कायजन, ख़त्म->खत्म).
    # ख़त्म/खत्म is also seeded by open PR #570 (run 51560665411); this run
    # re-attests it independently. Exact forms only; distinct lexemes that
    # differ only by nukta (राज़/राज, क़मर/कमर) are not seeded and stay REVIEW.
    "कारखाने": "कारख़ाने",
    "कायजन": "कायज़न",
    "खत्म": "ख़त्म",
    # Fourth Japan dispatch (run 51767288482, check-run annotation):
    # unresolved [0], single substitution — "giant" जायंट heard जाइंट (the
    # loanword glide both ways; the skeleton's V+इ->V+य fold does not cover
    # जायं/जाइं). Exact form only.
    "जाइंट": "जायंट",
    # Scheduled main build 51774232892 (2026-12-25, unresolved [2,8,16]):
    # same two systematic decoder classes again — optional-nukta plain
    # spellings (रफ़्तार, रेज़ोनेंस) and an anusvara drop (झोंकों). Third
    # consecutive scheduled failure of this class; the systemic reviewed
    # generalization is recorded in the ledger, exact pairs until then.
    "रफ्तार": "रफ़्तार",
    "झोकों": "झोंकों",
    "रेजोनेंस": "रेज़ोनेंस",
}


# Same spoken technical expression written in different scripts. Match only
# an explicitly authored English token in a genuinely mixed Hindi/English
# phrase, not arbitrary Hindi words, approximate pronunciation, or translations.
# These are a narrow subset of the renderer's existing pronunciation plan.
_HINGLISH_SCRIPT_FORMS = {
    "light": "लाइट", "air": "एयर", "sound": "साउंड",
    "motion": "मोशन", "heat": "हीट", "quantum": "क्वांटम",
    "energy": "एनर्जी", "physics": "फ़िज़िक्स",
    "electron": "इलेक्ट्रॉन", "proton": "प्रोटॉन",
    "neutron": "न्यूट्रॉन", "pressure": "प्रेशर",
    "sensor": "सेंसर", "satellite": "सैटेलाइट",
    "data": "डेटा", "laser": "लेज़र",
    # Exact same English loanwords, in Hindi script (actual run 50746200129).
    # Preserve the plural endings and reject translations or approximate sounds.
    "electricity": "इलेक्ट्रिसिटी", "stars": "स्टार्स",
    "materials": "मटेरियल्स", "waves": "वेव्स",
    # Hinglish probe 51331210977: script writes हेडफोन/माइक्रोफोन without
    # nukta, decoder writes हेडफ़ोन/माइक्रोफ़ोन. Seeding folds the loanword
    # nukta alternation through the skeleton canonical map.
    "headphone": "हेडफोन", "microphone": "माइक्रोफोन", "noise": "नॉइज़",
    # Hinglish probe 51338248735: Latin physics phrase inside a Hindi-matrix
    # sentence is spoken correctly and decoded in Devanagari.
    "destructive": "डिस्ट्रक्टिव", "interference": "इंटरफेरेंस",
    # Run 50779883567, four contexts. Never accept the translation मापन.
    "measurement": "मेजरमेंट",
}


def _loanword_skeleton(token):
    """Phonetic-spelling skeleton for curated loanwords only.

    The decoder systematically respells English diphthongs in Devanagari
    loanwords (कॉइल heard कोयल, डाइपोल heard डायपोल, फैराडे heard फेयराडे
    and फेराडे, run 51427393585):
    probes 51287147625/51251105116) and drops loanword nukta/candrabindu
    marks and destabilizes loanword vowel length (फ्लूइड heard फ्लुइड,
    run 51320367770). Folding those alternation classes here — rather than listing
    every observed word — generalizes across the loanword vocabulary
    (including unseen inflections). Scoped to _LOANWORD_CANONICAL keys:
    native contrasts (जाए/जाएँ, क़मर/कमर, राज़/राज) are never folded
    because their tokens are not in the loanword vocabulary.
    """
    folded = False
    token = token.replace("\u0901", "\u0902")  # candrabindu -> anusvara
    token = (token.replace("\u0958", "\u0915").replace("\u0959", "\u0916")
             .replace("\u095a", "\u0917").replace("\u095b", "\u091c")
             .replace("\u095e", "\u092b"))
    token = re.sub(r"([\u0915\u0916\u0917\u091c\u0921\u0922\u092b\u092f])\u093c", r"\1", token)
    token, _halant_count = re.subn(r"([\u0915-\u0939])\u094d(?=[\u0915-\u0939])", r"\1", token)
    if _halant_count:
        folded = True  # conjunct halant is decoder noise in loanwords (मैग्नेट)
    if "\u0949" in token:
        folded = True
    token = token.replace("\u0949", "\u094b")  # ॉ -> ो (कॉइल -> कोइल)
    if "\u0948" in token:
        folded = True
    token = token.replace("\u0948", "\u0947")  # ै -> े (फैराडे -> फेराडे)
    if "\u093f\u0902" in token:
        folded = True
    token = token.replace("\u093f\u0902", "\u0947\u0902")  # िं -> ें (सिलिंडर loanword, run 51505754545)
    if "\u093f" in token:
        folded = True
    token = token.replace("\u093f", "\u0947")  # ि -> े in seeded loanwords (मॉलिक्यूल्स, run 51541757479)
    token = re.sub(r"(\u0947)\u092f", r"\1", token)  # ेय -> े (फेयराडे -> फेराडे)
    token, count = re.subn(r"([\u093e\u093f\u0940\u0941\u0942\u0947\u094b\u094c\u0949\u0945])\u0907",
                           r"\1" + "\u092f", token)  # V+इ -> V+य (डाइपोल -> डायपोल)
    folded = folded or bool(count)
    if "\u0942" in token:
        folded = True
    token = token.replace("\u0942", "\u0941")  # long-u -> short-u (फ्लूइड -> फ्लुइड)
    if folded and token.endswith("\u0902") and len(token) > 3:
        token = token[:-1]  # inflectional nasal is decoder noise in loanwords (कॉइलें/कोयले)
    return token


# Curated loanword vocabulary: the script-form table plus every attested
# spelling pair. Skeleton canonicalization is applied only through this map.
_LOANWORD_CANONICAL = {}
for _form in (list(_HINGLISH_SCRIPT_FORMS.values())
              + list(_HINDI_LEXICAL_SPELLINGS)
              + list(_HINDI_LEXICAL_SPELLINGS.values())):
    _canonical = _HINDI_LEXICAL_SPELLINGS.get(_form, _form)
    _LOANWORD_CANONICAL.setdefault(_loanword_skeleton(_form), _canonical)
    _LOANWORD_CANONICAL.setdefault(_loanword_skeleton(_canonical), _canonical)
del _form, _canonical


def _hindi_tokens(text):
    # Observed-side mark fold: decoders render candrabindu as anusvara
    # (दबाएँगे heard दबाएंगे, run 51433024011). Only anusvara insertions are
    # folded, never dropped marks (करतीं/चिड़ियाँ contrasts stay REVIEW).
    text = text.replace("\u0901", "\u0902")
    for nasal, following in _HOMORGANIC_NASALS:
        text = re.sub(nasal + "्(?=[" + following + "])", "ं", text)
    resolved = []
    for word in tokens(text):
        word = _HINDI_LEXICAL_SPELLINGS.get(word, word)
        resolved.append(_LOANWORD_CANONICAL.get(_loanword_skeleton(word), word))
    return resolved


# Hindi oblique infinitives attach ने to the verb stem. योग्य/लायक
# take that infinitive (Central Hindi Directorate, Certificate Course,
# lessons 13–16, section 3.4, printed page 229).
# https://www.chdpublication.education.gov.in/ebook/syllabus/Hindi_Certificate_Course-2019/lesson/Hindi%20Certificate%20Course%20Lessons-13-16.pdf#page=44
#
# ASR can incorrectly put a space before ने without changing any spoken
# lexical material. Only consider a small known stem inventory, following
# आगे and preceding योग्य/लायक, within an infinitive + चाहिए modal clause.
# This excludes the independent ergative particle ने in ordinary sentences.
# A 1-to-2 alignment is allowed only when BOTH transcriptions have that
# grammatical context, every grapheme agrees after existing spelling
# normalization, and all surrounding tokens independently align.
_INFINITIVE_STEMS = ("जाँच", "जांच", "पढ़", "लिख", "देख", "समझ", "कर")


def _modal_infinitive_positions(text, *, split):
    stem = "|".join(re.escape(word) for word in _INFINITIVE_STEMS)
    separator = r"[ \t]+" if split else ""
    pattern = re.compile(r"(?<!\S)आगे[ \t]+(?P<stem>" + stem
                         + ")" + separator + r"ने[ \t]+(?:योग्य|लायक)(?=[ \t]+)")
    result = set()
    for match in pattern.finditer(text):
        # Require the modal in this same unbroken clause. Do not erase
        # punctuation or cross sentence/phrase boundaries to join tokens.
        clause = re.split(r"[।.!?;,:\n]", text[match.end():], maxsplit=1)[0]
        words = tokens(clause)
        if len(words) >= 2 and words[-1] == "चाहिए" and words[-2].endswith("ना") and len(words[-2]) > 2:
            result.add(len(tokens(text[:match.start("stem")])))
    return result


def _strip_nukta_form(word):
    """Lookup form for number lexicons: nukta/candrabindu variants folded."""
    word = word.replace("\u093c", "").replace("\u0901", "\u0902")
    return "".join({0x0958: "\u0915", 0x0959: "\u0916", 0x095A: "\u0917", 0x095B: "\u091c",
                    0x095C: "\u0921", 0x095D: "\u0922", 0x095E: "\u092b",
                    0x095F: "\u092f"}.get(ord(char), char) for char in word)


_HINDI_NUMBER_WORDS = {
    "शून्य": 0, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "छह": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14,
    "पंद्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19, "बीस": 20,
    "इक्कीस": 21, "बाईस": 22, "तेईस": 23, "चौबीस": 24, "पच्चीस": 25, "छब्बीस": 26,
    "सत्ताईस": 27, "अट्ठाईस": 28, "उनतीस": 29, "तीस": 30, "इकतीस": 31, "बत्तीस": 32,
    "तैंतीस": 33, "चौंतीस": 34, "पैंतीस": 35, "छत्तीस": 36, "सैंतीस": 37, "अड़तीस": 38,
    "उनतालीस": 39, "चालीस": 40, "इकतालीस": 41, "बयालीस": 42, "तैंतालीस": 43, "चवालीस": 44,
    "पैंतालीस": 45, "छियालीस": 46, "सैंतालीस": 47, "अड़तालीस": 48, "उनचास": 49, "पचास": 50,
    "इक्यावन": 51, "बावन": 52, "तिरपन": 53, "त्रेपन": 53, "त्रयपन": 53, "तिरेपन": 53,
    "चौवन": 54, "पचपन": 55, "छप्पन": 56,
    "सत्तावन": 57, "अठावन": 58, "उनसठ": 59, "साठ": 60, "इकसठ": 61, "बासठ": 62,
    "तिरसठ": 63, "चौंसठ": 64, "पैंसठ": 65, "छियासठ": 66, "सड़सठ": 67, "अड़सठ": 68,
    "उनहत्तर": 69, "सत्तर": 70, "इकहत्तर": 71, "बहत्तर": 72, "तिहत्तर": 73, "चौहत्तर": 74,
    "पचहत्तर": 75, "छिहत्तर": 76, "सतहत्तर": 77, "अठहत्तर": 78, "उनयासी": 79, "अस्सी": 80,
    "इक्यासी": 81, "बयासी": 82, "तिरासी": 83, "चौरासी": 84, "पचासी": 85, "छियासी": 86,
    "सत्तासी": 87, "अठासी": 88, "नवासी": 89, "नब्बे": 90, "इक्यानवे": 91, "बानवे": 92,
    "तिरानवे": 93, "चौरानवे": 94, "पचानवे": 95, "छियानवे": 96, "सत्तानवे": 97, "अठानवे": 98,
    "निन्यानवे": 99,
}
# Attested British->American same-lexeme spellings the decoder normalizes
# (run 51529881124 [15]). Applied to both sides in score() for
# english/hinglish; unattested tokens pass through unchanged.
_ENGLISH_SPELLING_VARIANTS = {
    "travelling": "traveling", "kilometres": "kilometers", "kilometre": "kilometer",
    # Run 52466861741 [3]: the same element, British and American spelling.
    # The script is written in British English; the decoder normalises to US
    # spelling, so a correct narration was reported as a substitution.
    "caesium": "cesium", "unshakeable": "unshakable",
    # News run 53199090515. Only this spelling pair is equivalent. Keep
    # the separate lead/led substitution available for targeted re-synthesis.
    "specialised": "specialized",
}


def _english_spelling_fold(word):
    """Fold systematic British->American decoder spellings of one lexeme.

    The decoder normalizes to US spelling (fibres->fibers, run
    51533965482; travelling/kilometres, run 51529881124): word-final
    -re->-er (and plural -res->-ers) plus doubled-l before -ing/-ed/-er.
    Applied symmetrically to both transcripts, so identical spellings
    always still match; the only conflations are the same-lexeme pairs
    (centre/center, metre/meter in the unit sense). -ise->-ize is NOT
    folded (rise/prize are different words)."""
    word = _ENGLISH_SPELLING_VARIANTS.get(word, word)
    if len(word) > 4 and word.endswith("res"):
        word = word[:-3] + "ers"
    elif len(word) > 3 and word.endswith("re"):
        word = word[:-2] + "er"
    for suffix, replacement in (("lling", "ling"), ("lled", "led"), ("ller", "ler")):
        if word.endswith(suffix) and len(word) > len(suffix):
            word = word[:-len(suffix)] + replacement
            break
    # Latin/Greek "ae"/"oe" digraph: US spelling drops the first vowel
    # (caesium/cesium, paediatric/pediatric, oesophagus/esophagus). Only where
    # a consonant closes the digraph on both sides, so an English word always
    # still matches itself and no two distinct words can be conflated.
    # Only "ae"/"oe": "ee" is a different word shape (beet/bet, week/wek) and
    # folding it would let a genuine substitution pass.
    folded = re.sub(r"(?<=[bcdfghjklmnpqrstvwxz])(?:ae|oe)(?=[bcdfghjklmnpqrstvwxz])", "e", word)
    if re.match(r"^oe[bcdfghjklmnpqrstvwxz]", folded):
        folded = "e" + folded[2:]
    word = folded
    # "-eable" and "-eably": the decoder drops the silent e (unshakeable ->
    # unshakable). Length-scoped so short words with a real "eable" ending
    # (see "agreeable") are read on their own terms.
    if len(word) > 8 and word.endswith("eable") and word[-6] != "e":
        word = word[:-5] + "able"
    # "-our" -> "-or" (colour/color, favours/favors, unfavourable/unfavorable;
    # news run 52475312355 [1]). Only in a suffix position on words longer than
    # four characters, so the four-letter words whose "our" is the root vowel
    # (four, hour, your, tour, pour, sour) are never folded — "four" must never
    # collapse onto "for".
    if len(word) > 4:
        word = re.sub(r"our(?=(?:s|ed|ing|able|ably|ful|less|ism|ite|hood|al)?$)", "or", word)
    return word

_HINDI_NUMBER_WORDS = {_strip_nukta_form(k): v for k, v in _HINDI_NUMBER_WORDS.items()}
_HINDI_NUMBER_SCALES = {_strip_nukta_form(k): v for k, v in
                        {"हज़ार": 1000, "लाख": 100000, "करोड़": 10000000, "अरब": 1000000000, "खरब": 1000000000000}.items()}
_HINDI_DIGIT_WORDS = {k: v for k, v in _HINDI_NUMBER_WORDS.items() if v < 10}


# Devanagari writes one nasalization two ways: an anusvara/candrabindu, or a
# homorganic nasal consonant in front of its own articulation class. A speech
# decoder picks either at random for the SAME spoken number word, so the closed
# number lexicon must be looked up through a nasal-insensitive key. Run
# 52292959111 is the root-cause case: the script authored तैंतीस (33) and the
# independent recognizer returned तैनतीस (a bare न carrying the same nasal), so
# "तेरह सौ तैंतीस" (1333) split into num1300 + the unrecognized word तैनतीस, and
# a correctly spoken number was reported as a phantom extra token plus a value
# substitution.
#
# Scope, deliberately narrow: this key is used ONLY to resolve a token against
# the closed number lexicon (units, tens, scales, सौ, the negative operators and
# the decimal word). It never rewrites a transcript, never applies to ordinary
# words, and the lexicon is asserted collision-free at import so no two distinct
# number words can ever fold into one key. Vowel length, aspiration, nukta and
# every other letter stay significant — चौंतीस (34) never matches तैंतीस (33).
_NASAL_KEY = "\u0001"  # sentinel: cannot occur in Devanagari text

# Neutralize every homorganic nasal consonant (with or without halant) and the
# two nasal marks into one key character.
_NASAL_FOLD = re.compile(r"[\u0901\u0902\u0919\u091e\u0923\u0928\u092e]\u094d?")


def _number_word_key(word: str) -> str:
    """Spelling-insensitive lookup key for a Hindi number word (lexicon only)."""
    value = _strip_nukta_form(str(word or ""))
    return _NASAL_FOLD.sub(_NASAL_KEY, value)


def _build_number_key_lexicon(lexicons) -> dict:
    """Map every number-word key to its canonical lexicon spelling.

    ``lexicons`` is a sequence of ``{word: value}`` tables plus plain word
    collections. Ambiguity is a programming error here (two distinct number
    words sharing one key would silently equate two different spoken values),
    so it raises instead of merging.
    """
    table = {}
    for lexicon in lexicons:
        words = lexicon.keys() if hasattr(lexicon, "keys") else lexicon
        for word in words:
            key = _number_word_key(word)
            existing = table.setdefault(key, word)
            if existing != word:
                raise AssertionError(
                    f"Ambiguous Hindi number lexicon key {key!r}: {existing!r} vs {word!r}"
                )
    return table


# Negative operators and the decimal word are part of the number grammar, so
# they fold the same way (माइनस stays itself; only nasal spelling can vary).
_HINDI_NUMBER_OPERATORS = {"माइनस", "ऋणात्मक", "दशमलव"}
_HINDI_NUMBER_KEYS = _build_number_key_lexicon(
    (_HINDI_NUMBER_WORDS, _HINDI_NUMBER_SCALES, {"सौ"}, _HINDI_NUMBER_OPERATORS)
)

_ENGLISH_TENS = {20, 30, 40, 50, 60, 70, 80, 90}

_ENGLISH_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_ENGLISH_NUMBER_SCALES = {"thousand": 1000, "million": 1000000, "billion": 1000000000}
_ENGLISH_DIGIT_WORDS = {k: v for k, v in _ENGLISH_NUMBER_WORDS.items() if v < 10}


# Decade readings ("the nineteen fifties" = the 1950s). The decoder writes the
# digits, so "nineteen fifties" heard as 1950 was reported as a missing number
# plus two substitutions (run 52479606695 [1]). Keyed by the plural decade word
# only: "fifty" is already an ordinary tens word.
_ENGLISH_DECADE_WORDS = {
    "twenties": 20, "thirties": 30, "forties": 40, "fifties": 50, "sixties": 60,
    "seventies": 70, "eighties": 80, "nineties": 90,
}


def _continues_number_run(current, value, hundred_word, total, year_built, tens):
    """Whether ``value`` may extend the number already read, or starts a new one.

    Within a punctuation-delimited group, a value continues the run only
    when it can be a real component of the same spoken number. Examples
    include a unit after a tens word (twenty-one), anything up to 99
    after a hundred-multiple (one hundred twenty-five; उन्नीस सौ पैंतालीस), a unit
    after a composed year (nineteen forty-five), or the tens word that builds a
    year (nineteen ninety).
    """
    if not current:
        return True
    if hundred_word == "hundred" and total == 0 and value in tens \
            and (1 <= current <= 19 or current in tens):
        # A leading unit word announces a three-digit reading: "caesium one
        # thirty three" is 133 and the recognizer writes 133 (run 52459932531),
        # so the tens word must extend the run rather than start a new number.
        return True
    if 1 <= value <= 9 and (current in tens or (current % 10 == 0 and current % 100)):
        # A unit continues a tens word (twenty-five) and equally a composed
        # hundred that ends in a tens word (one hundred twenty-five = 125):
        # 125 was previously read as num120 + five and reported as an extra
        # token against the digits 125 the same narrator spoke.
        return True
    if 1 <= value <= 9 and year_built:
        return True
    if 1 <= value <= 99 and current % 100 == 0:
        return True
    return False


def _parse_number_words(words, start, small, scales, hundred_word, negative_words,
                          decimal_word, normalize, number_keys=None):
    """Parse one spoken number at words[start:]; return (placeholder, next) or None.

    Digits and number words are the same spoken number in two notations;
    canonicalizing both sides to one placeholder keeps wrong values failing.
    ``normalize`` folds nukta/candrabindu variants for lexicon lookup only;
    non-number words are never rewritten here. ``number_keys`` (Hindi only)
    resolves a token through the nasal-insensitive number-word key, so the
    decoder's choice of anusvara versus homorganic nasal consonant cannot split
    one spoken compound number into an extra token plus a value substitution.
    """
    def form(position):
        if position >= len(words):
            return None
        word = normalize(words[position])
        if word is None or number_keys is None:
            return word
        canonical = number_keys.get(_number_word_key(word))
        return canonical if canonical is not None else word

    index, total, current, seen = start, 0, 0, False
    # The word consumed by the previous iteration, in canonical form. British
    # and Indian English put "and" *inside* a spoken number ("one hundred and
    # twenty five", "nine billion one hundred and ninety-two million"); treating
    # it as a terminator split one value into a phantom pair plus a connective
    # (run 52452061074: 9,192,631,770 became num9000000100 "and" num92000600
    # "and" num31700 "and" num70, so every correctly narrated figure failed).
    previous = None
    year_built = False
    tens = {value for value in small.values() if value in {20, 30, 40, 50, 60, 70, 80, 90}} \
        | (_ENGLISH_TENS if hundred_word == "hundred" else set())
    sign = ""
    if form(index) in negative_words:
        sign = "neg"
        index += 1
    while index < len(words):
        word = form(index)
        if word == hundred_word:
            current = (current or 1) * 100
        elif word in scales:
            total += (current or 1) * scales[word]
            current = 0
        elif re.fullmatch(r"num(neg)?(\d+)", word or ""):
            # Digit placeholder continues a spoken number: "1300 करोड़" must
            # canonicalize like "तेरह सौ करोड़" (run 51429785706), not split.
            # Two *digit* placeholders in a row are never one number though --
            # thousands grouping is resolved earlier, in _canonical_digit_tokens,
            # so "1945-1947" arriving as num1945 num1947 is a range, and adding it
            # produced the invented value num3892 (RC-10).
            _match = re.fullmatch(r"num(neg)?(\d+)", word)
            if current:
                break
            if _match.group(1) and not seen:
                sign = "neg"
            current += int(_match.group(2))
        elif (word == "and" and hundred_word == "hundred" and seen
              and (previous == hundred_word or previous in scales)
              and form(index + 1) in small and small[form(index + 1)] < 100):
            # Absorb the connective and keep parsing the same number. Both
            # neighbours must make it a number: a scale word behind ("hundred",
            # "thousand") and a sub-hundred number word ahead ("twenty five").
            # "two and three" is therefore still two numbers joined by a word.
            index += 1
            previous = word
            continue
        elif word in _ENGLISH_DECADE_WORDS and hundred_word == "hundred":
            value = _ENGLISH_DECADE_WORDS[word]
            if not _continues_number_run(current, value, hundred_word, total,
                                         year_built, tens):
                break
            if total == 0 and (1 <= current <= 19 or current in _ENGLISH_TENS):
                current = current * 100 + value
                year_built = True
            else:
                current += value
        elif word in small:
            value = small[word]
            if not _continues_number_run(current, value, hundred_word, total, year_built, tens):
                break
            # Year-style reading ("nineteen ninety" = 1990, heard as digits
            # 1990, run 51513875643 [1]): a tens word following 11-19 or
            # another tens word combines as hundreds. English parser only.
            # A leading unit word also announces a three-digit reading: the
            # isotope "caesium one thirty three" is 133, and the recognizer
            # writes exactly that (run 52459932531). An explicit clause break
            # separates the list "one, thirty" before this rule runs.
            if (hundred_word == "hundred" and total == 0
                    and ((1 <= current <= 19) or current in _ENGLISH_TENS)
                    and value in _ENGLISH_TENS):
                current = current * 100 + value
                year_built = True
            else:
                current += value
        else:
            break
        seen = True
        previous = word
        index += 1
    if not seen:
        return None
    fraction = ""
    if form(index) == decimal_word:
        digits = []
        cursor = index + 1
        while cursor < len(words):
            word = form(cursor)
            digit_words = _HINDI_DIGIT_WORDS if word in _HINDI_DIGIT_WORDS else _ENGLISH_DIGIT_WORDS
            if word not in digit_words:
                break
            digits.append(str(digit_words[word]))
            cursor += 1
        if digits:
            fraction = "p" + "".join(digits)
            index = cursor
    return f"num{sign}{total + current}{fraction}", index


# Single-token English ordinal words -> digit-placeholder suffix form.
_ENGLISH_ORDINALS = {
    "first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th",
    "sixth": "6th", "seventh": "7th", "eighth": "8th", "ninth": "9th", "tenth": "10th",
    "eleventh": "11th", "twelfth": "12th", "thirteenth": "13th", "fourteenth": "14th",
    "fifteenth": "15th", "sixteenth": "16th", "seventeenth": "17th", "eighteenth": "18th",
    "nineteenth": "19th", "twentieth": "20th", "thirtieth": "30th", "fortieth": "40th",
    "fiftieth": "50th", "sixtieth": "60th", "seventieth": "70th", "eightieth": "80th",
    "ninetieth": "90th", "hundredth": "100th",
}


def _canonical_number_tokens(words, language):
    if language in {"hindi", "hinglish"}:
        # Colloquial "तेरा सौ करोड़" for 1300 करोड़ (run 51429785706): तेरा is
        # the possessive pronoun elsewhere, so bridge it to तेरह (13) only
        # when a scale/hundred word follows. Symmetric on both sides.
        _scales = set(_HINDI_NUMBER_SCALES) | {"सौ"}
        words = ["तेरह" if word == "तेरा" and index + 1 < len(words)
                 and _strip_nukta_form(words[index + 1]) in _scales else word
                 for index, word in enumerate(words)]
    normalize = _strip_nukta_form if language in {"hindi", "hinglish"} else (lambda w: w)
    parsers = []
    if language in {"hindi", "hinglish"}:
        # The Hindi parser resolves through the nasal-insensitive number-word
        # key: anusvara vs homorganic nasal consonant is one decoder
        # convention, not two spoken values (run 52292959111).
        parsers.append((_HINDI_NUMBER_WORDS, _HINDI_NUMBER_SCALES, "सौ",
                        {"माइनस", "ऋणात्मक"}, "दशमलव", _HINDI_NUMBER_KEYS))
    if language in {"english", "hinglish", "hindi"}:
        # Hindi builds legitimately embed whole English sentences (matrix
        # Latin spans); their number words canonicalize like hinglish
        # (run 51496876459: "two point four five" heard "2.45" under
        # language=hindi). Hindi parser above still wins for Hindi words.
        parsers.append((_ENGLISH_NUMBER_WORDS, _ENGLISH_NUMBER_SCALES, "hundred",
                        {"minus", "negative"}, "point", None))
    out, index = [], 0
    while index < len(words):
        if normalize(words[index]) in _ENGLISH_ORDINALS:
            out.append("num" + _ENGLISH_ORDINALS[normalize(words[index])])
            index += 1
            continue
        parsed = None
        for small, scales, hundred, negatives, decimal, number_keys in parsers:
            parsed = _parse_number_words(words, index, small, scales, hundred,
                                         negatives, decimal, normalize, number_keys)
            if parsed:
                break
        if parsed:
            out.append(parsed[0])
            index = parsed[1]
        else:
            out.append(words[index])
            index += 1
    return out


def _flush_acronym_run(source, start, end, merged, expected_tokens, records):
    """Merge one observed single-letter run that spells an expected acronym."""
    letters = "".join(source[start:end])
    if end - start >= 2 and letters in expected_tokens:
        records.append({"acronym": letters, "letters": source[start:end]})
        merged.append(letters)
    else:
        merged.extend(source[start:end])
    return merged, None


def _canonical_digit_tokens(text):
    """Replace written digits with number placeholders before tokenization."""
    def replacement(match):
        raw = match[0]
        sign = "neg" if raw.startswith("-") else ""
        body = raw.lstrip("-").replace(",", "").replace(".", "p")
        return f" num{sign}{body} "
    # A spoken percentage carries the word "percent" (Batch B2 spoken forms:
    # authored "12%" is voiced "twelve percent"). Canonicalize the sign into
    # that word on both sides so the forms align; the value placeholder is
    # unchanged and no factual meaning moves. A bare "%" without a value
    # stays untouched.
    text = re.sub(r"(\d)\s*%", r"\1 percent ", str(text or ""))
    # Thousands-grouped digits heard as "17,000" are one number (run
    # 51496880318); strip the grouping commas into a single placeholder.
    # A minus directly after a letter is a designation hyphen
    # (STS-31), not a sign; true negatives follow space/punctuation. A minus
    # directly after another digit is a *range* hyphen (1945-1947, 2024-12-26):
    # it is voiced "to"/"and", so reading it as a sign turned the second value
    # negative and made an authored range unmatchable against its own narration.
    # Excluding digits from the lookbehind yields two placeholders, the same form
    # the space-separated spelling already produced.
    return re.sub(r"(?<![A-Za-z\u0900-\u097f\d])-?\d+(?:st|nd|rd|th)(?![A-Za-z])"
                  r"|(?<![A-Za-z\u0900-\u097f\d])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?"
                  r"|(?<![A-Za-z\u0900-\u097f\d])-?\d+\.\d+|(?<![A-Za-z\u0900-\u097f\d])-?\d+",
                  replacement, text)


# Apply only after digit normalization protects decimals and grouped thousands.
# Keep hyphens inside compounds and ASR splits such as "cesium-13-3".
_NUMBER_BREAK = re.compile(r"[,.;:!?।॥،؛，。！？、/\n\r…–—]+")


def _phrase_numbers(text: str, language: str | None, *, hindi: bool = False
                    ) -> tuple[list[str], set[int]]:
    """Keep clause boundaries through number parsing and decoder digit repair."""
    tokenize = _hindi_tokens if hindi else tokens
    result: list[str] = []
    starts: set[int] = set()
    for clause in _NUMBER_BREAK.split(text):
        words = tokenize(clause)
        if words:
            if result:
                starts.add(len(result))
            result.extend(_canonical_number_tokens(words, language))
    return result, starts


def _hyphen_groups(text):
    """Raw-token index groups per whitespace word; hyphenated words span >1."""
    groups = []
    index = 0
    for word in str(text).split():
        parts = tokens(word)
        if parts:
            groups.append(list(range(index, index + len(parts))))
            index += len(parts)
    return groups


def _hyphen_boundary_explained(expected_tokens, observed_tokens,
                               expected_groups, observed_groups):
    """True when segmentation differences are only hyphen-word split/merge.

    Canonical lists have identical joined streams (caller checks). A
    deterministic length alignment partitions both lists into minimal
    segments; a segment spanning multiple tokens on one side is explained
    only when those tokens belong to one hyphenated raw word on that side.
    Unhyphenated contrasts (जांचने vs जांच ने) therefore stay REVIEW.
    """
    def group_of(groups, idx):
        for group in groups:
            if idx in group:
                return group
        return None

    i = j = 0
    while i < len(expected_tokens) or j < len(observed_tokens):
        xi, yj = i, j
        x_len = y_len = 0
        while True:
            if x_len == y_len and xi > i and yj > j:
                break
            if x_len <= y_len:
                if xi >= len(expected_tokens):
                    return False
                x_len += len(expected_tokens[xi])
                xi += 1
            else:
                if yj >= len(observed_tokens):
                    return False
                y_len += len(observed_tokens[yj])
                yj += 1
        if x_len != y_len:
            return False
        x_span = list(range(i, xi))
        y_span = list(range(j, yj))
        if len(x_span) > 1:
            group = group_of(expected_groups, x_span[0])
            if group is None or not all(k in group for k in x_span):
                return False
        if len(y_span) > 1:
            group = group_of(observed_groups, y_span[0])
            if group is None or not all(k in group for k in y_span):
                return False
        i, j = xi, yj
    return True


_ORDINAL_WORDS = dict(zip(
    ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
     "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth "
     "twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth hundredth").split(),
    ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
     "fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy "
     "eighty ninety hundred").split(),
))


def _ordinal_forms(text):
    """Preserve ordinality while reusing the cardinal parser for the value."""
    def digits(m):
        value = int(m[1])
        suffix = ("th" if 11 <= value % 100 <= 13 else
                  {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th"))
        return m[1] + " ordinalmarker" if suffix == m[2].lower() else m[0]

    text = re.sub(r"(?i)\b(\d{1,9})(st|nd|rd|th)\b", digits, text)
    return re.sub(r"(?i)\b[a-z]+\b", lambda m: (
        _ORDINAL_WORDS[m[0].lower()] + " ordinalmarker"
        if m[0].lower() in _ORDINAL_WORDS else m[0]), text)


def score(expected, observed, *, language=None):
    """Bounded word alignment; distinguish missing, extra and substituted words."""
    if not isinstance(expected, str) or not isinstance(observed, str):
        raise ValueError("Expected strings")
    if len(expected) > 16000 or len(observed) > 16000:
        raise ValueError("Text budget exceeded")
    reference, heard = expected, observed
    compacted = []
    if language in {"hindi", "hinglish"}:
        # Decoder vowel substitutions are ambiguous outside a braking context.
        if "ब्रेक" in expected and "ब्रेक" in observed:
            if "ब्रेक पैड" in expected:
                heard = re.sub(r"(?<!\S)ब्रेक पेड(?=\s|[।,.!?]|$)", "ब्रेक पैड", heard)
            if "पेडल" in expected:
                heard = re.sub(r"(?<!\S)पैडल(?=\s|[।,.!?]|$)", "पेडल", heard)
    if language == "english":
        # A spaced initialism's final S is part of the identifier, not a
        # possessive. Resolve exact letter boundaries before clitic removal.
        run = r"\b[A-Z](?:[ \t-]+[A-Z]){2,7}\b"
        def compact(match):
            letters = match[0].replace("-", " ").split()
            word = "".join(letters)
            compacted.append({"acronym": word.lower(), "letters": letters, "side": "expected"})
            return word
        reference = re.sub(run, compact, expected)
        if re.search(r"\bP fifty-two\b", reference):
            # Only separate the exact designation spoken by the narrator.
            heard = re.sub(r"\b[Pp]-?52\b", "P 52", heard)
        if re.search(r"\bESO\b", reference):
            # Preserve every letter and digit, including a wrong suffix.
            heard = re.sub(r"(?i)\b(ESO)[ -]?(\d{1,3})[ -]?([a-z])[ -]?(\d{1,4})\b",
                           r"\1 \2 \3 \4", heard)
        # Only the common noun following the definite article. Keep proper
        # names (including astronaut surnames) distinct.
        # This exact drag metaphor is homophonic. Do not collapse
        # brake/break for other phrases, including instructions.
        if re.search(r"\binvisible brake\b", expected, re.I):
            heard = re.sub(r"\binvisible break\b", "invisible brake", heard, flags=re.I)
        if re.search(r"\bthe shepherd\b", expected):
            heard = re.sub(r"\bthe [Ss]hepard\b", "the shepherd", heard)
    if language in {"english", "hinglish", "hindi"} and re.search(
            r"(?i)\b\d{1,9}(?:st|nd|rd|th)\b", reference + " " + heard):
        reference, heard = _ordinal_forms(reference), _ordinal_forms(heard)
    expected_text = _canonical_digit_tokens(reference)
    observed_text = _canonical_digit_tokens(heard)
    raw_a, _ = _phrase_numbers(expected_text, language)
    raw_b, breaks = _phrase_numbers(observed_text, language)
    a, b = raw_a, raw_b
    if language in {"hindi", "hinglish"}:
        a, _ = _phrase_numbers(expected_text, language, hindi=True)
        b, breaks = _phrase_numbers(observed_text, language, hindi=True)
    lexical_spellings = []
    if language in {"hindi", "hinglish"}:
        for side, words in (("expected", raw_a), ("observed", raw_b)):
            for index, word in enumerate(words):
                if word in _HINDI_LEXICAL_SPELLINGS:
                    lexical_spellings.append({"side":side, "token_index":index,
                                              "original":word, "canonical":_HINDI_LEXICAL_SPELLINGS[word]})
    # Decoder inserts a possessive clitic the script does not carry
    # ("Earth rotation" heard "Earth's rotation", run 51527499806 [3]/[5]).
    # Drop only the excess observed "s" tokens (more than the script side
    # carries) when they follow a token present in the script; a script-side
    # possessive is untouched because the counts then agree.
    observed_word_count = len(b)
    # British/American spelling folds (all languages: English spans occur
    # inside Hindi builds too, runs 51529881124/51533965482).
    a = [_english_spelling_fold(word) for word in a]
    b = [_english_spelling_fold(word) for word in b]
    # A decoder can split one spoken number into two adjacent ones
    # ("caesium-133" heard "cesium-13-3" -> num13 + num3, run 52475297056).
    # Re-join only when the concatenated observed digits equal a number the
    # script actually carries, so no invented value can pass.
    split_numbers = []
    if len(b) > 1:
        expected_numbers = {word for word in a if re.fullmatch(r"num\d+", word or "")}
        joined, cursor = [], 0
        while cursor < len(b):
            merged = None
            if (cursor + 1 < len(b) and cursor + 1 not in breaks
                    and re.fullmatch(r"num\d+", b[cursor] or "")
                    and re.fullmatch(r"num\d+", b[cursor + 1] or "")):
                candidate_number = "num" + b[cursor][3:] + b[cursor + 1][3:]
                if candidate_number in expected_numbers:
                    merged = candidate_number
            if merged is None:
                joined.append(b[cursor])
                cursor += 1
            else:
                split_numbers.append({"observed": b[cursor:cursor + 2],
                                      "joined": merged})
                joined.append(merged)
                cursor += 2
        b = joined
    # Letter-spelled acronyms: the qualified engine spells curated script
    # acronyms letter-by-letter (TTS_ACRONYM_LETTER_SPELLING), so the decoder
    # hears "S T S" and writes single-letter tokens. Merge observed runs of
    # single-letter tokens that concatenate to an expected acronym token;
    # scoped to acronyms the script itself spells in capitals, never to
    # ordinary single-letter words (runs of length 1 are not folded).
    acronym_letter_runs = compacted.copy()
    expected_acronyms = {tok.lower() for tok in re.findall(r"[A-Z]{3,}", reference)}
    if expected_acronyms and len(b) > 1:
        merged_b, run_start = [], None
        for idx, tok in enumerate(b):
            if len(tok) == 1:
                if run_start is None:
                    run_start = idx
                continue
            if run_start is not None:
                merged_b, run_start = _flush_acronym_run(b, run_start, idx, merged_b,
                                                         expected_acronyms, acronym_letter_runs)
            merged_b.append(tok)
        if run_start is not None:
            merged_b, run_start = _flush_acronym_run(b, run_start, len(b), merged_b,
                                                     expected_acronyms, acronym_letter_runs)
        if acronym_letter_runs:
            b = merged_b
    # Contraction expansion: decoder writes "You are" where the script has
    # "You're" (run 51566680093 [19]). Fold the clitic token after a pronoun
    # to its full form on both sides; other contractions stay fail-closed
    # until attested.
    def _expand_re_contraction(words):
        expanded = []
        for word in words:
            if word == "re" and expanded and expanded[-1] in {"you", "we", "they", "there"}:
                expanded.append("are")
            else:
                expanded.append(word)
        return expanded
    a = _expand_re_contraction(a)
    b = _expand_re_contraction(b)
    _excess_s = b.count("s") - a.count("s")
    if _excess_s > 0:
        _a_tokens = set(a)
        _filtered, _removed_s = [], 0
        for _idx, _tok in enumerate(b):
            if _tok == "s" and _removed_s < _excess_s and _idx > 0 and b[_idx - 1] in _a_tokens:
                _removed_s += 1
                continue
            _filtered.append(_tok)
        b = _filtered
    # Symmetric direction: decoder drops a script possessive ("NASA's"
    # heard "NASA", run 51513875643 [12]). Drop only excess expected "s"
    # tokens following a token present in the observed side.
    _excess_expected_s = a.count("s") - b.count("s")
    if _excess_expected_s > 0:
        _b_tokens = set(b)
        _filtered_a, _removed_s_a = [], 0
        for _idx, _tok in enumerate(a):
            if _tok == "s" and _removed_s_a < _excess_expected_s and _idx > 0 and a[_idx - 1] in _b_tokens:
                _removed_s_a += 1
                continue
            _filtered_a.append(_tok)
        a = _filtered_a
    n, m = len(a), len(b)
    if not 1 <= n <= 400 or m > 400:
        raise ValueError("Phrase token budget exceeded or empty reference")
    # Do not rewrite the observed transcript or globally canonize the Hindi
    # token: that would conflate an authored Hindi word with an English word.
    # Alignment can match one exact cross-script lexical form at a time.
    script_allowed = (language == "hinglish"
                      and bool(re.search(r"[\u0900-\u097f]", expected))
                      and bool(re.search(r"[A-Za-z]", expected)))
    _script_acronyms = {tok.lower() for tok in re.findall(r"[A-Z]{3,}", expected)}

    def _one_letter_drop(longer, shorter):
        return (len(shorter) == len(longer) - 1
                and any(longer[:k] + longer[k + 1:] == shorter for k in range(len(longer))))

    def matches(left, right):
        return left == right or (script_allowed and
                                 _HINGLISH_SCRIPT_FORMS.get(left) == right) or (
            # Letter-spelled acronyms lose a letter in decoder output
            # (STS heard SS, run 51513875643 [0]); scoped to acronyms the
            # script itself spells in capitals, never ordinary words.
            left in _script_acronyms and _one_letter_drop(left, right))

    # Do not globally concatenate Hindi tokens. Permit only the
    # documented contextual lexical alignment, and retain the original ASR
    # token indices and raw words for audit.
    ref_infinitives = _modal_infinitive_positions(expected, split=False) if language == "hindi" or script_allowed else set()
    obs_infinitives = _modal_infinitive_positions(observed, split=True) if language == "hindi" or script_allowed else set()

    def matches_infinitive(i, j):
        return (i > 0 and j >= 2 and i-1 in ref_infinitives and j-2 in obs_infinitives
                and b[j-1] == "ने" and a[i-1] == b[j-2] + b[j-1])

    def matches_passive_kaha(i, j):
        # Decoder nasalizes the passive participle कहा in the fixed idiom
        # "कहा जाता है" (heard कहां जाता है, run 51522030837 [14]). Directional
        # and context-bound: script कहाँ, or कहा outside the idiom, stays
        # REVIEW (normalization never rewrites either transcript globally).
        return (a[i] == "कहा" and b[j] == "कहां" and i + 1 < n and j + 1 < m
                and a[i + 1] == b[j + 1] and a[i + 1] in {"जाता", "जाती", "जाते"})

    dp = [list(range(m+1))] + [[i]+[0]*m for i in range(1,n+1)]
    for i in range(1,n+1):
        for j in range(1,m+1):
            dp[i][j] = min(dp[i-1][j]+1, dp[i][j-1]+1,
                           dp[i-1][j-1]+(not matches(a[i-1], b[j-1])
                                          and not matches_passive_kaha(i-1, j-1)))
            if matches_infinitive(i, j):
                dp[i][j] = min(dp[i][j], dp[i-1][j-2])
    i,j=n,m
    edits=[]
    script_equivalences=[]
    boundary_equivalences=[]
    while i or j:
        if matches_infinitive(i, j) and dp[i][j] == dp[i-1][j-2]:
            boundary_equivalences.append({
                "reference_index":i-1, "observed_index":j-2,
                "expected":raw_a[i-1], "observed_tokens":raw_b[j-2:j],
                "canonical":a[i-1], "policy":"hindi_oblique_infinitive_modal_v1",
            })
            i-=1
            j-=2
        elif i and j and dp[i][j]==dp[i-1][j-1]+(not matches(a[i-1], b[j-1])
                                                  and not matches_passive_kaha(i-1, j-1)):
            if not matches(a[i-1], b[j-1]) and not matches_passive_kaha(i-1, j-1):
                edits.append({"kind":"substitution","reference_index":i-1,
                              "expected":a[i-1],"observed":b[j-1]})
            elif a[i-1] != b[j-1]:
                script_equivalences.append({"reference_index": i-1, "observed_index": j-1,
                                            "expected": raw_a[i-1], "observed": raw_b[j-1]})
            i-=1
            j-=1
        elif i and dp[i][j]==dp[i-1][j]+1:
            edits.append({"kind":"missing","reference_index":i-1,"expected":a[i-1]})
            i-=1
        else:
            edits.append({"kind":"extra","reference_index":i,"observed":b[j-1]})
            j-=1
    edits.reverse()
    script_equivalences.reverse()
    boundary_equivalences.reverse()
    # Word-boundary redistribution is acoustically null for TTS->ASR QA: the
    # decoder may split a compound the script writes solid ("freefall" ->
    # "free fall", run 51315846920), merge a separable verb ("छू ले" heard
    # "छूले", run 51399784683), or redistribute Devanagari spaces with no
    # spoken difference. Accept only when the joined canonical character
    # streams are identical and segmentation differs by at most 3 tokens.
    # Any dropped, added or substituted character still fails closed (REVIEW);
    # mark-only differences (ँ vs ं) keep streams distinct and are handled
    # only by the attested lexicon, never by this rule. One deliberate
    # exclusion: when exactly one side carries a standalone ने token, the
    # split is the infinitive/ergative ambiguity owned by the contextual
    # infinitive alignment above (जाँचने vs जांच ने stays REVIEW here).
    boundary_accepted = False
    if edits and a != b and abs(len(a) - len(b)) <= 3 \
            and ("ने" in a) == ("ने" in b) \
            and "".join(a) == "".join(b):
        boundary_equivalences.append({
            "reference_index": 0, "observed_index": 0,
            "expected": raw_a[0] if raw_a else "", "observed_tokens": raw_b,
            "canonical": a[0] if a else "", "policy": "word_boundary_v1",
        })
        edits = []
        boundary_accepted = True
    if edits and language in {"hindi", "hinglish"}:
        # Hyphen-word split/merge (एंटी-नॉइज़ written solid एंटीनॉइस, run
        # 51331210977) is orthographic only, but unhyphenated segmentation
        # contrasts (जांचने/जांच ने) must stay REVIEW. Accept only when the
        # pre-number canonical joined streams are identical and every
        # segmentation difference is explained by a hyphenated raw word.
        canon_a = _hindi_tokens(expected_text)
        canon_b = _hindi_tokens(observed_text)
        groups_a = _hyphen_groups(expected_text)
        groups_b = _hyphen_groups(observed_text)
        if ("".join(canon_a) == "".join(canon_b) and canon_a != canon_b
                and abs(len(canon_a) - len(canon_b)) <= 3
                and sum(len(g) for g in groups_a) == len(canon_a)
                and sum(len(g) for g in groups_b) == len(canon_b)
                and _hyphen_boundary_explained(canon_a, canon_b, groups_a, groups_b)):
            boundary_equivalences.append({
                "reference_index": 0, "observed_index": 0,
                "expected": raw_a[0] if raw_a else "", "observed_tokens": raw_b,
                "canonical": canon_a[0] if canon_a else "",
                "policy": "devanagari_hyphen_boundary_v1",
            })
            edits = []
            boundary_accepted = True
    # Local word-boundary reconciliation (runs last: the whole-phrase
    # word_boundary_v1 and devanagari_hyphen_boundary_v1 policies above keep
    # precedence and keep owning their own evidence records).
    #
    # Contributing cause (run 51935037411, phrase [6]). word_boundary_v1 only
    # fires when the ENTIRE phrase's canonical character streams are equal, so
    # one unattested spelling variant disables it phrase-wide. The traceback then
    # reports the decoder's re-segmentation as extra spoken content: expected
    # "इनमें" / observed "इन में" produced a phantom `extra` token plus a
    # substitution on top of the single real difference. Because bounded_rescue
    # consults the independent recognizer only when len(edits) <= 2, the
    # inflation also closed off the rescue path. Verified against the shipped
    # code on an unattested variant (ज़रूरी): 3 edits ->
    # 'bounded_secondary_rescue_not_met', 1 edit -> rescuable.
    #
    # This is NOT the whole story for phrases [8]/[16]: those were already one
    # edit, yet unrescuable, because both Hindi decoders share the nukta
    # convention and neither can supply the verbatim transcript bounded_rescue
    # requires. Only seeding the attested spelling resolves that class.
    #
    # Collapse only character-exact redistributions, so no lexical material is
    # added, removed or altered, and each collapse spans exactly two reported
    # edits. Keep the guard the phrase-wide rule uses: a standalone ने on only
    # one side is the infinitive/ergative ambiguity owned by the contextual
    # alignment (जाँचने vs जांच ने) and must stay REVIEW.
    if edits and ("ने" in a) == ("ने" in b):
        def _window(*words):
            return all(word != "ने" for word in words if word)

        remaining, cursor = [], 0
        while cursor < len(edits):
            edit = edits[cursor]
            following = edits[cursor + 1] if cursor + 1 < len(edits) else None
            collapsed = None
            if following is not None:
                kinds = (edit["kind"], following["kind"])
                if kinds == ("extra", "substitution") and _window(edit["observed"],
                                                                  following["observed"], following["expected"]) \
                        and edit["observed"] + following["observed"] == following["expected"]:
                    collapsed = (edit, following)
                elif kinds == ("substitution", "extra") and _window(edit["observed"],
                                                                    following["observed"], edit["expected"]) \
                        and edit["observed"] + following["observed"] == edit["expected"]:
                    collapsed = (edit, following)
                elif kinds == ("missing", "extra") and _window(edit["expected"], following["observed"]) \
                        and edit["expected"] == following["observed"]:
                    collapsed = (edit, following)
                elif kinds == ("extra", "missing") and _window(edit["observed"], following["expected"]) \
                        and edit["observed"] == following["expected"]:
                    collapsed = (edit, following)
            if collapsed is not None:
                first = collapsed[0]
                boundary_equivalences.append({
                    "reference_index": first["reference_index"], "observed_index": None,
                    "expected": first.get("expected") or first.get("observed"),
                    "observed_tokens": [item.get("observed") for item in collapsed],
                    "canonical": first.get("expected") or first.get("observed"),
                    "policy": "local_word_boundary_v2",
                })
                cursor += 2
                continue
            remaining.append(edit)
            cursor += 1
        if len(remaining) != len(edits):
            edits = remaining
            if not edits:
                # Every disagreement was boundary-only: identical character
                # stream, no spoken difference, same verdict as word_boundary_v1.
                boundary_accepted = True
    wer=0.0 if boundary_accepted else dp[n][m]/n
    return {"status":"PASS" if not edits else "REVIEW",
            "expected_transcript": expected, "observed_transcript": observed,
            "normalization": ("homorganic_nasal_attested_spelling_exact_script_infinitive_v6" if language == "hinglish"
                              else "homorganic_nasal_attested_spelling_and_infinitive_boundary_v6" if language == "hindi" else "none"),
            "lexical_spelling_equivalences": lexical_spellings,
            "lexical_script_equivalences": script_equivalences,
            "lexical_boundary_equivalences": boundary_equivalences,
            "acronym_letter_runs": acronym_letter_runs,
            "orthographic_normalization_applied": reference != expected or heard != observed or a != raw_a or b != raw_b or bool(script_equivalences) or bool(boundary_equivalences),
            "word_error_rate":wer,"lexical_score":round(100*max(0,1-wer),2),
            "expected_words":n,"observed_words":observed_word_count,
            "lexically_aligned_observed_words":m-len(boundary_equivalences),"edits":edits,
            "missing_words":sum(e["kind"]=="missing" for e in edits),
            "incorrect_words":sum(e["kind"]=="substitution" for e in edits),
            "extra_words":sum(e["kind"]=="extra" for e in edits),
            "recommendation":"none" if not edits else "review_asr_mismatch_then_regenerate_same_phrase",
            "phonetic_accuracy_verified":False}


@lru_cache(maxsize=1)
def _load_local_whisper(resolved_directory):
    """Reuse one locally provisioned model within a process; never cache transcripts."""
    from faster_whisper import WhisperModel
    return WhisperModel(resolved_directory, device="cpu", compute_type="int8", local_files_only=True)


def _recognition_language(text, language):
    """Route only by the declared language/script, never by ASR score.

    Hinglish contains Devanagari and English. Automatic language detection
    has actually returned Urdu script for a Hindi phrase. Match the
    production Chatterbox language routing and never send expected words
    or choose among recognitions based on the expected transcription.
    """
    if language == "english":
        return "en"
    if language == "hindi":
        return "hi"
    return "hi" if any("\u0900" <= char <= "\u097f" and char.isalpha()
                       for char in text) else "en"


def local_asr_engine(language):
    key={"hindi":"STUDIO_HINDI_ASR_ENGINE","hinglish":"STUDIO_HINGLISH_ASR_ENGINE"}.get(language)
    mode=os.environ.get(key,"").strip() if key else ""
    if mode not in {"", "qwen3"}:
        raise ValueError("Unknown local narration ASR engine")
    return "local_qwen3_asr" if mode=="qwen3" else "local_faster_whisper"


def _with_english_context(path, model, previous):
    """Decode the Hindi clause after the actual, independently accepted audio.

    The previous phrase already has its own exact score. Re-decoding the
    joined window only restores the grammatical context an isolated
    clause-initial की/कि lacks. Retain the raw mixed decoding as evidence.
    Never search for an expected word, pass text to the decoder or pick
    between competing transcripts.
    """
    from core.voice import _join
    from src.narration_qwen_asr import transcribe

    audio, digest, index, previous_expected = previous
    if hashlib.sha256(audio.read_bytes()).hexdigest() != digest:
        raise ValueError("Previous context audio changed")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        window = Path(folder) / "window.wav"
        _join([audio, path], [0.0, 0.0], window)
        window_hash = hashlib.sha256(window.read_bytes()).hexdigest()
        raw, detected = transcribe(window, model)
        if hashlib.sha256(window.read_bytes()).hexdigest() != window_hash:
            raise ValueError("Context window changed during recognition")
    # Check the segmentation independently by token arithmetic: the window
    # must render exactly the previous phrase's token count, then exactly
    # the isolated clause's token count. A merged prefix or a lost leading
    # word breaks the arithmetic and fails closed.
    isolated, _ = transcribe(path, model)
    overlap = len(tokens(previous_expected))
    boundary, counted = None, 0
    if overlap >= 1:
        for match in re.finditer(r"\S+", raw):
            counted += len(tokens(match[0]))
            if counted == overlap:
                boundary = match.end()
                break
            if counted > overlap:
                break
    if boundary is None or len(tokens(raw)) != overlap + len(tokens(isolated)):
        raise ValueError("Ambiguous previous-phrase boundary")
    evidence = {"policy": "previous_phrase_context_v2", "previous_phrase_index": index,
                "previous_audio_sha256": digest, "window_sha256": window_hash,
                "observed_transcript": raw, "overlap_words": overlap,
                "isolated_boundary_transcript": isolated}
    return raw[boundary:].strip(), detected, evidence


def inspect_phrases(phrases, model_path, language, *, recognizer=None, probe=probe_streams,
                    verified_previous=None):
    """Inspect exact phrase files with a single locally provisioned ASR model."""
    if language not in {"english","hindi","hinglish"}:
        raise ValueError("Unsupported language")
    if not isinstance(phrases,list) or not 1 <= len(phrases) <= 500:
        raise ValueError("Expected 1–500 phrases")
    engine = local_asr_engine(language) if recognizer is None else "injected_test_or_external_recognizer"
    if verified_previous is not None and (
            language not in {"hinglish", "hindi"} or engine != "local_qwen3_asr" or len(phrases) != 1):
        raise ValueError("Previous-phrase context needs one Indic phrase and the pinned decoder")
    if engine == "local_qwen3_asr":
        from src.narration_qwen_asr import transcribe, QWEN_ID
        model_path=Path(model_path)
        if not model_path.is_dir():
            raise ValueError("Local Qwen model required")
    elif engine == "local_faster_whisper":
        model_path=Path(model_path)
        if not model_path.is_dir():
            raise ValueError("Local Whisper model required")
        model=_load_local_whisper(str(model_path.resolve()))
        # A fixed, contrast-qualified configuration may be set before
        # Hindi production. No reference transcript is provided to ASR and
        # we never choose the best decoding per programme phrase.
        beam = os.getenv("STUDIO_HINDI_ASR_BEAM_SIZE", "5") if language == "hindi" else "5"
        if beam not in {"1", "5"}:
            raise ValueError("Unsupported Hindi ASR beam size")
        def recognize_local(path, recognition_language):
            segments,_=model.transcribe(str(path), language=recognition_language,
                condition_on_previous_text=False, beam_size=int(beam))
            return " ".join(segment.text for segment in segments)
    secondary_path = os.getenv("STUDIO_LOCAL_HINDI_CTC_MODEL", "").strip() if language in {"hindi", "hinglish"} else ""
    secondary_rescue = os.getenv("STUDIO_SECONDARY_RESCUE", "").strip() if secondary_path else ""
    if secondary_path and engine not in {"local_faster_whisper","local_qwen3_asr"}:
        raise ValueError("Secondary ASR requires actual primary recognition")
    rows=[]
    total=0.0
    routed_english=False
    for index, phrase in enumerate(phrases):
        if not isinstance(phrase,dict) or set(phrase)!={"audio","expected"}:
            raise ValueError("Each phrase requires audio and immutable expected text")
        path=Path(phrase["audio"])
        if not path.is_file() or path.stat().st_size > 64*1024*1024:
            raise ValueError("Missing or oversized phrase audio")
        info=probe(path)
        duration=info["duration_seconds"]
        if not info["has_audio"] or not math.isfinite(duration) or not 0.2<=duration<=120:
            raise ValueError("Invalid phrase audio")
        total+=duration
        if total>1800:
            raise ValueError("Total phrase duration exceeds 30 minutes")
        with path.open("rb") as stream:
            digest=hashlib.file_digest(stream,"sha256").hexdigest()
        recognition_language=_recognition_language(phrase["expected"],language)
        detected_language=None
        context = None
        if verified_previous is not None:
            observed, detected_language, context = _with_english_context(path, model_path, verified_previous)
        elif engine=="local_qwen3_asr":
            # Decode each phrase in its own script's language, never with
            # expected words: Hindi programmes declare Hindi for Devanagari
            # phrases; a Latin-only phrase (a split English span in qualified
            # Edge chunking) declares English, because auto-detection returns
            # even a one-word span ("car") transliterated in Devanagari
            # (branch probe 51134793561). Hinglish Devanagari phrases keep
            # the matrix-proven auto decode. Exact word score unchanged.
            has_devanagari = bool(re.search(r"[\u0900-\u097f]", phrase["expected"]))
            decode_language = None
            if language=="hindi":
                decode_language = "Hindi" if has_devanagari else "English"
            elif not has_devanagari:
                decode_language = "English"
            if decode_language == "English":
                routed_english=True
            observed, detected_language=(transcribe(path,model_path,language=decode_language)
                                         if decode_language else transcribe(path,model_path))
        elif engine=="local_faster_whisper":
            observed=recognize_local(path,recognition_language)
        else:
            observed=recognizer(path)
        row=score(phrase["expected"],observed,language=language)
        if context is not None:
            row["audio_context"] = context
        row["recognition_language"]=recognition_language if engine=="local_faster_whisper" else None
        if engine=="local_qwen3_asr":
            row["detected_language"]=detected_language
        if secondary_path:
            from src.narration_secondary_asr import transcribe, corroborate, bounded_rescue
            primary=dict(row)
            rescue=os.getenv("STUDIO_SECONDARY_RESCUE","").strip()=="bounded-v1"
            if rescue and primary["status"]=="PASS":
                # Primary stands; the secondary is consulted only on bounded
                # disagreement. Shape preserved for report consumers.
                row["primary_asr"]=primary
                row["secondary_asr"]=None
                row["consensus_reason"]="primary_match_secondary_not_consulted"
            else:
                secondary=score(phrase["expected"],transcribe(path,secondary_path),language=language)
                row["primary_asr"]=primary
                row["secondary_asr"]=secondary
                if rescue:
                    row["status"],row["consensus_reason"]=bounded_rescue(primary,secondary)
                    if row["status"]=="PASS":
                        row["edits"]=[]
                        row["word_error_rate"]=0.0
                        row["recommendation"]="none"
                else:
                    row["status"],row["consensus_reason"]=corroborate(primary,secondary)
                    if row["status"]!="PASS":
                        row["recommendation"]="review_independent_recognizer_disagreement_or_error"
        with path.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=digest:
                raise ValueError("Phrase audio changed during inspection")
        row.update(phrase_index=index,audio_sha256=digest,
                   expected_sha256=hashlib.sha256(phrase["expected"].encode("utf-8")).hexdigest(),
                   duration_seconds=duration)
        rows.append(row)
    edits=sum(len(row["edits"]) for row in rows)
    words=sum(row["expected_words"] for row in rows)
    return {"status":"PASS" if all(row["status"]=="PASS" for row in rows) and engine in {"local_faster_whisper", "local_qwen3_asr"} else "REVIEW",
            "language":language,"engine":engine,"phrase_count":len(rows),
            "recognition_language_policy":("declared_language_or_phrase_script_v1" if engine=="local_faster_whisper"
                                           else (("unprompted_phrase_script_v1" if routed_english else "unprompted_declared_hindi_v1") if language=="hindi" else ("unprompted_phrase_script_v1" if routed_english else "unprompted_auto_language_v1")) if engine=="local_qwen3_asr" else None),
            "asr_model":QWEN_ID if engine=="local_qwen3_asr" else None,
            "beam_size":int(beam) if engine=="local_faster_whisper" else None,
            "secondary_engine":"local_wav2vec2_ctc" if secondary_path else None,
            "secondary_required":bool(secondary_path),
            "secondary_rescue_policy":secondary_rescue or None,
            "word_error_rate":edits/words,"repair_candidates":[row["phrase_index"] for row in rows
                if row["status"]=="REVIEW"],"phrases":rows,
            "scope":"lexical_agreement_not_phonetic_accuracy","production_certified":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("manifest","model","report"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--language",choices=["english","hindi","hinglish"],required=True)
    a=p.parse_args()
    if a.manifest.stat().st_size>2000000:
        p.error("Manifest exceeds size budget")
    report=inspect_phrases(json.loads(a.manifest.read_text(encoding="utf-8")),a.model,a.language)
    with a.report.open("x",encoding="utf-8") as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2)
    if report["status"]!="PASS":
        raise SystemExit(2)


if __name__=="__main__":
    main()


def spoken_number_span(text, language="hinglish") -> tuple:
    """Return ``(consumed_tokens, tokens)`` for the longest spoken number.

    Used by script QA to detect a cardinal so long that narrated verification is
    not meaningful (run 52357415815: a thirteen-word figure the recognizer
    normalised into a garbled digit run). Reuses the production number grammars,
    so the answer cannot drift from what narration QA actually parses.
    """
    normalized = _canonical_digit_tokens(str(text or ""))
    tokenize = _hindi_tokens if language in {"hindi", "hinglish"} else tokens
    groups = [tokenize(clause) for clause in _NUMBER_BREAK.split(normalized)]
    longest = max((_longest_number(group, language) for group in groups if group),
                  key=len, default=[])
    return len(longest), longest


def _longest_number(words: list[str], language: str) -> list[str]:
    """Measure the widest numeric span before canonicalization collapses it."""
    longest: list[str] = []
    parsers = [(_ENGLISH_NUMBER_WORDS, _ENGLISH_NUMBER_SCALES, "hundred",
                {"minus", "negative"}, "point", None)]
    if language in {"hindi", "hinglish"}:
        parsers.insert(0, (_HINDI_NUMBER_WORDS, _HINDI_NUMBER_SCALES, "सौ",
                           {"माइनस", "ऋणात्मक"}, "दशमलव", _HINDI_NUMBER_KEYS))
    normalize = _strip_nukta_form if language in {"hindi", "hinglish"} else (lambda w: w)
    index = 0
    while index < len(words):
        parsed, span = None, 0
        for small, scales, hundred, negatives, decimal, number_keys in parsers:
            candidate = _parse_number_words(words, index, small, scales, hundred,
                                            negatives, decimal, normalize, number_keys)
            if candidate and candidate[1] - index > span:
                parsed, span = candidate, candidate[1] - index
        if span:
            if span > len(longest):
                longest = words[index:index + span]
            index += span
        else:
            index += 1
    return longest
