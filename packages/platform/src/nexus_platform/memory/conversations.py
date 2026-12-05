"""Search and page through the caller's past conversations (openspec 2026-11-06-memory-evolution stage 4, D1).

Curated memory is small and reviewed; this is the other half (hermes-agent `session_search`, WeKnora
`search_conversations`): the model can look up what was said in earlier sessions, word for word, without
any model summarization.

Scope and authorization, checked on every call:
- search scans the caller's other sessions; authorized paging can also read the current session;
- other sessions expose user/assistant text; current-session recovery may include tool-result data;
- a message produced by a Run whose resource grants were revoked is not returned (`histories_allowed`),
  the same rule that hides it from that session's own history; forked copies are checked against
  the Run they came from.
The tools belong to the memory group, so the memory switches remove them like the other memory tools.

Matching scans the caller's most recent `SCAN_LIMIT` messages and keeps those containing every query
token (`nexus_memory.text` tokens, CJK bigrams), ranked by how often the tokens occur, then by recency.
Personal history is small enough for this; a keyword index can replace the scan without changing the
contract.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_memory import text as memtext
from nexus_platform.authz.audit import audit
from nexus_platform.persistence.models import MessageRecord, RunRecord, SessionRecord, ToolInvocationRecord, ToolOutputRecord
from nexus_platform.runs.messages import histories_allowed

#: Most recent messages scanned per search.
SCAN_LIMIT = 5000
SNIPPET_CHARS = 160
#: Paging bounds for `read_page`: messages each side, characters per message, characters in total.
MAX_SIDE = 10
MESSAGE_CHARS = 1000
PAGE_CHARS = 8000
ROLES = ('user', 'assistant')


def _source_run(message: MessageRecord) -> UUID | None:
    if message.run_id is not None:
        return message.run_id
    origin = (message.runtime_metadata or {}).get('source_run_id')
    return UUID(str(origin)) if origin else None


def _visible(db: Session, messages: list[MessageRecord], viewer: RunRecord | None = None) -> list[MessageRecord]:
    """Drop messages whose producing Run's history is no longer visible to its owner."""
    run_ids = {run_id for run_id in (_source_run(m) for m in messages) if run_id is not None}
    runs = list(db.scalars(select(RunRecord).where(RunRecord.id.in_(run_ids)))) if run_ids else []
    allowed = histories_allowed(db, runs, viewer=viewer)
    return [m for m in messages if (_source_run(m) is None) or allowed.get(_source_run(m), False)]


def search(db: Session, *, tenant_id: UUID, owner_id: UUID, current_session_id: UUID | None, query: str,
           limit: int = 5) -> list[dict[str, Any]]:
    """Messages from the owner's other sessions that contain every query token, best first.

    ``current_session_id`` is ``None`` for a stateless endpoint (no Run, so no current session is excluded).
    """
    tokens = memtext.query_tokens(query)
    if not tokens:
        return []
    limit = max(1, min(limit, 10))
    stmt = (select(MessageRecord, SessionRecord.title)
            .join(SessionRecord, SessionRecord.id == MessageRecord.session_id)
            .where(SessionRecord.tenant_id == tenant_id, SessionRecord.owner_user_id == owner_id,
                   MessageRecord.role.in_(ROLES)))
    if current_session_id is not None:
        stmt = stmt.where(SessionRecord.id != current_session_id)
    rows = db.execute(stmt.order_by(MessageRecord.created_at.desc()).limit(SCAN_LIMIT)).all()
    titles = {message.id: title for message, title in rows}
    scored = []
    for order, (message, _) in enumerate(rows):
        haystack = ' ' + memtext.tokenize(message.content) + ' '
        counts = [haystack.count(f' {t} ') if not memtext.is_single_cjk(t) else message.content.count(t) for t in tokens]
        if all(counts):
            scored.append((sum(counts), order, message))
    scored.sort(key=lambda row: (-row[0], row[1]))
    kept = _visible(db, [message for _, _, message in scored[:limit * 3]])[:limit]
    audit_target = 'endpoint' if current_session_id is None else str(current_session_id)
    audit(db, tenant_id, owner_id, 'conversation.search', 'endpoint' if current_session_id is None else 'session',
          audit_target, {'hits': len(kept), 'sessions': len({str(m.session_id) for m in kept})})
    return [{'session_id': str(m.session_id), 'session_title': titles[m.id], 'sequence': m.sequence,
             'role': m.role, 'snippet': _snippet(m.content, tokens), 'created_at': m.created_at.isoformat()}
            for m in kept]


