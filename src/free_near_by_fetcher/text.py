"""Clean-up of source-supplied names and prose, plus name matching keys."""

from __future__ import annotations

import html
import re
import unicodedata

# Christchurch prefixes site names with an asset code: "PRK_3537 - Cass Bay Playground".
_ASSET_CODE_PREFIX = re.compile(r"^(?:[A-Z]{2,4}_\d+\s*-\s*|T\d\s*[:-]?\s+|CHECK\s+(?=[A-Z][a-z]))")
_TAG = re.compile(r"<[^>]+>")
_BREAK = re.compile(r"<\s*(?:br|/p|/li)\s*/?>", re.IGNORECASE)
_MIN_SHOUTED_LETTERS = 5
_ACRONYMS = {"BMX", "DOC", "II", "III", "MTB", "NZ", "RSA", "SH1", "SH2", "WWI", "WWII", "YMCA"}
_LOWER_WORDS = {"and", "at", "in", "of", "on", "the", "to"}


# Words that say what kind of thing it is, not which one.
_KIND_WORDS = frozenset(
    "and area beach falls library memorial of park play playground public reserve scenic statue "
    "the toilet toilets track walk war waterfall".split()
)


def _title_word(word: str, is_first: bool) -> str:
    if word in _ACRONYMS:
        return word
    lowered = word.lower()
    if lowered in _LOWER_WORDS and not is_first:
        return lowered
    return re.sub(r"(^|[-/(\"])(\w)", lambda m: m[1] + m[2].upper(), lowered)


def clean_name(name: str) -> str:
    """Drop asset codes and council notes, and undo ALL-CAPS: ``PRK_1 - HARDINGS PARK`` -> ``Hardings Park``."""
    text = " ".join(_ASSET_CODE_PREFIX.sub("", name).split()).rstrip(" .,")
    letters = sum(c.isalpha() for c in text)
    if not text.isupper() or letters < _MIN_SHOUTED_LETTERS:
        return text
    return " ".join(_title_word(w, i == 0) for i, w in enumerate(text.split(" ")))


def plain_text(value: str) -> str:
    """Strip HTML tags and entities, keeping line breaks as sentence spacing."""
    text = _TAG.sub("", _BREAK.sub(", ", value))
    return " ".join(html.unescape(text).split()).strip(" ,")


def as_sentence(value: str) -> str:
    text = plain_text(value)
    return text[:1].upper() + text[1:]


def match_key(name: str) -> str:
    """Accent-, case- and punctuation-insensitive key: ``Te Mārua Res.`` -> ``te marua res``."""
    ascii_text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    without_marks = re.sub(r"['.]", "", ascii_text.lower())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", without_marks).split())


def is_similar_name(a: str, b: str) -> bool:
    """``Timaru Public Library`` ~ ``Timaru Library``; ``Narrowneck`` ~ ``Narrow Neck``.

    Both arguments are match keys.
    """
    if a.replace(" ", "") == b.replace(" ", ""):
        return True
    words_a, words_b = set(a.split()) - _KIND_WORDS, set(b.split()) - _KIND_WORDS
    return bool(words_a and words_b) and (words_a <= words_b or words_b <= words_a)
