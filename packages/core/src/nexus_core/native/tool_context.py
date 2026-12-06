"""One automatic tool-result budget derived from the effective model window."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ToolContextBudget:
    """Character bounds for externalization; no tool result is treated as disposable evidence."""
    inline: int
    turn: int
    preview: int = 500
    page: int = 4000


def tool_context_budget(window_tokens: int) -> ToolContextBudget:
    """Use a bounded share of the window; previews/pages share the same small-window ceiling."""
    turn = max(2000, min(20000, window_tokens // 2))
    inline = max(500, min(4000, turn // 4))
    return ToolContextBudget(inline, turn, min(500, inline), min(4000, turn))
