"""The languages a person speaks, and what to ask for when Whisper hears another one.

Whisper names the language of a recording before it writes it. For real Hindi speakers it said "Urdu" for
about one clip in four, and then wrote their Hindi in Urdu letters (docs/engineering-notes.md, "Only the
languages you speak"). With the list from Setup such an answer is asked for once more, in the language it must be.
"""

import re
from typing import Sequence

# Whisper's code and name of each language, and the locale that Gemini's documentation lists for it
# (ai.google.dev/gemini-api/docs/transcribe, December 2026). "-": Gemini lists none.
_TABLE = """
af Afrikaans af-ZA, am Amharic am-ET, ar Arabic ar-EG, as Assamese as-IN, az Azerbaijani az-AZ, ba Bashkir -,
be Belarusian be-BY, bg Bulgarian bg-BG, bn Bengali bn-IN, bo Tibetan -, br Breton -, bs Bosnian bs-BA,
ca Catalan ca-ES, cs Czech cs-CZ, cy Welsh -, da Danish da-DK, de German de-DE, el Greek el-GR, en English en-US,
es Spanish es-US, et Estonian et-EE, eu Basque -, fa Persian fa-IR, fi Finnish fi-FI, fo Faroese -, fr French fr-FR,
gl Galician gl-ES, gu Gujarati gu-IN, ha Hausa ha-NG, haw Hawaiian -, he Hebrew he-IL, hi Hindi hi-IN,
hr Croatian hr-HR, ht Haitian Creole -, hu Hungarian hu-HU, hy Armenian hy-AM, id Indonesian id-ID,
is Icelandic is-IS, it Italian it-IT, ja Japanese ja-JP, jw Javanese jv-ID, ka Georgian ka-GE, kk Kazakh kk-KZ,
km Khmer km-KH, kn Kannada kn-IN, ko Korean ko-KR, la Latin -, lb Luxembourgish -, ln Lingala ln-CD, lo Lao -,
lt Lithuanian lt-LT, lv Latvian lv-LV, mg Malagasy -, mi Maori -, mk Macedonian mk-MK, ml Malayalam ml-IN,
mn Mongolian mn-MN, mr Marathi mr-IN, ms Malay ms-MY, mt Maltese mt-MT, my Myanmar my-MM, ne Nepali ne-NP,
nl Dutch nl-NL, nn Nynorsk -, no Norwegian nb-NO, oc Occitan -, pa Punjabi pa-IN, pl Polish pl-PL, ps Pashto -,
pt Portuguese pt-BR, ro Romanian ro-RO, ru Russian ru-RU, sa Sanskrit -, sd Sindhi sd-Arab-IN, si Sinhala -,
sk Slovak sk-SK, sl Slovenian sl-SI, sn Shona -, so Somali -, sq Albanian -, sr Serbian sr-RS, su Sundanese -,
sv Swedish sv-SE, sw Swahili sw-KE, ta Tamil -, te Telugu te-IN, tg Tajik tg-TJ, th Thai th-TH, tk Turkmen -,
tl Tagalog fil-PH, tr Turkish tr-TR, tt Tatar -, uk Ukrainian uk-UA, ur Urdu -, uz Uzbek uz-UZ, vi Vietnamese vi-VN,
yi Yiddish -, yo Yoruba -, yue Cantonese yue-Hant-HK, zh Chinese cmn-Hans-CN
"""
_OTHER_NAMES = {"bangla": "bn", "burmese": "my", "farsi": "fa", "filipino": "tl", "mandarin": "zh"}
_ROWS = [row.split() for row in _TABLE.split(",")]
NAMES = {code: " ".join(name) for code, *name, _ in _ROWS}
_LOCALES = {code: locale for code, *_, locale in _ROWS if locale != "-"}
# Every accepted word, in small letters, with Whisper's code for it.
CODES = {**{locale.split("-")[0]: code for code, locale in _LOCALES.items()},
         **{name.lower(): code for code, name in NAMES.items()}, **_OTHER_NAMES, **{code: code for code in NAMES}}
_CODE_SHAPE = re.compile(r"([a-z]{2,3})((?:-[a-z0-9]{2,8})*)", re.IGNORECASE)

# One spoken language in two alphabets. Whisper picks either name by chance.
_TWINS = {"hi": "ur", "ur": "hi"}


def code_of(value) -> str:
    """Whisper's code for a name, a code or a locale (``Hindi``, ``hi``, ``hi-IN``). Empty: not one of its languages."""
    word = str(value or "").strip().lower()
    shape = _CODE_SHAPE.fullmatch(word)
    return CODES.get(word) or (CODES.get(shape.group(1), "") if shape else "")


def is_code(value: str) -> bool:
    """True for anything written like a language code. Gemini knows some languages that Whisper does not."""
    return bool(_CODE_SHAPE.fullmatch(value))


def gemini_locale(value: str) -> str:
    """The locale to send to Gemini: a full locale as typed, else the documented one. Empty: Gemini lists none."""
    shape, code = _CODE_SHAPE.fullmatch(value), code_of(value)
    if shape and (shape.group(2) or not code):
        return value
    return _LOCALES.get(code, "")


def iso(code: str) -> str:
    """The code that a web service expects. Whisper alone writes Javanese "jw"."""
    return "jv" if code == "jw" else code


def same_speech(one: str, other: str) -> bool:
    """True for two names of one spoken language. Hindi and Urdu sound the same."""
    first, second = (code_of(name) or str(name or "").strip().lower() for name in (one, other))
    return first == second or _TWINS.get(first) == second


def better_fit(heard, spoken: Sequence[str]) -> str:
    """The listed language to ask for when Whisper heard one that is not listed. Empty: keep the answer.

    A language that is forced on other speech gives nonsense, so this names one only when no other listed one fits.
    """
    if not heard or len(spoken) < 2 or "" in spoken:
        return ""
    code = code_of(heard)
    if code in spoken:
        return ""
    twin = _TWINS.get(code)
    if twin in spoken:
        return twin
    # Whisper named real English right in all 90 test clips, so an odd name means another language.
    others = [language for language in spoken if language != "en"]
    return others[0] if len(others) == 1 else ""
