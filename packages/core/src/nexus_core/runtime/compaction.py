"""Vendor-neutral capabilities for an auxiliary summary request; no credentials or SDK types."""
from dataclasses import dataclass


@dataclass(frozen=True)
class SummaryModelLimits:
    """Resolved by the application after authorizing a model version; zero means unknown."""
    context_tokens: int = 0
    output_tokens: int = 0
    model_key: str = ''

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in (self.context_tokens, self.output_tokens)):
            raise ValueError('Summary limits must be non-negative integers')
        if not isinstance(self.model_key, str):
            raise ValueError('Summary model key must be a string')
