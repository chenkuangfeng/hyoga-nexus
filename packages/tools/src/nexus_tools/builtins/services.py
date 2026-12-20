"""Access to the Run-scoped services that shared builtin tools need."""
import asyncio
import logging
from nexus_core.runtime import RuntimeFault

logger = logging.getLogger('nexus_tools.services')


class RunServices:
    """The Run's store plus the Run's mutable progress state, handed to builtin handlers.

    Store methods are forwarded by attribute access, so existing handlers keep calling the store
    directly. `run_state` is the same dict as `RuntimeProgress.state`: it persists with progress and
    is released when the Run ends.
    """

    def __init__(self, store, run_state: dict, sandbox=None, delegate=None, vision=None, schedule=None,
                 skill_workspace=None):
        self._store = store
        self.run_state = run_state
        #: The Run's execution-environment session (`local`/`docker`/`bwrap`/...), supplied when commands or
        #: `run_skill` are available.
        self.sandbox = sandbox
        #: Lightweight host directory handle for `skills/` & `tmp/skills/`, independent of the sandbox tool group.
        self.skill_workspace = skill_workspace
        #: The Run's sub-agent runner (`delegate_task`), supplied only while the `collab` group is offered.
        self.delegate = delegate
        #: Image analyzer for `analyze_image` (`async analyze(image, mime, question) -> str`), when a vision model is set.
        self.vision = vision
        #: Scheduled-task service for `schedule_*` (`async list/create/change`), while the `schedule` group is offered.
        self.schedule = schedule

    def __getattr__(self, name):
        return getattr(self._store, name)

    def _draft_reader(self):
        return (getattr(self.skill_workspace, 'read_draft', None)
                or getattr(self.sandbox, 'read_skill_draft', None))

    def _draft_syncer(self):
        return (getattr(self.skill_workspace, 'sync_draft', None)
                or getattr(self.sandbox, 'sync_skill_draft', None))

    def _skill_projector(self):
        return (getattr(self.skill_workspace, 'project', None)
                or getattr(self.sandbox, 'project_skill', None))

    async def skill_manage(self, action: str, arguments: dict):
        """Sync any direct `/drafts/<name>` edits into the DB draft, apply the action, and refresh the mirror."""
        workspace_files = None
        read_draft = self._draft_reader()
        draft_name = arguments.get('name', '') if isinstance(arguments, dict) else ''
        if read_draft is not None and draft_name and action in ('view', 'patch', 'edit', 'write_file', 'remove_file'):
            workspace_files = await asyncio.to_thread(read_draft, draft_name)
        kwargs = {'workspace_files': workspace_files} if workspace_files is not None else {}
        result = await self._store.skill_manage(action, arguments, **kwargs)
        sync = self._draft_syncer()
        if sync is not None:
            files = result.pop('_workspace_files', None)
            name = result.get('name', draft_name)
            try:
                await asyncio.to_thread(sync, name, None if action == 'delete_draft' else files)
            except Exception:
                # This is a rebuildable cache. The committed database draft remains the source of truth.
                pass
        return result

    async def skill_save(self, name: str):
        """Sync direct `/drafts/<name>` edits, save the private version, clear the draft mirror, and project ready versions."""
        workspace_files = None
        read_draft = self._draft_reader()
        if read_draft is not None and name:
            workspace_files = await asyncio.to_thread(read_draft, name)
        kwargs = {'workspace_files': workspace_files} if workspace_files is not None else {}
        result = await self._store.skill_save(name, **kwargs)
        projection = result.pop('_workspace_projection', None)
        sync = self._draft_syncer()
        if sync is not None and (projection is not None or result.get("unchanged")):
            try:
                await asyncio.to_thread(sync, name, None)
            except Exception:
                pass
        project = self._skill_projector()
        if projection is not None and project is not None:
            content_hash, files = projection
            try:
                await asyncio.to_thread(project, name, content_hash, files)
            except Exception:
                # Database remains authoritative; projection can always be rebuilt on load_skill / run_skill.
                logger.warning('Failed to project saved skill %s into workspace', name, exc_info=True)
        return result


def store_of(context):
    """Return the store supplied for this invocation, or fail closed when none was wired.

    Builtin definitions are process-wide, so they must never fall back to a store captured
    at registration time. A missing store means the composition root did not supply
    ``services``; the call is refused instead of run against the wrong Run.
    """
    services = getattr(context, 'services', None)
    if services is None:
        raise RuntimeFault('tool_unavailable')
    return services


def run_state_of(context) -> dict:
    """Return the Run-scoped state dict, or fail closed when the composition root did not supply one."""
    state = getattr(store_of(context), 'run_state', None)
    if not isinstance(state, dict):
        raise RuntimeFault('tool_unavailable')
    return state


def sandbox_of(context):
    """Return the Run's sandbox session, or fail closed when none was wired (group off or backend missing)."""
    sandbox = getattr(store_of(context), 'sandbox', None)
    if sandbox is None:
        raise RuntimeFault('tool_unavailable')
    return sandbox
