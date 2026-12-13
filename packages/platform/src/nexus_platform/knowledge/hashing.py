"""Stable content hashes used by knowledge indexes and extraction caches."""
from __future__ import annotations

import hashlib


def text_hash(value: str) -> str:
    """Return the SHA-256 of the exact UTF-8 text sent to downstream processing."""
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

