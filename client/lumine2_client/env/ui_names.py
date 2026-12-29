"""Fuzzy item / region name matching shared by UI skills.

OCR of Genshin's map panel occasionally emits look-alike characters for region
names (e.g. 翠玦坡 -> 器块坡).  ``normalize_name`` folds spacing/punctuation and
rewrites known OCR confusions before ``name_matches`` falls back to a
``SequenceMatcher`` ratio, so exact equality is never required.
"""

from __future__ import annotations

from difflib import SequenceMatcher
import re

# OCR confusion / shorthand -> canonical region name.  Keys are compared after
# normalization (punctuation and whitespace removed), so both sides can match.
REGION_ALIASES = {
    "器块坡": "翠玦坡",
    "绿华池": "渌华池",
    "达达乌快": "达达乌帕",
    "雪葬之都旧宫": "雪葬之都旧宫",
    "雪葬之都近郊": "雪葬之都近郊",
}

_STRIP_RE = re.compile(r"[\s\u3000，,。.、；;：:！!？?·•\-—_/\\|()（）\[\]【】<>《》「」『』“”\"'`~]+")


def _fold(text: str) -> str:
    if not text:
        return ""
    out = []
    for char in str(text):
        code = ord(char)
        if 0xFF01 <= code <= 0xFF5E:  # full-width ASCII
            char = chr(code - 0xFEE0)
        out.append(char.casefold())
    return _STRIP_RE.sub("", "".join(out))


def _apply_aliases(value: str) -> str:
    if not value:
        return value
    for alias, canonical in REGION_ALIASES.items():
        alias_norm = _fold(alias)
        canonical_norm = _fold(canonical)
        if alias_norm and alias_norm != canonical_norm and alias_norm in value:
            value = value.replace(alias_norm, canonical_norm)
    return value


def normalize_name(text: str) -> str:
    """Fold width/case/punctuation and rewrite known OCR region confusions."""
    return _apply_aliases(_fold(text))


def name_matches(target: str, ocr_text: str, *, threshold: float = 0.72) -> tuple[bool, float]:
    """Return ``(matched, score)`` comparing a target name with OCR text.

    Exact equality, either-way containment (e.g. 地中之盐 inside 璃月地中之盐)
    score 1.0; otherwise the ``SequenceMatcher`` ratio with a 0.72 default.
    """
    left = normalize_name(target)
    right = normalize_name(ocr_text)
    if not left or not right:
        return False, 0.0
    if left == right or left in right or right in left:
        return True, 1.0
    ratio = SequenceMatcher(None, left, right).ratio()
    return bool(ratio >= threshold), round(float(ratio), 4)
