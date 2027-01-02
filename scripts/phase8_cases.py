#!/usr/bin/env python3
"""Phase 8 acceptance matrix: fixed case inputs (General Shorts + Daily News).

The 24-case matrix (docs/PHASE8_ACCEPTANCE.md) runs *fixed, reviewed inputs*
through the real production stages: unified-controller original Shorts for
General Shorts, and asset preparation + reviewed-news render for Daily News.
Content is deterministic fixture text; acquisition, narration QA, rendering
and every release gate downstream execute for real. Documentary cases run
through make_longform with a fixed topic (see the Phase 8 doc).

Narration length is calibrated by word count. At the qualified Edge rates
(~150 wpm English/Hinglish, ~145 wpm Hindi) a 30-second case needs roughly
72 (66 Hindi) narration words and a 60-second case roughly twice that; the
generator refuses to emit a case outside its calibration band so a careless
edit fails loudly here instead of silently missing its duration target in CI.
Measured-duration acceptance (workflow band +/-25% of target) is checked by
the phase8-acceptance workflow, not here.

Hinglish fixtures follow the production writer convention
(core/news_shorts_writer.py): Hindi words in Devanagari, English words
in Latin script — never romanised Hindi. The phrase-QA gate compares
the raw sentence against Devanagari ASR output, so roman Hinglish
fails lexical QA by construction (cycle-1 attempt 2 evidence).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

LANGUAGES = ("english", "hindi", "hinglish")
DURATIONS = (30, 60)

# Total narration-word bands per case (generation sanity, see module docstring).
# Keyed by (suite, duration, language). Daily News English narrates via
# Chatterbox, whose speaker QA requires >=6s of audio per scene synthesis,
# so NW-30-EN scenes are deliberately longer than the Edge-calibrated band.
WORD_BANDS = {
    ("SH", 30, "english"): (78, 96), ("SH", 60, "english"): (150, 182),
    ("SH", 30, "hindi"): (58, 78), ("SH", 60, "hindi"): (116, 156),
    ("SH", 30, "hinglish"): (64, 84), ("SH", 60, "hinglish"): (128, 168),
    ("NW", 30, "english"): (80, 98), ("NW", 60, "english"): (128, 168),
    ("NW", 30, "hindi"): (58, 78), ("NW", 60, "hindi"): (116, 156),
    ("NW", 30, "hinglish"): (64, 84), ("NW", 60, "hinglish"): (128, 168),
}


def case_id(suite: str, duration: int, language: str) -> str:
    tag = {"english": "EN", "hindi": "HI", "hinglish": "HG"}[language]
    return f"{suite}-{duration}-{tag}"


def _words(scenes: list[dict]) -> int:
    return sum(len(str(scene.get("say") or "").split()) for scene in scenes)


def _check_band(suite: str, duration: int, language: str, scenes: list[dict]) -> int:
    total = _words(scenes)
    low, high = WORD_BANDS[(suite, duration, language)]
    if not low <= total <= high:
        raise ValueError(
            f"{case_id(suite, duration, language)}: narration is {total} words, "
            f"outside the calibrated band {low}-{high} for a {duration}s {language} case. "
            "Adjust the fixture text (see scripts/phase8_cases.py docstring).")
    return total


# ---------------------------------------------------------------------------
# General Shorts: reviewed scripts for the unified controller (9:16, physics).
# ---------------------------------------------------------------------------

def _short_scene(say: str, caption: str, label: str, image: str, keywords: list[str]) -> dict:
    return {"say": say, "caption": caption, "label": label, "image": image, "keywords": keywords}


SHORTS_SCRIPTS: dict[tuple[int, str], dict] = {
    (30, "english"): {
        "title": "How a transformer changes voltage: the short version",
        "scenes": [
            _short_scene("A transformer has two separate coils of copper wire wrapped around one shared iron core. No battery is involved.",
                         "Two coils share one iron core.", "Two coils",
                         "copper coils around an iron core close up", ["transformer coil", "copper wire"]),
            _short_scene("Alternating current in the first coil creates a magnetic field that keeps changing direction every cycle, fifty or sixty times each second.",
                         "Changing current, changing field.", "Magnetic field",
                         "magnetic field lines around a coil", ["magnetic field", "electric current"]),
            _short_scene("That changing field induces a voltage in the second coil, set purely by its number of turns. This is Faraday's law in action.",
                         "The field induces voltage in coil two.", "Induction",
                         "electrician testing transformer coils in a bright electronics workshop", ["electrician workshop testing", "transformer repair"]),
            _short_scene("More turns mean more induced voltage, and fewer turns mean less. That simple ratio sets the output voltage, and engineers rely on it daily.",
                         "Turns ratio sets the voltage.", "Turns ratio",
                         "electrician wrapping copper wire around a transformer core in a workshop",
                         ["copper wire wrapping", "electrician workshop"]),
        ],
    },
    (60, "english"): {
        "title": "How a transformer changes voltage",
        "scenes": [
            _short_scene("A transformer moves electrical energy between two circuits using only a changing magnetic field, and it has no moving parts at all, which makes it remarkably reliable over decades of daily service.",
                         "Energy moves without moving parts.", "No moving parts",
                         "transformer on electricity pylon at sunset", ["transformer", "power lines"]),
            _short_scene("The first coil, called the primary, connects to an alternating current supply whose direction reverses many times every second, usually fifty or sixty times, following the rhythm of the grid.",
                         "The primary coil reverses constantly.", "Primary coil",
                         "electrical coil connected to power source", ["primary coil", "alternating current"]),
            _short_scene("Each reversal grows and collapses the magnetic field inside the shared iron core, and the iron guides that field into the second coil, concentrating nearly all of it along the core path.",
                         "The core guides the changing field.", "Iron core",
                         "iron core inside transformer close up", ["iron core", "transformer"]),
            _short_scene("Whenever the field changes through the second coil, a voltage is induced there, exactly as Faraday described in eighteen thirty one, in one of the most consequential experiments in physics.",
                         "Faraday's induction principle.", "Induction",
                         "magnet moving through a copper coil, science experiment", ["magnet coil experiment", "electromagnetic induction"]),
            _short_scene("If the second coil has twice as many turns, the induced voltage doubles, because every turn adds its own small voltage to the total, turn after turn, all the way around.",
                         "Double the turns, double the voltage.", "Turns double",
                         "coil with many turns of copper wire", ["copper coil turns", "induced voltage"]),
            _short_scene("That is how grids raise voltage for efficient transmission, then lower it again before electricity safely reaches your home, ready to power everyday appliances and lighting.",
                         "Raised for travel, lowered for homes.", "The grid",
                         "electricity transmission lines over landscape", ["power transmission", "electricity grid"]),
        ],
    },
    (30, "hindi"): {
        "title": "ट्रांसफार्मर वोल्टेज कैसे बदलता है: संक्षिप्त संस्करण",
        "scenes": [
            _short_scene("ट्रांसफार्मर में ताँबे के तार की दो अलग-अलग कुंडलियाँ एक साझा लोहे के कोर पर लिपटी होती हैं।",
                         "दो कुंडलियाँ, एक साझा कोर।", "दो कुंडलियाँ",
                         "copper coils around an iron core close up", ["transformer coil", "copper wire"]),
            _short_scene("पहली कुंडली में बहती बदलती धारा दिशा बदलता चुंबकीय क्षेत्र बनाती है, जो हर पल बदलता रहता है।",
                         "बदलती धारा, बदलता क्षेत्र।", "चुंबकीय क्षेत्र",
                         "magnetic field lines around a coil", ["magnetic field", "electric current"]),
            _short_scene("वही बदलता क्षेत्र दूसरी कुंडली में वोल्टेज उत्पन्न करता है, जिसका मान उसके चक्करों की संख्या से तय होता है।",
                         "क्षेत्र दूसरी कुंडली में वोल्टेज बनाता है।", "प्रेरण",
                         "electrician testing transformer coils in a bright electronics workshop", ["electrician workshop testing", "transformer repair"]),
            _short_scene("चक्कर ज्यादा हों तो उत्पन्न वोल्टेज ज्यादा, कम हों तो कम। यही अनुपात आउटपुट तय करता है।",
                         "चक्करों का अनुपात वोल्टेज तय करता है।", "चक्कर अनुपात",
                         "electrician wrapping copper wire around a transformer core in a workshop",
                         ["copper wire wrapping", "electrician workshop"]),
        ],
    },
    (60, "hindi"): {
        "title": "ट्रांसफार्मर वोल्टेज कैसे बदलता है",
        "scenes": [
            _short_scene("ट्रांसफार्मर दो परिपथों के बीच विद्युत ऊर्जा केवल बदलते चुंबकीय क्षेत्र से पहुंचाता है, और इसमें कोई गतिशील पुर्जा होता ही नहीं है।",
                         "बिना गतिशील पुर्जों के ऊर्जा स्थानांतरण।", "कोई गतिशील पुर्जा नहीं",
                         "transformer on electricity pylon at sunset", ["transformer", "power lines"]),
            _short_scene("पहली कुंडली, जिसे प्राथमिक कहते हैं, ऐसे प्रत्यावर्ती धारा स्रोत से जुड़ती है जिसकी दिशा हर सेकंड में कई बार बदलती है।",
                         "प्राथमिक कुंडली लगातार दिशा बदलती है।", "प्राथमिक कुंडली",
                         "electrical coil connected to power source", ["primary coil", "alternating current"]),
            _short_scene("हर बदलाव साझा लोहे के कोर के भीतर चुंबकीय क्षेत्र को बढ़ाता और घटाता है, और लोहा उस क्षेत्र को दूसरी कुंडली तक पहुंचाता है।",
                         "कोर बदलते क्षेत्र को आगे बढ़ाता है।", "लोहे का कोर",
                         "iron core inside transformer close up", ["iron core", "transformer"]),
            _short_scene("जब भी क्षेत्र दूसरी कुंडली के आरपार बदलता है, वहाँ वोल्टेज उत्पन्न होता है, ठीक वैसा ही जैसा फैराडे ने अठारह सौ इकतीस में बताया था।",
                         "फैराडे का प्रेरण सिद्धांत।", "प्रेरण",
                         "magnet moving through a copper coil, science experiment", ["magnet coil experiment", "electromagnetic induction"]),
            _short_scene("दूसरी कुंडली में चक्कर दुगुने हों तो उत्पन्न वोल्टेज भी दुगुना हो जाता है, क्योंकि हर चक्कर अपना छोटा वोल्टेज कुल में जोड़ता है।",
                         "चक्कर दुगुने, वोल्टेज दुगुना।", "दुगुने चक्कर",
                         "coil with many turns of copper wire", ["copper coil turns", "induced voltage"]),
            _short_scene("इसीलिए ग्रिड पहले वोल्टेज बढ़ाकर बिजली दूर भेजता है, फिर घरों तक पहुंचने से पहले उसे वापस घटा देता है।",
                         "यात्रा के लिए बढ़ा, घरों के लिए घटा।", "विद्युत ग्रिड",
                         "electricity transmission lines over landscape", ["power transmission", "electricity grid"]),
        ],
    },
    (30, "hinglish"): {
        "title": "Transformer voltage kaise badalta hai: short version",
        "scenes": [
            _short_scene("Transformer में ताँबे के तार की दो अलग-अलग coils एक साझे लोहे के core पर लिपटी होती हैं।",
                         "Do coils, ek saajha core.", "Do coils",
                         "two copper coils wrapped around a shared iron core, close up photograph", ["transformer coil", "copper wire"]),
            _short_scene("पहली coil में बहती बदलती हुई current दिशा बदलता हुआ magnetic field बनाती है, जो हर पल बदलता रहता है।",
                         "Badalti current, badalta field.", "Magnetic field",
                         "magnetic field lines around a coil", ["magnetic field", "electric current"]),
            _short_scene("वही बदलता हुआ field दूसरी coil में voltage पैदा करता है, और उसका मान उसके turns की गिनती तय करता है।",
                         "Field dusri coil mein voltage banata hai.", "Induction",
                         "electrician testing transformer coils in a bright electronics workshop", ["electrician workshop testing", "transformer repair"]),
            _short_scene("Turns ज्यादा हों तो voltage ज्यादा, कम हों तो कम। यही ratio output voltage तय करता है।",
                         "Turns ka ratio voltage tay karta hai.", "Turns ratio",
                         "electrician wrapping copper wire around a transformer core in a workshop",
                         ["copper wire wrapping", "electrician workshop"]),
        ],
    },
    (60, "hinglish"): {
        "title": "Transformer voltage kaise badalta hai",
        "scenes": [
            _short_scene("Transformer दो circuits के बीच electrical energy सिर्फ बदलते हुए magnetic field से पहुंचाता है, और इसमें कोई हिलता हुआ हिस्सा होता ही नहीं है।",
                         "Bina hile hisse ke energy transfer.", "Koi hilta hissa nahi",
                         "transformer on electricity pylon at sunset", ["transformer", "power lines"]),
            _short_scene("पहली coil, जिसे primary कहते हैं, ऐसे alternating current source से जुड़ती है जिसका current हर second में कई बार दिशा बदलता है।",
                         "Primary coil lagatar disha badalti hai.", "Primary coil",
                         "electrical coil connected to power source", ["primary coil", "alternating current"]),
            _short_scene("हर बदलाव साझे लोहे के core के अंदर magnetic field को बढ़ाता और घटाता है, और लोहा उस field को दूसरी coil तक पहुंचाता है।",
                         "Core badalte field ko aage badhata hai.", "Lohe ka core",
                         "iron core inside transformer close up", ["iron core", "transformer"]),
            _short_scene("जब भी field दूसरी coil के through बदलता है, वहाँ voltage induce होता है, बिल्कुल वैसा ही जैसा Faraday ने अठारह सौ इकतीस में बताया था।",
                         "Faraday ka induction siddhant.", "Induction",
                         "magnet moving through a copper coil, science experiment", ["magnet coil experiment", "electromagnetic induction"]),
            _short_scene("दूसरी coil में turns दुगने हों तो induced voltage भी दुगना हो जाता है, क्योंकि हर turn अपना छोटा voltage total में जोड़ देता है।",
                         "Turns dugne, voltage dugna.", "Dugne turns",
                         "coil with many turns of copper wire", ["copper coil turns", "induced voltage"]),
            _short_scene("इसीलिए power grid पहले voltage बढ़ा कर बिजली दूर भेजता है, फिर घरों तक पहुंचने से पहले उसे वापस घटा देता है।",
                         "Yatra ke liye badha, gharon ke liye ghata.", "Power grid",
                         "electricity transmission lines over landscape", ["power transmission", "electricity grid"]),
        ],
    },
}


def shorts_case(duration: int, language: str, out_dir: str | Path) -> dict:
    """Write reviewed_script.json + controller request.json for one Shorts case."""
    fixture = SHORTS_SCRIPTS[(duration, language)]
    scenes = fixture["scenes"]
    words = _check_band("SH", duration, language, scenes)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    script = {
        "title": fixture["title"],
        "hook": "Two coils, one changing field",
        "category": "physics",
        "scenes": scenes,
    }
    (out / "reviewed_script.json").write_text(
        json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    request = {
        "schema_version": 2,
        "topic": fixture["title"],
        "production_mode": "general_educational_short",
        "content_type": "general_short",
        "language": language,
        "target_duration_seconds": duration,
        "audience": "electronics beginners",
        "visual_style": "clean educational",
        "aspect_ratio": "9:16",
        "narration": {"voice_gender": "male", "provider": "edge"},
        "quality": {"require_captions": True, "min_quality": "PASS"},
        "output_destination": str(out),
        "publishing_policy": "review_only",
        "inputs": {"reviewed_script": "reviewed_script.json"},
    }
    (out / "request.json").write_text(
        json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"case": case_id("SH", duration, language), "words": words,
            "scenes": len(scenes), "out": str(out)}


# ---------------------------------------------------------------------------
# Daily News: evidence packet + script draft for prepare_news_short_assets.
# ---------------------------------------------------------------------------

NEWS_SOURCES = [
    {"source_id": "S1", "title": "Acceptance fixture: regional weather bulletin",
     "publisher": "Fixture Meteorological Service", "url": "https://example.org/phase8/weather-bulletin"},
    {"source_id": "S2", "title": "Acceptance fixture: wire agency corroboration",
     "publisher": "Fixture Wire Service", "url": "https://example.org/phase8/wire-report"},
]

NEWS_FACTS = [
    "The southwest monsoon arrived over the Kerala coast ahead of its usual date in this acceptance fixture.",
    "Meteorologists forecast heavy rainfall bands along the western coastal districts for the next forty eight hours.",
    "Disaster management authorities advised fishing communities to stay off the sea during rough conditions.",
]


def _news_scene(say: str, caption: str, image: str, keywords: list[str], refs: list[str]) -> dict:
    return {"say": say, "caption": caption, "image": image, "keywords": keywords, "source_ids": refs}


NEWS_SCENES: dict[tuple[int, str], list[dict]] = {
    (30, "english"): [
        _news_scene("The southwest monsoon has arrived over the Kerala coast, several days ahead of its usual seasonal date this year, officials confirmed on Sunday.",
                    "Monsoon arrives early", "monsoon rain clouds over a green tropical coastline, aerial view",
                    ["monsoon rain coastline", "rain clouds ocean"], ["S1"]),
        _news_scene("Weather officials expect bands of heavy rainfall across western coastal districts over the next forty eight hours across the region, they said today.",
                    "Heavy rain expected", "heavy rain falling on a coastal town street",
                    ["heavy rain street", "monsoon downpour"], ["S1"]),
        _news_scene("Fishing communities have been advised to stay off the sea while gusty winds and rough waves continue along the exposed coast today.",
                    "Fishermen advised to stay ashore", "fishing boats in a harbor in stormy seas",
                    ["fishing boats harbor", "rough sea waves"], ["S2"]),
        _news_scene("Farmers in the rain belt welcome the early onset, even as city teams clear drains and prepare relief shelters for nearby residents.",
                    "Farmers welcome early rains", "farmers working in green paddy fields in rain",
                    ["paddy field rain", "farmer monsoon"], ["S2"]),
    ],
    (60, "english"): [
        _news_scene("The southwest monsoon has arrived over the Kerala coast, several days ahead of its usual seasonal date, the weather office announced on Sunday.",
                    "Monsoon arrives early", "monsoon rain clouds over a green tropical coastline, aerial view",
                    ["monsoon rain coastline", "rain clouds ocean"], ["S1"]),
        _news_scene("Satellite images show a strong cloud band advancing steadily inland, signalling a vigorous and widespread onset across the western coastal districts this week.",
                    "Strong cloud band advancing", "satellite view of monsoon cloud system over ocean",
                    ["monsoon clouds satellite", "storm cloud ocean"], ["S1"]),
        _news_scene("Forecasters expect heavy to very heavy rainfall in several districts over the next forty eight hours, with gusty winds reaching high speeds.",
                    "Heavy rain forecast", "heavy rain falling on a coastal town street",
                    ["heavy rain street", "monsoon downpour"], ["S1"]),
        _news_scene("Fishing communities have been advised to suspend operations at sea while rough waves and strong winds continue along the coastline.",
                    "Fishermen advised to stay ashore", "fishing boats in a harbor in stormy seas",
                    ["fishing boats harbor", "rough sea waves"], ["S2"]),
        _news_scene("Disaster management teams in the rain belt have cleared drains, checked shelters and kept relief supplies ready for any emergency.",
                    "Relief teams on standby", "workers clearing a flooded drain in a town",
                    ["flood relief workers", "town drain"], ["S2"]),
        _news_scene("Farmers welcomed the early rains for sowing, while commuters in coastal cities braced for waterlogged roads and slower evening traffic.",
                    "Farmers welcome early rains", "farmers working in green paddy fields in rain",
                    ["paddy field rain", "farmer monsoon"], ["S2"]),
    ],
    (30, "hindi"): [
        _news_scene("दक्षिण-पश्चिम मानसून केरल तट पर पहुंच गया है, और इस वर्ष यह अपने सामान्य समय से कई दिन पहले आया है।",
                    "मानसून जल्दी आया", "monsoon rain clouds over a green tropical coastline, aerial view",
                    ["monsoon rain coastline", "rain clouds ocean"], ["S1"]),
        _news_scene("मौसम विभाग के अनुसार अगले अड़तालीस घंटों में पश्चिमी तटीय जिलों में भारी बारिश के आसार हैं।",
                    "भारी बारिश का अनुमान", "heavy rain falling on a coastal town street",
                    ["heavy rain street", "monsoon downpour"], ["S1"]),
        _news_scene("मछुआरा समुदायों को सलाह दी गई है कि तेज हवाओं और ऊंची लहरों के बीच समुद्र में न जाएँ।",
                    "मछुआरों को तट पर रहने की सलाह", "fishing boats in a harbor in stormy seas",
                    ["fishing boats harbor", "rough sea waves"], ["S2"]),
        _news_scene("बारिश क्षेत्र के किसान जल्दी हुई इस शुरुआत का स्वागत कर रहे हैं, जबकि नगर टीमें नालियाँ साफ कर रही हैं।",
                    "किसानों ने जल्दी वर्षा का स्वागत किया", "farmers working in green paddy fields in rain",
                    ["paddy field rain", "farmer monsoon"], ["S2"]),
    ],
    (60, "hindi"): [
        _news_scene("दक्षिण-पश्चिम मानसून केरल तट पर पहुंच गया है, और मौसम कार्यालय ने रविवार को घोषणा की कि यह इस वर्ष सामान्य तिथि से कई दिन पहले आया है।",
                    "मानसून जल्दी आया", "monsoon rain clouds over a green tropical coastline, aerial view",
                    ["monsoon rain coastline", "rain clouds ocean"], ["S1"]),
        _news_scene("उपग्रह तस्वीरों में एक मजबूत बादलों की पट्टी भीतर की ओर बढ़ती दिख रही है, जो इस सप्ताह पश्चिमी तटीय जिलों में सशक्त शुरुआत का संकेत है।",
                    "मजबूत बादल पट्टी आगे बढ़ रही है", "satellite view of monsoon cloud system over ocean",
                    ["monsoon clouds satellite", "storm cloud ocean"], ["S1"]),
        _news_scene("पूर्वानुमानकर्ताओं के अनुसार अगले अड़तालीस घंटों में कई जिलों में भारी से बहुत भारी बारिश और तेज हवाओं की संभावना है।",
                    "भारी बारिश का पूर्वानुमान", "heavy rain falling on a coastal town street",
                    ["heavy rain street", "monsoon downpour"], ["S1"]),
        _news_scene("मछुआरा समुदायों को सलाह दी गई है कि तट के साथ ऊंची लहरें और तेज हवाएं जारी रहने तक समुद्र में जाना स्थगित रखें।",
                    "मछुआरों को तट पर रहने की सलाह", "fishing boats in a harbor in stormy seas",
                    ["fishing boats harbor", "rough sea waves"], ["S2"]),
        _news_scene("बारिश क्षेत्र में आपदा प्रबंधन टीमों ने नालियाँ साफ की हैं, आश्रय स्थलों की जाँच की है और राहत सामग्री तैयार रखी है।",
                    "राहत टीमें तैयार", "workers clearing a flooded drain in a town",
                    ["flood relief workers", "town drain"], ["S2"]),
        _news_scene("जल्दी हुई वर्षा का किसानों ने बुवाई के लिए स्वागत किया, जबकि तटीय शहरों में यात्रियों को भरे हुए रास्तों और धीमी शाम की यातायात का सामना करना पड़ेगा।",
                    "किसानों ने जल्दी वर्षा का स्वागत किया", "farmers working in green paddy fields in rain",
                    ["paddy field rain", "farmer monsoon"], ["S2"]),
    ],
    (30, "hinglish"): [
        _news_scene("Southwest monsoon Kerala coast पर पहुंच गया है, और इस साल यह अपनी आम मौसम तारीख से कई दिन पहले आया है।",
                    "Monsoon jaldi aaya", "monsoon rain clouds over a green tropical coastline, aerial view",
                    ["monsoon rain coastline", "rain clouds ocean"], ["S1"]),
        _news_scene("मौसम विभाग के अनुसार अगले अड़तालीस घंटों में पश्चिमी तटीय जिलों में भारी बारिश के आसार हैं।",
                    "Bhaari baarish ka anumaan", "heavy rain falling on a coastal town street",
                    ["heavy rain street", "monsoon downpour"], ["S1"]),
        _news_scene("मछुआरा समुदायों को सलाह दी गई है कि तेज हवाओं और ऊंची लहरों के बीच समुद्र में न जाएँ।",
                    "Machhuaaron ko kinaare par rehne ki salaah", "fishing boats in a harbor in stormy seas",
                    ["fishing boats harbor", "rough sea waves"], ["S2"]),
        _news_scene("बारिश क्षेत्र के किसान जल्दी आई इस शुरुआत का स्वागत कर रहे हैं, जबकि नगर टीमें नालियाँ साफ कर रही हैं।",
                    "Kisaanon ne jaldi baarish ka swaagat kiya", "farmers working in green paddy fields in rain",
                    ["paddy field rain", "farmer monsoon"], ["S2"]),
    ],
    (60, "hinglish"): [
        _news_scene("Southwest monsoon Kerala coast पर पहुंच गया है, और मौसम कार्यालय ने रविवार को घोषणा की कि यह इस साल आम तारीख से कई दिन पहले आया है।",
                    "Monsoon jaldi aaya", "monsoon rain clouds over a green tropical coastline, aerial view",
                    ["monsoon rain coastline", "rain clouds ocean"], ["S1"]),
        _news_scene("उपग्रह तस्वीरों में एक मजबूत बादलों की पट्टी अंदर की ओर बढ़ती दिख रही है, जो इस हफ्ते पश्चिमी तटीय जिलों में सशक्त शुरुआत का संकेत है।",
                    "Mazboot baadal patti aage badh rahi hai", "satellite view of monsoon cloud system over ocean",
                    ["monsoon clouds satellite", "storm cloud ocean"], ["S1"]),
        _news_scene("पूर्वानुमानकर्ताओं के अनुसार अगले अड़तालीस घंटों में कई जिलों में भारी से बहुत भारी बारिश और तेज हवाओं की संभावना है।",
                    "Bhaari baarish ka purvaanumaan", "heavy rain falling on a coastal town street",
                    ["heavy rain street", "monsoon downpour"], ["S1"]),
        _news_scene("मछुआरा समुदायों को सलाह दी गई है कि तट के साथ ऊंची लहरें और तेज हवाएं जारी रहने तक समुद्र में जाना स्थगित रखें।",
                    "Machhuaaron ko kinaare par rehne ki salaah", "fishing boats in a harbor in stormy seas",
                    ["fishing boats harbor", "rough sea waves"], ["S2"]),
        _news_scene("बारिश क्षेत्र में आपदा प्रबंधन टीमों ने नालियाँ साफ की हैं, आश्रय स्थलों की जाँच की है और राहत सामग्री तैयार रखी है।",
                    "Raahat teamein taiyaar", "workers clearing a flooded drain in a town",
                    ["flood relief workers", "town drain"], ["S2"]),
        _news_scene("जल्दी हुई वर्षा का किसानों ने बुवाई के लिए स्वागत किया, जबकि तटीय शहरों में यात्रियों को भरे हुए रास्तों और धीमी शाम की यातायात का सामना करना पड़ेगा।",
                    "Kisaanon ne jaldi baarish ka swaagat kiya", "farmers working in green paddy fields in rain",
                    ["paddy field rain", "farmer monsoon"], ["S2"]),
    ],
}

NEWS_TITLES = {
    "english": "Early monsoon onset brings heavy rain alert on the west coast",
    "hindi": "मानसून की जल्दी शुरुआत, पश्चिमी तट पर भारी बारिश का अलर्ट",
    "hinglish": "Monsoon ki jaldi shuruaat, paschimi tat par bhaari baarish ka alert",
}


def news_case(duration: int, language: str, out_dir: str | Path) -> dict:
    """Write reviewed_story.json + shorts_script_draft.json for one Daily News case."""
    scenes = NEWS_SCENES[(duration, language)]
    words = _check_band("NW", duration, language, scenes)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    packet = {
        "review_status": "approved",
        "story_id": f"phase8-monsoon-{duration}-{language}",
        "story_title": NEWS_TITLES[language],
        "language": language,
        "sources": NEWS_SOURCES,
        "verified_facts": NEWS_FACTS,
    }
    (out / "reviewed_story.json").write_text(
        json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8")
    draft = {
        "target_duration_seconds": duration,
        "editorial_status": "draft_requires_human_script_and_visual_review",
        "title": NEWS_TITLES[language],
        "language": language,
        "scenes": scenes,
    }
    (out / "shorts_script_draft.json").write_text(
        json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"case": case_id("NW", duration, language), "words": words,
            "scenes": len(scenes), "out": str(out)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("shorts", "news"), required=True)
    parser.add_argument("--duration", type=int, choices=DURATIONS, required=True)
    parser.add_argument("--language", choices=LANGUAGES, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    summary = (shorts_case(args.duration, args.language, args.out) if args.suite == "shorts"
               else news_case(args.duration, args.language, args.out))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
