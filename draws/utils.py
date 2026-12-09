"""Small helpers with no Django imports, so they are easy to test."""

import re
from decimal import Decimal

LANGS = ("en", "am")
_AMOUNT_RE = re.compile(r"\d{1,12}(\.\d{1,2})?")


def mask_name(full_name: str) -> str:
    """Public winner name: first name + last initial. "Selam Mekonnen" -> "Selam M."."""
    parts = (full_name or "").split()
    if not parts:
        return "—"
    if len(parts) == 1:
        return parts[0]
    return f"{parts[0]} {parts[-1][0]}."


def pick_language(param: str | None, accept_language: str = "") -> str:
    """?lang=am wins; otherwise the first Accept-Language entry; otherwise English."""
    wanted = (param or "").strip().lower()[:2]
    if wanted in LANGS:
        return wanted
    first = (accept_language or "").split(",")[0].strip().lower()[:2]
    return first if first in LANGS else "en"


def parse_amount(raw: str) -> Decimal | None:
    """"5", "12.5", "0.33" -> Decimal with 2 places. None for anything else
    (3+ decimals, negatives, text, commas...)."""
    text = (raw or "").strip()
    if not _AMOUNT_RE.fullmatch(text):
        return None
    return Decimal(text).quantize(Decimal("0.01"))
