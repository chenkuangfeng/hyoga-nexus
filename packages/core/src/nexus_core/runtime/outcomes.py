"""Vendor-neutral outcomes contracts; no SDK, database or platform imports."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class RuntimeOutcome:
    """Final or suspended execution status and stable error classification returned to the platform."""
    status: Literal['completed', 'failed', 'cancelled', 'interrupted', 'waiting_input', 'waiting_approval', 'queued']
    error_code: str | None = None
    question: str | None = None
    candidates: tuple[str, ...] = ()
    # Controlled diagnostics only: reason plus used/limit; platform sanitizes before persistence.
    error_details: dict[str, str | int | float] = field(default_factory=dict)
    #: Delay before a ``queued`` Run becomes claimable again (used by durable rate-limit deferral).
    defer_seconds: float | None = None
