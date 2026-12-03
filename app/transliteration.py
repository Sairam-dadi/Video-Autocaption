from __future__ import annotations

import re
from dataclasses import dataclass

TELUGU_RANGE_RE = re.compile(r"[\u0C00-\u0C7F]")

# Independent vowels
VOWELS: dict[str, str] = {
    "\u0C05": "a",    # అ
    "\u0C06": "aa",   # ఆ
    "\u0C07": "i",    # ఇ
    "\u0C08": "ee",   # ఈ
    "\u0C09": "u",    # ఉ
    "\u0C0A": "oo",   # ఊ
    "\u0C0B": "ru",   # ఋ
    "\u0C60": "roo",  # ౠ
    "\u0C0C": "lu",   # ఌ
    "\u0C0E": "e",    # ఎ
    "\u0C0F": "e",    # ఏ
    "\u0C10": "ai",   # ఐ
    "\u0C12": "o",    # ఒ
    "\u0C13": "o",    # ఓ
    "\u0C14": "au",   # ఔ
}

# Vowel signs (matras)
MATRAS: dict[str, str] = {
    "\u0C3E": "aa",   # ా
    "\u0C3F": "i",    # ి
    "\u0C40": "ee",   # ీ
    "\u0C41": "u",    # ు
    "\u0C42": "oo",   # ూ
    "\u0C43": "ru",   # ృ
    "\u0C44": "roo",  # ౄ
    "\u0C46": "e",    # ె
    "\u0C47": "e",    # ే
    "\u0C48": "ai",   # ై
    "\u0C4A": "o",    # ొ
    "\u0C4B": "o",    # ో
    "\u0C4C": "au",   # ౌ
}

# Consonants (base consonant sound without inherent 'a')
CONSONANTS: dict[str, str] = {
    "\u0C15": "k",    # క
    "\u0C16": "kh",   # ఖ
    "\u0C17": "g",    # గ
    "\u0C18": "gh",   # ఘ
    "\u0C19": "ng",   # ఙ
    "\u0C1A": "ch",   # చ
    "\u0C1B": "chh",  # ఛ
    "\u0C1C": "j",    # జ
    "\u0C1D": "jh",   # ఝ
    "\u0C1E": "ny",   # ఞ
    "\u0C1F": "t",    # ట
    "\u0C20": "th",   # ఠ
    "\u0C21": "d",    # డ
    "\u0C22": "dh",   # ఢ
    "\u0C23": "n",    # ణ
    "\u0C24": "th",   # త
    "\u0C25": "th",   # థ
    "\u0C26": "d",    # ద
    "\u0C27": "dh",   # ధ
    "\u0C28": "n",    # న
    "\u0C2A": "p",    # ప
    "\u0C2B": "ph",   # ఫ
    "\u0C2C": "b",    # బ
    "\u0C2D": "bh",   # భ
    "\u0C2E": "m",    # మ
    "\u0C2F": "y",    # య
    "\u0C30": "r",    # ర
    "\u0C31": "r",    # ఱ
    "\u0C32": "l",    # ల
    "\u0C33": "l",    # ళ
    "\u0C34": "zh",   # ఴ
    "\u0C35": "v",    # వ
    "\u0C36": "sh",   # శ
    "\u0C37": "sh",   # ష
    "\u0C38": "s",    # స
    "\u0C39": "h",    # హ
}

LABIAL_CONSONANTS = {"\u0C2A", "\u0C2B", "\u0C2C", "\u0C2D", "\u0C2E"}
DIGITS: dict[str, str] = {chr(0x0C66 + i): str(i) for i in range(10)}
VIRAMA = "\u0C4D"
ANUSVARA = "\u0C02"
VISARGA = "\u0C03"
CHANDRABINDU = "\u0C01"

# Common spoken Telugu/English loanword & frequent word normalizations
COMMON_PHONETIC_FIXES: dict[str, str] = {
    "kalejee": "college",
    "kaalej": "college",
    "kalej": "college",
    "kalejiki": "college ki",
    "kaalejiki": "college ki",
    "iskool": "school",
    "skool": "school",
    "tyoochan": "tuition",
    "frend": "friend",
    "frends": "friends",
    "veediyo": "video",
    "veediyoo": "video",
    "chaanal": "channel",
    "chaanel": "channel",
    "sabsakraib": "subscribe",
    "namaskaaram": "namaskaram",
    "dhanyavaadaalu": "dhanyavadalu",
    "elaa": "ela",
    "unnaaru": "unnaru",
    "velthunnaanu": "velthunnanu",
    "chepthunnaanu": "chepthunnanu",
}


def contains_telugu_script(text: str) -> bool:
    return bool(text and TELUGU_RANGE_RE.search(text))


@dataclass
class TransliterationResult:
    raw_text: str
    romanized_text: str
    transliteration_applied: bool


def _transliterate_telugu_word(word: str) -> str:
    out: list[str] = []
    n = len(word)
    i = 0
    while i < n:
        ch = word[i]
        if ch in VOWELS:
            out.append(VOWELS[ch])
            i += 1
        elif ch in CONSONANTS:
            base = CONSONANTS[ch]
            nxt = word[i + 1] if i + 1 < n else ""
            if nxt == VIRAMA:
                out.append(base)
                i += 2
            elif nxt in MATRAS:
                out.append(base + MATRAS[nxt])
                i += 2
            else:
                # Inherent 'a'
                out.append(base + "a")
                i += 1
        elif ch == ANUSVARA:
            nxt = word[i + 1] if i + 1 < n else ""
            if not nxt or nxt in LABIAL_CONSONANTS or not TELUGU_RANGE_RE.match(nxt):
                out.append("m")
            else:
                out.append("n")
            i += 1
        elif ch == VISARGA:
            out.append("h")
            i += 1
        elif ch == CHANDRABINDU:
            out.append("n")
            i += 1
        elif ch in DIGITS:
            out.append(DIGITS[ch])
            i += 1
        elif ch in MATRAS or ch == VIRAMA:
            i += 1
        else:
            out.append(ch)
            i += 1

    result = "".join(out)
    # Apply colloquial loanword/phonetic cleanup where applicable
    lower = result.lower()
    if lower in COMMON_PHONETIC_FIXES:
        result = COMMON_PHONETIC_FIXES[lower]
    return result


def transliterate_telugu_to_roman(text: str) -> TransliterationResult:
    """
    Convert Telugu script (U+0C00-U+0C7F) into readable Romanized Telugu.
    Preserves non-Telugu words, punctuation, and spacing.
    """
    if not text:
        return TransliterationResult(raw_text="", romanized_text="", transliteration_applied=False)

    if not contains_telugu_script(text):
        return TransliterationResult(raw_text=text, romanized_text=text, transliteration_applied=False)

    tokens = re.findall(r"[\u0C00-\u0C7F]+|[^\u0C00-\u0C7F]+", text)
    converted_parts: list[str] = []
    for token in tokens:
        if TELUGU_RANGE_RE.search(token):
            converted_parts.append(_transliterate_telugu_word(token))
        else:
            converted_parts.append(token)

    romanized = "".join(converted_parts)
    romanized = re.sub(r"\s{2,}", " ", romanized).strip()
    return TransliterationResult(
        raw_text=text,
        romanized_text=romanized,
        transliteration_applied=True,
    )
