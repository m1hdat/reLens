"""Vietnamese text normalization shared by training, serving and search."""
import re
import unicodedata

_REPEATED = re.compile(r"([^\W\d_])\1{2,}")
_SPACE = re.compile(r"\s+")
_CLAUSE = re.compile(r"[.!?;,\n\r]+|\s(?:nhưng|tuy nhiên|tuy|mỗi tội|còn|được cái|nhg|nhưg)\s", re.IGNORECASE)


def normalize(text):
    """NFC, lower case, single spaces; 'đẹppppp' becomes 'đẹp'. Accents and emoji stay."""
    text = unicodedata.normalize("NFC", text).lower()
    return _SPACE.sub(" ", _REPEATED.sub(r"\1", text)).strip()


def strip_accents(text):
    """Vietnamese typed without diacritics: 'Pin tụt nhanh, đơ' -> 'Pin tut nhanh, do'."""
    decomposed = unicodedata.normalize("NFD", text)
    kept = "".join(c for c in decomposed if not unicodedata.combining(c))
    return unicodedata.normalize("NFC", kept).replace("đ", "d").replace("Đ", "D")


def split_clauses(text, minimum=4):
    """Split on punctuation and contrast words; never returns an empty list."""
    parts = [p.strip() for p in _CLAUSE.split(text)]
    return [p for p in parts if len(p) >= minimum] or [text]
