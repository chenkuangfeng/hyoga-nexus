"""Run submission policy and orchestration, independent of SQLAlchemy and HTTP."""
from uuid import UUID

from nexus_core.platform import Principal, RunStatus, new_id, utc_now
from nexus_platform.errors import Conflict, Forbidden, NotFound
from .command_ports import RunCommandUnitOfWork
from .domain import Run
from .hashing import digest


class RunSubmissionService:
    """Authorize, freeze configuration and submit all initial Run writes atomically."""
    def __init__(self, unit_of_work: RunCommandUnitOfWork):
        self.unit_of_work = unit_of_work

    @staticmethod
    def _replay(existing: Run, request_hash: str) -> tuple[Run, bool]:
        if existing.request_hash != request_hash:
            raise Conflict("Idempotency key was already used for a different request")
        return existing, True

    def submit(self, principal: Principal, tenant_id: UUID, session_id: UUID, *,
               message: str, idempotency_key: str, file_refs: list[dict] | None = None, channel_locale: str = '',
               public_progress: bool = False, automation_context: dict | None = None,
               model_profile_id_override: UUID | None = None) -> tuple[Run, bool]:
        """Submit or replay after current authorization, freezing the current agent and model config.

        Invalid keys raise ValueError; invisible resources raise NotFound/Forbidden and
        conflicting keys or active Runs raise Conflict. Any write failure rolls back the
        configuration, message, event, delivery and audit in this single UnitOfWork.
        """
        idempotency_key = idempotency_key.strip()
        if not idempotency_key or len(idempotency_key) > 255:
            raise ValueError("Idempotency-Key must contain 1 to 255 characters")
        now = utc_now()
        with self.unit_of_work as work:
            member = work.access.require_member(principal, tenant_id)
            session = work.catalog.owned_session(tenant_id, member.user_id, session_id)
            if session is None:
                raise NotFound("Session not found")
            if session.status != "active":
                raise Conflict("Session is not active")
            if session.kind == "automation" and automation_context is None:
                raise Conflict("Automation sessions are read-only")
            agent = work.catalog.agent(session.agent_id)
            if agent is None:
                raise Conflict("Session agent is unavailable")
            if agent.tenant_id != tenant_id:
                raise NotFound("Session not found")
            if agent.status == "archived":
                raise Conflict("Agent is archived")
            bindings = work.catalog.bindings(agent.id)
            for binding in bindings:
                work.access.require_resource(tenant_id, binding)
            target_model_id = model_profile_id_override or agent.model_profile_id
            work.access.require_agent_run(tenant_id, member.user_id, agent.id)
            work.access.require_model(tenant_id, member.user_id, target_model_id)
            require_quota = getattr(work.access, 'require_usage_quota', None)
            if require_quota is not None:
                require_quota(tenant_id, member.user_id)
            model = work.catalog.model(target_model_id)
            if model is None:
                raise Conflict("Agent model profile is unavailable")
            if model.tenant_id != tenant_id:
                raise Forbidden("Model profile is not available in this tenant")

            if file_refs and agent.runtime_type == "native" and not any(
                b.kind == "tool" and b.resource_id == "read_file" for b in bindings
            ):
                raise Forbidden("Agent cannot read workspace files")
            references = {"file_refs": file_refs} if file_refs else {}
            request_hash = digest({"session_id": str(session_id), "message": message, **references})
            existing = work.runs.by_key(tenant_id, member.user_id, idempotency_key)
            if existing is not None:
                return self._replay(existing, request_hash)
            if work.admissions.blocked(session_id):
                raise Conflict("Session is blocked by an unresolved run")
            from .runtime_policy import resolve
            policy = work.catalog.runtime_policy(tenant_id) if agent.runtime_type in ('native', 'codex') else None
            effective_budgets = dict(resolve(agent.budgets, policy) if policy is not None else agent.budgets)
            if automation_context and isinstance(automation_context.get("max_duration_minutes"), int):
                cap_seconds = max(60, automation_context["max_duration_minutes"] * 60)
                existing_seconds = effective_budgets.get("max_seconds")
                effective_budgets["max_seconds"] = min(existing_seconds, cap_seconds) if isinstance(existing_seconds, (int, float)) and existing_seconds > 0 else cap_seconds
            config_snapshot = {
                **references,
                "agent_id": str(agent.id),
                "runtime_type": agent.runtime_type,
                "model_profile_id": str(model.id),
                "credential_reference_id": str(model.credential_reference_id)
                if model.credential_reference_id else None,
                "budgets": effective_budgets,
                **({"runtime_space_policy_version": policy["version"]}
                   if policy is not None else {}),
                "resources": [binding.snapshot() for binding in bindings],
                "mcp_service_ids": [binding.resource_id for binding in bindings if binding.kind == "mcp_service"],
                "principal_id": str(member.user_id),
                "membership_role": member.role,
                **({"channel_locale": channel_locale} if channel_locale else {}),
                **({"public_progress": True} if public_progress and agent.runtime_type in ('native', 'codex') else {}),
                **({"automation": dict(automation_context)} if automation_context else {}),
                "authorized_at": now.isoformat(),
            }
            candidate = Run(
                id=new_id(), tenant_id=tenant_id, session_id=session_id,
                principal_id=member.user_id, status=RunStatus.QUEUED.value,
                idempotency_key=idempotency_key, request_hash=request_hash,
                config_snapshot=config_snapshot, created_at=now,
            )
            run, inserted = work.runs.insert_or_replay(candidate)
            if not inserted:
                return self._replay(run, request_hash)
            work.messages.initial(run, message, now)
            position = work.admissions.enqueue(session_id, run.id, now)
            work.events.append(run.id, "run.queued", {"status": RunStatus.QUEUED.value, "queue_position": position}, now)
            work.outbox.enqueue(run.id, "run.execute", now)
            work.catalog.touch_session(session_id, now)
            work.audit.write(tenant_id, member.user_id, "run.created", "run", str(run.id),
                             {"session_id": str(session_id), "agent_id": str(agent.id)})
        return run, False


# Legacy import only. The compatibility module owns all mapped-entity conversion.
from .compatibility import create_run