def read_page(db: Session, *, tenant_id: UUID, owner_id: UUID, current_session_id: UUID | None, session_id: UUID,
              around: int, before: int = 5, after: int = 5, allow_current: bool = False, viewer: RunRecord | None = None,
              offset: int = 0, message_id: str | None = None) -> dict[str, Any] | None:
    """Bounded authorized source page; current-session recovery is explicit, other callers retain legacy scope."""
    session = db.get(SessionRecord, session_id)
    if (session is None or session.tenant_id != tenant_id or session.owner_user_id != owner_id
            or (current_session_id is not None and session.id == current_session_id and not allow_current)):
        return None
    before, after = max(0, min(before, MAX_SIDE)), max(0, min(after, MAX_SIDE))
    roles = (*ROLES, 'tool') if allow_current and session_id == current_session_id else ROLES
    if message_id is not None:
        try:
            identifier = UUID(message_id)
        except (ValueError, TypeError):
            return None
        selected = db.scalar(select(MessageRecord).where(MessageRecord.id == identifier,
            MessageRecord.session_id == session_id, MessageRecord.role.in_(roles)))
        if selected is None or not _visible(db, [selected], viewer=viewer):
            return None
        around = selected.sequence
    rows = list(db.scalars(select(MessageRecord).where(
        MessageRecord.session_id == session_id, MessageRecord.role.in_(roles),
        MessageRecord.sequence >= around - before * 4, MessageRecord.sequence <= around + after * 4)
        .order_by(MessageRecord.sequence)))
    earlier = [m for m in rows if m.sequence < around][-before:] if before else []
    later = [m for m in rows if m.sequence >= around][:after + 1]
    messages = _visible(db, earlier + later, viewer=viewer)
    out, used = [], 0
    for message in messages:
        # Resolve only the explicitly selected tool observation. Do not expand neighbouring
        # previews automatically or enlarge the stateless/other-session reader's scope.
        output = (_linked_output(db, message, tenant_id) if message.role == 'tool'
                  and message.sequence == around and allow_current and session_id == current_session_id else None)
        original = output.content if output is not None else message.content
        start = max(0, min(offset, len(original))) if message.sequence == around else 0
        content = original[start:start + MESSAGE_CHARS]
        if used + len(content) > PAGE_CHARS:
            break
        used += len(content)
        item = {'sequence': message.sequence, 'role': message.role, 'content': content,
                'truncated': start + len(content) < len(original), 'offset': start,
                'next_offset': start + len(content) if start + len(content) < len(original) else None}
        if output is not None:
            item.update(tool_output_id=str(output.id), original_chars=output.size_chars,
                        stored_chars=len(output.content), output_complete=len(output.content) >= output.size_chars)
            audit(db, tenant_id, owner_id, 'tool_output.history_read', 'tool_output', str(output.id),
                  {'message_id': str(message.id), 'offset': start, 'end': start + len(content)})
        out.append(item)
    audit(db, tenant_id, owner_id, 'conversation.read', 'session', str(session_id), {'messages': len(out)})
    return {'session_id': str(session_id), 'session_title': session.title, 'messages': out}


def _linked_output(db: Session, message: MessageRecord, tenant_id: UUID) -> ToolOutputRecord | None:
    """Resolve a public output only when its producing invocation matches this visible message.

    Visibility must be checked by ``read_page`` first. Legacy text markers locate candidates,
    never grant access; a forged handle from another call/Run cannot disclose its content.
    """
    metadata = message.runtime_metadata or {}
    reference = metadata.get('tool_output_id')
    if not reference:
        marker = re.search(r'\[工具输出已外置 artifact:([0-9a-fA-F-]{36})，', message.content)
        reference = marker.group(1) if marker else None
    try:
        identifier = UUID(str(reference))
    except (ValueError, TypeError):
        return None
    output = db.scalar(select(ToolOutputRecord).join(ToolInvocationRecord,
        ToolInvocationRecord.id == ToolOutputRecord.invocation_id).where(
        ToolOutputRecord.id == identifier, ToolOutputRecord.tenant_id == tenant_id,
        ToolOutputRecord.run_id == _source_run(message),
        ToolInvocationRecord.run_id == ToolOutputRecord.run_id,
        ToolInvocationRecord.operation_id == metadata.get('tool_call_id')))
    return output


def _snippet(content: str, tokens: list[str]) -> str:
    lowered = content.casefold()
    position = min((lowered.find(token) for token in tokens if token in lowered), default=-1)
    start = max(0, position - SNIPPET_CHARS // 4) if position > 0 else 0
    window = content[start:start + SNIPPET_CHARS].replace('\n', ' ')
    return ('…' if start else '') + window
