"""User preferences (`users.preferences`). Only known keys are accepted.

- `last_active_tenant_id`: the space to open at sign-in. It is honoured only while the user is still an
  active member of that space; an empty value clears it.
- `chat_display`: validated personal tool timeline display preferences (partial merge).
- `browser_search_instructions`, `gallery`: UI preferences stored as given (the server does not interpret them).
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from nexus_core.platform import Principal
from nexus_platform.errors import NotFound
from nexus_platform.identity.service import resolve_user
from nexus_platform.orgs.access import membership_is_active
from nexus_platform.persistence.models import MembershipRecord

KNOWN_KEYS = frozenset({"last_active_tenant_id", "browser_search_instructions", "gallery", "chat_display"})
OPAQUE_KEYS = frozenset({"browser_search_instructions", "gallery"})


def get_preferences(session: Session, principal: Principal) -> dict[str, Any]:
    with session.begin():
        user = resolve_user(session, principal)
        return dict(user.preferences or {})


def update_preferences(session: Session, principal: Principal, patch: dict[str, Any]) -> dict[str, Any]:
    """Merge `patch` into the user's preferences. Unknown keys are refused with ValueError."""
    unknown = set(patch) - KNOWN_KEYS
    if unknown:
        raise ValueError(f"Unknown preference: {', '.join(sorted(unknown))}")
    if "chat_display" in patch and patch["chat_display"] is not None:
        display = patch["chat_display"]
        if not isinstance(display, dict) or set(display) - {"mode", "friendly_tool_labels", "auto_collapse"}:
            raise ValueError("Invalid chat_display fields")
        if "mode" in display and display["mode"] not in ("new", "all", "verbose", "off"):
            raise ValueError("Invalid chat_display mode")
        for key in ("friendly_tool_labels", "auto_collapse"):
            if key in display and type(display[key]) is not bool:
                raise ValueError(f"chat_display.{key} must be a boolean")
    with session.begin():
        user = resolve_user(session, principal)
        current = dict(user.preferences or {})
        if "last_active_tenant_id" in patch:
            value = patch["last_active_tenant_id"]
            if value in (None, ""):
                current.pop("last_active_tenant_id", None)
            else:
                try:
                    tenant_id = UUID(str(value))
                except ValueError as exc:
                    raise ValueError("last_active_tenant_id must be a space id") from exc
                membership = session.get(MembershipRecord, (tenant_id, user.id))
                if not membership_is_active(session, membership):  # also covers a missing membership
                    raise NotFound("Tenant not found")
                current["last_active_tenant_id"] = str(tenant_id)
        for key in OPAQUE_KEYS & set(patch):
            if patch[key] is None:
                current.pop(key, None)
            else:
                current[key] = patch[key]
        if "chat_display" in patch:
            if patch["chat_display"] is None:
                current.pop("chat_display", None)
            else:
                current["chat_display"] = {**current.get("chat_display", {}), **patch["chat_display"]}
        user.preferences = current
        return current

