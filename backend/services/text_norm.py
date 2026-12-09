"""Turn free text into comparable words, for English, Hindi (Devanagari) and Hinglish.

Used by the emergency check and the answer guard. Python's `\\w` and `\\b` do not treat Devanagari
vowel signs as letters, so matching is done on word lists made here, never with those.
"""

import re
import unicodedata
from collections.abc import Sequence

_NUKTA = chr(0x093C)
_CHANDRABINDU = chr(0x0901)
_ANUSVARA = chr(0x0902)
_APOSTROPHES = {chr(c) for c in (0x27, 0x2019, 0x2018, 0x60, 0xB4)}


# Look-alike letters from other scripts (Cyrillic, Greek), as code points. They are folded to Latin
# so that a peanut written with a Cyrillic "e" is still "peanut".
_CYRILLIC: tuple[int, ...] = (0x430, 0x435, 0x43E, 0x440, 0x441, 0x445, 0x443, 0x456, 0x458)
_CYRILLIC += (0x455, 0x501, 0x43A, 0x43C, 0x442)
_GREEK = (0x3B1, 0x3BF, 0x3BD, 0x3B5, 0x3B9, 0x3C4, 0x3C1, 0x3BA)
_LOOKALIKES = {
    **{chr(c): ch for c, ch in zip(_CYRILLIC, "aeopcxyijsdkmt", strict=True)},
    **{chr(c): ch for c, ch in zip(_GREEK, "aovei" + "tpk", strict=True)},
}


def _fold(char: str) -> str:
    """Latin letters lose accents; look-alike letters become Latin. Devanagari is left alone."""
    if char in _LOOKALIKES:
        return _LOOKALIKES[char]
    if 0xC0 <= ord(char) < 0x250:
        return "".join(
            c for c in unicodedata.normalize("NFD", char) if not unicodedata.combining(c)
        )
    return char


def _kind(char: str) -> str:
    category = unicodedata.category(char)
    if category == "Nd":
        return "digit"
    if category[0] in "LM":
        return "letter"
    return "other"


def words(text: str) -> list[str]:
    """Lower-case words and numbers. Digits and letters are split ("10mg" -> "10", "mg").

    Zero-width characters and apostrophes are removed (so "can't" is "cant"), Devanagari digits
    become 0-9, and the nukta is dropped so "ज़" and "ज" are alike.
    """
    out: list[str] = []
    current: list[str] = []
    current_kind = ""

    def flush() -> None:
        nonlocal current, current_kind
        if current:
            out.append("".join(current))
        current, current_kind = [], ""

    for raw in unicodedata.normalize("NFKC", text).casefold():
        if unicodedata.category(raw) == "Cf" or raw in _APOSTROPHES or raw == _NUKTA:
            continue
        char = _fold(_ANUSVARA if raw == _CHANDRABINDU else raw)
        kind = _kind(char)
        if kind == "digit":
            char = str(unicodedata.digit(char, 0))
        if kind == "other":
            flush()
            continue
        if kind != current_kind:
            flush()
            current_kind = kind
        current.append(char)
    flush()
    return out


def contains_run(haystack: Sequence[str], needle: Sequence[str]) -> bool:
    """True when `needle` appears in `haystack` as consecutive words."""
    n = len(needle)
    if n == 0 or n > len(haystack):
        return False
    first = needle[0]
    return any(
        haystack[i] == first and list(haystack[i : i + n]) == list(needle)
        for i in range(len(haystack) - n + 1)
    )


def stem(word: str) -> str:
    """A crude plural remover: peanuts -> peanut, tomatoes -> tomato, but not 'glass' or 'rice'."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("oes", "ches", "shes", "xes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def numbers(text: str) -> list[str]:
    """Whole numbers as written, with thousands commas removed: "4,000" -> "4000", "0.8" -> "0.8".
    Devanagari and full-width digits count."""
    plain = "".join(
        str(unicodedata.digit(c, 0)) if unicodedata.category(c) == "Nd" else c
        for c in unicodedata.normalize("NFKC", text)
    )
    return [n.rstrip(".,").replace(",", "") for n in _NUMBER.findall(plain)]
