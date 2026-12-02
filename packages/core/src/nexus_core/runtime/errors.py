"""Vendor-neutral errors contracts; no SDK, database or platform imports."""
from __future__ import annotations


class RuntimeFault(Exception):
    """Only stable codes and allowlisted counters cross boundaries; never retain SDK exceptions."""
    def __init__(self, code: str, *, details: object = None):
        from .failures import safe_failure_details
        self.code = code
        self.details = safe_failure_details(details)
        super().__init__(code)


def budget_fault(reason: str, used: int | float, limit: int | float) -> RuntimeFault:
    """Construct the compatible budget code with an explicit source and finite counters."""
    return RuntimeFault('budget_exhausted', details={'reason': reason, 'used': used, 'limit': limit})
