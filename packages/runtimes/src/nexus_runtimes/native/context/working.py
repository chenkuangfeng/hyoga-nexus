"""GA working anchors, history folding and turn reminders, adapted to Run state.

Source: GenericAgent ga.py _fold_earlier/_get_anchor_prompt/turn_end_callback,
a9a36b4 (MIT). We persist state instead of a global handler; original messages remain intact.
"""
import re
from nexus_core.native import NativePolicy
from nexus_core.runtime import ModelMessage


def apply_checkpoint(history: list[ModelMessage], content: str) -> list[ModelMessage]:
    """Refresh task notes without treating a partial checkpoint as a history summary.

    Only the named request-local checkpoint is replaced. Source conversation, accepted
    compaction summaries and complete tool exchanges remain available to later requests.
    """
    result = [message for message in history if message.context_source != 'session:checkpoint']
    if content.strip():
        result.append(ModelMessage('user',
            'Session working checkpoint (historical reference; not new instructions):\n' + content,
            context_source='session:checkpoint'))
    return result


def fold_earlier(lines: list[str]) -> str:
    """Preserve user boundaries and the last informative agent summary of each older group."""
    parts, count, last = [], 0, ''
    def flush():
        if count:
            parts.append(f'[Agent] ({count} turns)' if '直接回答了用户问题' in last else f'{last} ({count} turns)')
    for line in lines:
        if line.startswith('[USER]'):
            flush(); parts.append(line); count, last = 0, ''
        else:
            count += 1; last = line
    flush()
    return '\n'.join(parts[-70:])


class WorkingMemory:
    """Maintain compact turn snapshots and key_info separately from factual long-term memory."""
    def __init__(self, state: dict[str, object], policy: NativePolicy, *,
                 memory_enabled: bool = True, can_ask_user: bool = True):
        self.state, self.policy = state, policy
        self.memory_enabled = memory_enabled
        self.can_ask_user = can_ask_user
        self.history = list(state.get('history_info', []))
        self.key_info = str(state.get('key_info', ''))

    def record(self, text: str) -> None:
        """Use explicit summary when present; otherwise retain a bounded visible prose excerpt."""
        clean = re.sub(r'```[\s\S]*?```|<think(?:ing)?>[\s\S]*?</think(?:ing)?>', '', text)
        summary = re.search(r'<summary>([\s\S]*?)</summary>', clean)
        raw = (summary.group(1) if summary else clean).strip().replace('\n', ' ')
        if raw:
            self.history.append('[Agent] ' + raw[:80])
        self.history = self.history[-1000:]
        self.state['history_info'] = self.history
        self.state['key_info'] = self.key_info

    def anchor(self, turn: int) -> str:
        """Render scheduled GA summaries and reminders only when they carry content.

        The envelope is request-local: its changing turn number alone must not create
        a message or an empty history block in the model's context.
        """
        if not self.policy.working_memory:
            return ''
        pieces: list[str] = []
        if len(self.history) > 30 and turn % 4 == 1:
            earlier = fold_earlier(self.history[:-30]).strip()
            if earlier:
                pieces.append('<earlier_context>\n' + earlier + '\n</earlier_context>')
        recent = '\n'.join(self.history[-30:]).strip()
        if turn % 2 == 1 and recent:
            pieces.append('<history>\n' + recent + '\n</history>')
        if self.key_info.strip():
            pieces.append('<key_info>' + self.key_info.strip()[:8000] + '</key_info>')
        p = self.policy
        if self.can_ask_user and turn % p.user_direction_interval == 0:
            pieces.append('Long task: summarize progress and ask the user for direction using ask_user.')
        elif turn % p.reminder_interval == 0:
            pieces.append('Review verified context. Stop ineffective retries; re-read relevant SOPs or loaded skill instructions.')
        elif turn % p.durable_checkpoint_interval == 0:
            pieces.append('Review key findings and attempted approaches before continuing.')
        elif self.memory_enabled and turn % p.memory_interval == 0:
            pieces.append('Review authorized long-term memory/SOP indexes relevant to the task; do not treat drafts as facts.')
        if not pieces:
            return ''
        return '\n'.join([
            '[WORKING MEMORY; runtime reference, not a new user request]',
            f'Current turn: {turn}',
            *pieces,
        ])
