"""Deployment configuration readers for the platform, backed by ``configs/nexus.toml``.

Paths are relative to the deployment working directory. Environment variables and dotenv files
are never read: every operator setting lives in the TOML file. Errors intentionally omit parser
details and secret values. Each reader accepts an optional ``path`` for tests and tooling.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from nexus_core.deployment import DeploymentConfigError, CONFIG_RELATIVE_PATH, load_config, section

#: Configuration errors raised by the platform readers; same type as the shared deployment error.
DatabaseConfigurationError = DeploymentConfigError

_FILE = CONFIG_RELATIVE_PATH.as_posix()


#: Default for ``[platform].max_concurrent_sessions``: sessions holding queued, started or unknown work.
DEFAULT_MAX_CONCURRENT_SESSIONS = 8


def max_concurrent_sessions(path: Path | None = None) -> int:
    """Return the global active-session cap from ``[platform]``.

    Absent file or key yields the default. A malformed file or a non-positive integer raises
    DatabaseConfigurationError so that a typo cannot silently lift the cap.
    """
    value = section("platform", path).get("max_concurrent_sessions", DEFAULT_MAX_CONCURRENT_SESSIONS)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise DatabaseConfigurationError(f"{_FILE} [platform].max_concurrent_sessions must be a positive integer")
    return value


#: Authentication modes accepted in ``[auth].mode``; the API decides what each one means.
AUTH_MODES = ("development", "session", "external")
DEFAULT_DEV_USER_ID = "local-developer"


@dataclass(frozen=True)
class AuthFileSettings:
    """Values from ``[auth]``; ``None`` means the key is absent.

    ``cookie_secure`` defaults to True. Set it to false only for local HTTP development.
    """
    mode: str | None = None
    dev_user_id: str | None = None
    cookie_secure: bool = True
    # `[auth].registration_enabled`: when false, self-service sign-up is refused (invitations still work).
    registration_enabled: bool = True


def auth_settings(path: Path | None = None) -> AuthFileSettings:
    """Read ``[auth]`` from the deployment file.

    Absent file or section yields defaults (mode unset, cookies Secure). A malformed file, an
    unknown mode, a blank dev_user_id or a non-boolean cookie_secure raises
    DatabaseConfigurationError, so a typo cannot silently change the sign-in model.
    """
    values = section("auth", path)
    mode = values.get("mode")
    if mode is not None:
        if not isinstance(mode, str) or mode.strip().casefold() not in AUTH_MODES:
            raise DatabaseConfigurationError(f"{_FILE} [auth].mode must be one of: {', '.join(AUTH_MODES)}")
        mode = mode.strip().casefold()
    dev_user_id = values.get("dev_user_id")
    if dev_user_id is not None:
        if not isinstance(dev_user_id, str) or not dev_user_id.strip():
            raise DatabaseConfigurationError(f"{_FILE} [auth].dev_user_id must be a non-empty string")
        dev_user_id = dev_user_id.strip()
    cookie_secure = values.get("cookie_secure", True)
    if not isinstance(cookie_secure, bool):
        raise DatabaseConfigurationError(f"{_FILE} [auth].cookie_secure must be true or false")
    registration_enabled = values.get("registration_enabled", True)
    if not isinstance(registration_enabled, bool):
        raise DatabaseConfigurationError(f"{_FILE} [auth].registration_enabled must be true or false")
    return AuthFileSettings(mode=mode, dev_user_id=dev_user_id, cookie_secure=cookie_secure,
                            registration_enabled=registration_enabled)


#: Default log level when ``[logging].level`` is absent.
DEFAULT_LOG_LEVEL = "INFO"


def logging_level(path: Path | None = None) -> str:
    """Return ``[logging].level`` (for example ``INFO`` or ``DEBUG``); absent means INFO."""
    value = section("logging", path).get("level", DEFAULT_LOG_LEVEL)
    if not isinstance(value, str) or not value.strip():
        raise DatabaseConfigurationError(f"{_FILE} [logging].level must be a non-empty string")
    return value.strip().upper()


def credential_encryption_key(path: Path | None = None) -> str | None:
    """Return ``[security].credential_encryption_key`` or None when it is absent or blank.

    The key is a Fernet key shared by API and worker. Validation of its format happens where it
    is used, so that this reader never echoes the value.
    """
    value = section("security", path).get("credential_encryption_key")
    if value is None:
        return None
    if not isinstance(value, str):
        raise DatabaseConfigurationError(f"{_FILE} [security].credential_encryption_key must be a string")
    return value.strip() or None


#: Names accepted in ``[model_credentials]``; they match the ``env://NAME`` handles stored with providers.
CREDENTIAL_NAME_PATTERN = re.compile(r"[A-Z_][A-Z0-9_]*")


def model_credentials(path: Path | None = None) -> dict[str, str]:
    """Return the named provider secrets from ``[model_credentials]``.

    Only names listed here can be resolved by Native Runs, so this table doubles as the allowlist.
    Values are returned as-is and must never be logged or shown to users.
    """
    values = section("model_credentials", path)
    result: dict[str, str] = {}
    for name, value in values.items():
        if not CREDENTIAL_NAME_PATTERN.fullmatch(name):
            raise DatabaseConfigurationError(f"{_FILE} [model_credentials] names must be upper-case identifiers")
        if not isinstance(value, str) or not value.strip():
            raise DatabaseConfigurationError(f"{_FILE} [model_credentials].{name} must be a non-empty string")
        result[name] = value.strip()
    return result


@dataclass(frozen=True)
class WeComSettings:
    """Enterprise WeChat internal-app login values from ``[wecom]``; empty strings mean not configured."""
    corp_id: str = ""
    agent_id: str = ""
    secret: str = field(default="", repr=False)
    redirect_uri: str = ""

    @property
    def configured(self) -> bool:
        return all((self.corp_id, self.agent_id, self.secret, self.redirect_uri))


def wecom_settings(path: Path | None = None) -> WeComSettings:
    """Read ``[wecom]``; absent keys leave the corresponding field empty (login then reports unavailable)."""
    values = section("wecom", path)
    fields = {}
    for key in ("corp_id", "agent_id", "secret", "redirect_uri"):
        value = values.get(key, "")
        if not isinstance(value, str):
            raise DatabaseConfigurationError(f"{_FILE} [wecom].{key} must be a string")
        fields[key] = value.strip()
    return WeComSettings(**fields)


#: Defaults match httpx's transport defaults, so an absent section changes nothing.
DEFAULT_POOL_MAX_CONNECTIONS = 100
DEFAULT_POOL_MAX_KEEPALIVE = 20
DEFAULT_POOL_KEEPALIVE_EXPIRY = 5.0
MAX_POOL_KEEPALIVE_EXPIRY = 300.0


@dataclass(frozen=True)
class ConnectionPoolSettings:
    """Limits for the per-origin provider connection pool used by worker Native Runs."""
    max_connections: int = DEFAULT_POOL_MAX_CONNECTIONS
    max_keepalive_connections: int = DEFAULT_POOL_MAX_KEEPALIVE
    keepalive_expiry_seconds: float = DEFAULT_POOL_KEEPALIVE_EXPIRY


def model_connection_pool(path: Path | None = None) -> ConnectionPoolSettings:
    """Read ``[model_connection_pool]``; absent file or keys mean defaults.

    Invalid values raise DatabaseConfigurationError so that a typo cannot silently change pooling.
    Keep-alive connections may not exceed the total connection limit.
    """
    values = section("model_connection_pool", path)

    def integer(key: str, default: int, minimum: int) -> int:
        value = values.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise DatabaseConfigurationError(f"{_FILE} [model_connection_pool].{key} must be an integer >= {minimum}")
        return value

    max_connections = integer("max_connections", DEFAULT_POOL_MAX_CONNECTIONS, 1)
    max_keepalive = integer("max_keepalive_connections", DEFAULT_POOL_MAX_KEEPALIVE, 0)
    if max_keepalive > max_connections:
        raise DatabaseConfigurationError(f"{_FILE} [model_connection_pool].max_keepalive_connections cannot exceed max_connections")
    expiry = values.get("keepalive_expiry_seconds", DEFAULT_POOL_KEEPALIVE_EXPIRY)
    if isinstance(expiry, bool) or not isinstance(expiry, (int, float)) or not 0 < expiry <= MAX_POOL_KEEPALIVE_EXPIRY:
        raise DatabaseConfigurationError(f"{_FILE} [model_connection_pool].keepalive_expiry_seconds must be > 0 and <= {MAX_POOL_KEEPALIVE_EXPIRY:g}")
    return ConnectionPoolSettings(max_connections, max_keepalive, float(expiry))


def resolve_database_url(explicit_url: str | None = None, path: Path | None = None) -> str:
    """Return the explicit URL, or ``[database].url`` from the deployment file.

    The explicit argument wins (used by Alembic tests). Missing file or key raises
    DatabaseConfigurationError: there is no environment fallback. Invalid values fail closed.
    Errors never include the connection string.
    """
    if explicit_url is not None:
        source, value = "explicit database URL", explicit_url
    else:
        source = f"{_FILE} [database].url"
        value = section("database", path).get("url")
        if value is None:
            raise DatabaseConfigurationError(f"Configure {_FILE} [database].url")
    if not isinstance(value, str) or not value.strip():
        raise DatabaseConfigurationError(f"{source} must be a non-empty database URL string")
    try:
        parsed = make_url(value)
        # Force validation of numeric ports without displaying SQLAlchemy's input.
        _ = parsed.port
    except (ArgumentError, ValueError, TypeError):
        raise DatabaseConfigurationError(f"{source} is not a valid database URL") from None
    return value


__all__ = [
    "AUTH_MODES",
    "AuthFileSettings",
    "ConnectionPoolSettings",
    "DEFAULT_DEV_USER_ID",
    "DatabaseConfigurationError",
    "WeComSettings",
    "auth_settings",
    "credential_encryption_key",
    "load_config",
    "logging_level",
    "max_concurrent_sessions",
    "model_connection_pool",
    "model_credentials",
    "resolve_database_url",
    "watchdog_settings",
    "wecom_settings",
]


def watchdog_settings(path: Path | None = None):
    """Read ``[watchdog]``; absent file or keys mean the run-watchdog defaults.

    Invalid values raise DatabaseConfigurationError so that a typo cannot silently disable or
    over-trigger the watchdog. The interval has a floor so a bad value cannot poll the database in a tight loop.
    """
    from .runs.watchdog import (DEFAULT_IDLE_SECONDS, DEFAULT_INTERVAL_SECONDS, DEFAULT_REPEAT_THRESHOLD,
                                WatchdogSettings)
    values = section("watchdog", path)

    def integer(key: str, default: int, minimum: int) -> int:
        value = values.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise DatabaseConfigurationError(f"{_FILE} [watchdog].{key} must be an integer >= {minimum}")
        return value

    return WatchdogSettings(
        idle_seconds=integer("idle_seconds", DEFAULT_IDLE_SECONDS, 30),
        repeat_threshold=integer("repeat_threshold", DEFAULT_REPEAT_THRESHOLD, 2),
        interval_seconds=integer("interval_seconds", DEFAULT_INTERVAL_SECONDS, 5),
    )


def builtin_skills_dir(path: Path | None = None) -> Path:
    """Return ``[skills].builtin_dir``: the repository folder whose skills become builtin skills. Default ``skills``."""
    value = section("skills", path).get("builtin_dir", "skills")
    if not isinstance(value, str) or not value.strip():
        raise DatabaseConfigurationError(f"{_FILE} [skills].builtin_dir must be a non-empty path")
    return Path(value)


@dataclass(frozen=True)
class ModelConcurrencySettings:
    """``[model]``: deployment defaults for model route concurrency.

    ``max_concurrency`` is the process-local cap used when a model Profile does not set its own
    ``options.max_concurrency``. ``0`` means no static cap; existing 429 cooldowns and AIMD still apply.
    """

    max_concurrency: int = 0


def model_concurrency_settings(path: Path | None = None) -> ModelConcurrencySettings:
    """Read ``[model].max_concurrency``; absent means no static cap. Invalid values raise a config error."""
    value = section("model", path).get("max_concurrency", 0)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1024:
        raise DatabaseConfigurationError(f"{_FILE} [model].max_concurrency must be an integer in [0, 1024]")
    return ModelConcurrencySettings(value)


@dataclass(frozen=True)
class KnowledgeSettings:
    """``[knowledge]`` (openspec 2026-11-06-knowledge-base K1).

    ``data_dir`` holds the builtin stores: original files under ``files/`` (local storage backend) and the
    builtin SQLite vector store ``vectors.db``. ``max_upload_mb`` caps one upload. ``index_concurrency`` is
    the number of index jobs a worker runs at a time (1 by default: parsing and embedding use memory).
    ``graph_build_timeout_seconds`` bounds one Microsoft GraphRAG build (0 disables the overall limit);
    ``graph_model_timeout_seconds`` bounds one GraphRAG chat or embedding request. ``graph_batch_size``,
    ``graph_language``, ``graph_max_tokens`` and ``graph_reasoning_effort`` are deployment-wide GraphRAG controls.
    ``wiki_max_tokens``, ``wiki_reasoning_effort`` and the output-exhaustion retry settings are deployment-wide Wiki
    controls. Reasoning-effort overrides apply only to their background synthesis calls, not to chat or agents.
    """

    data_dir: Path = Path('data/knowledge')
    max_upload_mb: int = 50
    index_concurrency: int = 1
    graph_language: str = 'Chinese'
    graph_concurrent_requests: int = 1
    graph_batch_size: int = 100
    graph_max_tokens: int = 8192
    graph_reasoning_effort: str = 'auto'
    graph_build_timeout_seconds: int = 7200
    graph_model_timeout_seconds: int = 300
    wiki_max_tokens: int = 4000
    wiki_reasoning_effort: str = 'auto'
    wiki_retry_on_output_exhaustion: bool = True
    wiki_retry_reasoning_effort: str = 'minimal'

    @property
    def files_dir(self) -> Path:
        return self.data_dir / 'files'

    @property
    def vectors_path(self) -> Path:
        return self.data_dir / 'vectors.db'


def knowledge_settings(path: Path | None = None) -> KnowledgeSettings:
    """Read ``[knowledge]``; absent keys mean the defaults. Invalid values raise DatabaseConfigurationError."""
    values = section("knowledge", path)
    data_dir = values.get("data_dir", "data/knowledge")
    if not isinstance(data_dir, str) or not data_dir.strip():
        raise DatabaseConfigurationError(f"{_FILE} [knowledge].data_dir must be a non-empty string")

    def integer(key: str, default: int, minimum: int, maximum: int) -> int:
        value = values.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise DatabaseConfigurationError(f"{_FILE} [knowledge].{key} must be an integer in [{minimum}, {maximum}]")
        return value

    efforts = ('auto', 'off', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')

    reasoning_effort = values.get('graph_reasoning_effort', 'auto')
    if reasoning_effort not in efforts:
        raise DatabaseConfigurationError(
            f"{_FILE} [knowledge].graph_reasoning_effort must be one of: auto, off, none, minimal, low, "
            "medium, high, xhigh, max")
    wiki_reasoning_effort = values.get('wiki_reasoning_effort', 'auto')
    if wiki_reasoning_effort not in efforts:
        raise DatabaseConfigurationError(
            f"{_FILE} [knowledge].wiki_reasoning_effort must be one of: auto, off, none, minimal, low, "
            "medium, high, xhigh, max")
    wiki_retry_reasoning_effort = values.get('wiki_retry_reasoning_effort', 'minimal')
    if wiki_retry_reasoning_effort not in ('none', 'minimal'):
        raise DatabaseConfigurationError(
            f"{_FILE} [knowledge].wiki_retry_reasoning_effort must be none or minimal")
    wiki_retry_on_output_exhaustion = values.get('wiki_retry_on_output_exhaustion', True)
    if not isinstance(wiki_retry_on_output_exhaustion, bool):
        raise DatabaseConfigurationError(
            f"{_FILE} [knowledge].wiki_retry_on_output_exhaustion must be true or false")
    graph_language = values.get('graph_language', 'Chinese')
    if graph_language not in ('Chinese', 'English'):
        raise DatabaseConfigurationError(f"{_FILE} [knowledge].graph_language must be Chinese or English")
    return KnowledgeSettings(Path(data_dir), integer("max_upload_mb", 50, 1, 1024),
                             integer("index_concurrency", 1, 1, 8),
                             graph_language,
                             integer("graph_concurrent_requests", 1, 1, 32),
                             integer("graph_batch_size", 100, 1, 1000),
                             integer("graph_max_tokens", 8192, 256, 65536),
                             reasoning_effort,
                             integer("graph_build_timeout_seconds", 7200, 0, 86400),
                             integer("graph_model_timeout_seconds", 300, 1, 3600),
                             integer("wiki_max_tokens", 4000, 256, 65536),
                             wiki_reasoning_effort,
                             wiki_retry_on_output_exhaustion,
                             wiki_retry_reasoning_effort)


CODEX_AUTH_MODES = ("model_profile", "codex_home", "auto")

#: Hardening flags used when ``[codex.features]`` is absent. An explicit table replaces this set so
#: that an operator can rename or drop a key for the deployed CLI release.
DEFAULT_CODEX_FEATURES = (
    ("skip_host_skill_discovery", True),
    ("skill_mcp_dependency_install", False),
    ("memories", False),
)


@dataclass(frozen=True)
class CodexSettings:
    """``[codex]`` deployment configuration for the external Codex app-server runtime.

    Disabled by default so unconfigured deployments never spawn external CLI subprocesses.
    ``auth_mode`` selects how model credentials reach ``codex app-server``:
    - ``model_profile`` (default): inject the Run's authorized platform ModelProfile API key per subprocess;
    - ``codex_home``: rely on pre-authenticated credentials inside ``codex_home``;
    - ``auto``: prefer the ModelProfile credential when present, otherwise fall back to ``codex_home``.
    """

    enabled: bool = False
    codex_bin: str = "codex"
    auth_mode: str = "model_profile"
    codex_home: Path | None = None
    network_access: bool = False
    startup_timeout_seconds: float = 15.0
    strict_isolation: bool = False
    skill_write_tenants: tuple[str, ...] = ()
    native_shell_tenants: tuple[str, ...] = ()
    #: Operator declarations for behavior the platform cannot verify at runtime. Off unless the
    #: deployed CLI release has been checked; the detected version is diagnostic only.
    custom_mode: bool = False
    isolated_skills: bool = False
    steer: bool = False
    #: Tool-guidance resource name for custom mode (``tool_guidelines-<profile>.json``).
    prompt_profile: str = ""
    #: ``features.<name>=<bool>`` hardening flags passed to ``codex app-server``; operators replace
    #: the default set when a CLI release renames a feature key.
    feature_flags: tuple[tuple[str, bool], ...] = DEFAULT_CODEX_FEATURES


def codex_settings(path: Path | None = None) -> CodexSettings:
    """Read ``[codex]`` from ``configs/nexus.toml`` with strict type validation."""
    values = section("codex", path)
    enabled = values.get("enabled", False)
    if not isinstance(enabled, bool):
        raise DatabaseConfigurationError(f"{_FILE} [codex].enabled must be true or false")
    codex_bin = values.get("codex_bin", "codex")
    if not isinstance(codex_bin, str) or not codex_bin.strip():
        raise DatabaseConfigurationError(f"{_FILE} [codex].codex_bin must be a non-empty string")
    auth_mode = values.get("auth_mode", "model_profile")
    if not isinstance(auth_mode, str) or auth_mode.strip() not in CODEX_AUTH_MODES:
        raise DatabaseConfigurationError(
            f"{_FILE} [codex].auth_mode must be one of: {', '.join(CODEX_AUTH_MODES)}"
        )
    raw_home = values.get("codex_home")
    codex_home: Path | None = None
    if raw_home is not None:
        if not isinstance(raw_home, str):
            raise DatabaseConfigurationError(f"{_FILE} [codex].codex_home must be a string")
        if raw_home.strip():
            codex_home = Path(raw_home.strip())
    network_access = values.get("network_access", False)
    if not isinstance(network_access, bool):
        raise DatabaseConfigurationError(f"{_FILE} [codex].network_access must be true or false")
    startup_timeout = values.get("startup_timeout_seconds", 15.0)
    if isinstance(startup_timeout, bool) or not isinstance(startup_timeout, (int, float)) or not 1.0 <= float(startup_timeout) <= 120.0:
        raise DatabaseConfigurationError(f"{_FILE} [codex].startup_timeout_seconds must be a number in [1, 120]")
    if "instruction_mode" in values:
        # 模式属于智能体版本，不再由部署级指令模式决定提示词内容。
        raise DatabaseConfigurationError(
            f"Delete [codex].instruction_mode from {_FILE}; choose original or custom per agent")
    strict = values.get("strict_isolation", False)
    if not isinstance(strict, bool):
        raise DatabaseConfigurationError("Invalid [codex] strict_isolation")

    def declared(key: str) -> bool:
        value = values.get(key, False)
        if not isinstance(value, bool):
            raise DatabaseConfigurationError(f"{_FILE} [codex].{key} must be true or false")
        return value

    custom_mode = declared("custom_mode")
    isolated_skills = declared("isolated_skills")
    steer = declared("steer")
    raw_profile = values.get("prompt_profile", "")
    if not isinstance(raw_profile, str):
        raise DatabaseConfigurationError(f"{_FILE} [codex].prompt_profile must be a string")
    prompt_profile = raw_profile.strip()
    if prompt_profile and not (
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", prompt_profile) and ".." not in prompt_profile
    ):
        raise DatabaseConfigurationError(f"{_FILE} [codex].prompt_profile must be a simple resource name")
    if custom_mode and not prompt_profile:
        raise DatabaseConfigurationError(f"{_FILE} [codex].prompt_profile is required when custom_mode is true")
    if strict and not isolated_skills:
        raise DatabaseConfigurationError(f"{_FILE} [codex].strict_isolation requires isolated_skills = true")
    raw_features = values.get("features")
    if raw_features is None:
        features = DEFAULT_CODEX_FEATURES
    else:
        if not isinstance(raw_features, dict):
            raise DatabaseConfigurationError(f"{_FILE} [codex.features] must be a table")
        entries: list[tuple[str, bool]] = []
        for name, enabled_flag in raw_features.items():
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", name):
                raise DatabaseConfigurationError(f"{_FILE} [codex.features] keys must be feature names")
            if not isinstance(enabled_flag, bool):
                raise DatabaseConfigurationError(f"{_FILE} [codex.features].{name} must be true or false")
            entries.append((name, enabled_flag))
        features = tuple(sorted(entries))

    def names(key: str) -> tuple[str, ...]:
        entries = values.get(key, [])
        if not isinstance(entries, list) or not all(isinstance(item, str) and item.strip() for item in entries):
            raise DatabaseConfigurationError(f"[codex].{key} must be an array of names")
        return tuple(dict.fromkeys(item.strip() for item in entries))

    try:
        tenants = tuple(str(UUID(value)) for value in names("skill_write_tenants"))
        shell_tenants = tuple(str(UUID(value)) for value in names("native_shell_tenants"))
    except ValueError:
        raise DatabaseConfigurationError("[codex].skill_write_tenants must contain tenant UUIDs") from None
    if shell_tenants and (not strict or network_access or not set(shell_tenants).issubset(tenants)):
        raise DatabaseConfigurationError("Native shell requires isolated write tenants without network access")
    if tenants and not strict:
        raise DatabaseConfigurationError("Codex skill writes require strict_isolation")
    return CodexSettings(
        enabled=enabled,
        codex_bin=codex_bin.strip(),
        strict_isolation=strict,
        skill_write_tenants=tenants, native_shell_tenants=shell_tenants,
        auth_mode=auth_mode.strip(),
        codex_home=codex_home,
        network_access=network_access,
        startup_timeout_seconds=float(startup_timeout),
        custom_mode=custom_mode,
        isolated_skills=isolated_skills,
        steer=steer,
        prompt_profile=prompt_profile,
        feature_flags=features,
    )
