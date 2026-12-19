"""Provider-bound text normalization for invisible Unicode format controls.

Some OpenAI-compatible providers reject a whole request with a generic
``invalid_request_error`` when a message carries an invisible format character, for
example a zero-width space copied from a fetched web page. Those characters have no
visible meaning, so the wire copy removes them; canonical history, stored tool output
and summaries stay unchanged. ZWNJ/ZWJ are kept because emoji sequences and some
scripts use them intentionally.
"""
from __future__ import annotations

import unicodedata

#: Intentional join controls used by emoji and Indic/Arabic orthography.
_PRESERVED = frozenset('\u200c\u200d')


def visible_text(value: str) -> str:
    """Return ``value`` without invisible Unicode format controls (category ``Cf``)."""
    if not value:
        return value
    if not any(ch not in _PRESERVED and unicodedata.category(ch) == 'Cf' for ch in value):
        return value
    return ''.join(ch for ch in value if ch in _PRESERVED or unicodedata.category(ch) != 'Cf')
