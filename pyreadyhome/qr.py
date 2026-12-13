"""QR code and EVSE-ID parsing utilities matching RegexUtils.EVSEID_REGEX."""

from __future__ import annotations

import re

EVSEID_PATTERNS: tuple[str, ...] = (
    r"[\d\w]{2}\*[\d\w]{3}\*E[\d\w*]{1,31}\*?",
    r"^(?:(\+?[0-9]{1,3})\*([0-9]{3,6})\*([0-9*]{1,32}))$",
    r"^(?:([A-Z]{2})\*?([A-Z0-9]{3})\*?E([A-Z0-9*]{1,30}))$",
    r"^(?:([A-Z]{2})\*?([A-Z0-9]{3})\*?E([A-Z0-9][A-Z0-9*]{0,30}))$",
)

EVSEID_REGEX = re.compile("|".join(f"({pattern})" for pattern in EVSEID_PATTERNS))


def extract_evse_id(value: str) -> str | None:
    """Extract an EVSE-ID from a raw identifier or scanned QR code URL/text."""
    if not value:
        return None
    match = EVSEID_REGEX.search(value.strip())
    return match.group(0) if match else None


def normalize_evse_id(value: str) -> str:
    """Return the extracted EVSE-ID if matched, otherwise return stripped input."""
    stripped = value.strip()
    extracted = extract_evse_id(stripped)
    return extracted if extracted is not None else stripped
