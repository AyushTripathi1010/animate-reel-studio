"""Plain-language messages for common job failures (shown in the cards; the raw text stays in the log)."""
from __future__ import annotations

import re

_MAP: list[tuple[re.Pattern, str]] = [(re.compile(p, re.IGNORECASE), m) for p, m in [
    (r"MPS backend out of memory|out of memory|\bOOM\b|Cannot allocate memory|MemoryError",
     "Your Mac ran out of graphics memory. Close other apps and press Try again."),
    (r"No space left on device", "Your disk is full. Free some space and press Try again."),
    (r"ffmpeg is not installed|No such file or directory: '?ffmpeg",
     "ffmpeg is missing. Open Setup and fix it."),
    (r"exit -9\b|exit code -9\b|Killed: 9|signal 9|SIGKILL",
     "The worker was stopped unexpectedly (the Mac may be low on memory). Press Try again."),
    (r"Timed out after", "This took too long and was stopped. Press Try again."),
    (r"Could not resolve host|ConnectionError|Max retries exceeded|LocalEntryNotFoundError|offline mode",
     "A model could not be downloaded. Check the internet connection and press Try again."),
    (r"is not installed\. Open Setup", None),  # already plain
]]


def friendly(text: str | None) -> str | None:
    """Plain message for a known failure, or None when the text is not recognised (or already plain)."""
    if not text:
        return None
    for pat, msg in _MAP:
        if pat.search(text):
            return msg
    return None
