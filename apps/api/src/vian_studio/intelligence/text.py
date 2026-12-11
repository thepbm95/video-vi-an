"""Vietnamese-safe text normalization.

`normalize_text` is what gets stored (transcripts, OCR): Unicode NFC, invisible format
characters removed, every whitespace run collapsed to one space, ends trimmed. Diacritics are
never removed: "Cá kho tộ" stays "Cá kho tộ" whether it arrived composed or decomposed.

`fold_diacritics` is a matching-only form (lowercase, marks stripped, "đ" -> "d") used for
lexical search; it is never written back over stored text.
"""

import re
import unicodedata

# Zero-width space/joiners, word joiner and BOM: invisible, but they split or glue words.
_INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿"))
_WORD = re.compile(r"\w+")


def normalize_text(text: str) -> str:
    composed = unicodedata.normalize("NFC", text).translate(_INVISIBLE)
    return " ".join(composed.split())


def fold_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", normalize_text(text).casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return unicodedata.normalize("NFC", stripped.replace("đ", "d"))


def tokens(text: str) -> list[str]:
    """Lowercase word tokens of the normalized text (diacritics kept)."""
    return _WORD.findall(normalize_text(text).casefold())


def dish_key(name: str) -> str:
    """Match form of a dish name: diacritic-folded words ("Bò lúc lắc" == "bo luc lac")."""
    return " ".join(fold_diacritics(word) for word in tokens(name))
