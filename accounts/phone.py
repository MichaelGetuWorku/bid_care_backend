"""Phone number cleanup. Pure Python (no Django), so it is easy to test."""
import re


def normalize_phone(raw: str) -> str | None:
    """Return the number as +<digits> (international format), or None if it is not plausible.

    "251911000000", "+251 91 100 0000", "0911000000" and "00251911000000"
    all become "+251911000000".
    """
    value = re.sub(r"[\s\-().]", "", (raw or "").strip())
    if value.startswith("00"):
        value = "+" + value[2:]
    if not value.startswith("+"):
        if re.fullmatch(r"0\d{9}", value):  # Ethiopian local format, e.g. 0911000000
            value = "+251" + value[1:]
        else:
            value = "+" + value
    return value if re.fullmatch(r"\+[1-9]\d{7,14}", value) else None
