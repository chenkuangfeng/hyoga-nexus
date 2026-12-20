"""Codex CLI version checking and ``app-server`` ``initialize`` capability probing (roadmap 4.1)."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import sys
from dataclasses import dataclass, replace
from typing import Any

from nexus_core.runtime import RuntimeCapabilityMatrix
from nexus_runtimes.capabilities import codex_capability_matrix

from .client import AsyncCodexAppServerClient, CodexAppServerError, build_clean_env, resolve_codex_command

MIN_CODEX_VERSION: tuple[int, int, int] = (0, 125, 0)
_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


@dataclass(frozen=True)
class CodexProbeResult:
    """Outcome of probing a local ``codex`` binary and optional ``initialize`` handshake."""

    available: bool
    version: tuple[int, int, int] | None
    version_text: str | None
    version_supported: bool
    handshake_verified: bool
    server_info: dict[str, Any]
    reason: str | None = None

    @property
    def supports_isolated_skills(self) -> bool:
        """仅接受已通过隔离目录与动态工具回环验证的正式 Linux CLI。"""
        return (self.available and self.version_supported and sys.platform == "linux"
                and self.version_text in {"codex-cli 0.167.2", "codex-cli 0.178.0"})

    @property
    def supports_custom_mode(self) -> bool:
        """已核对默认工具说明并验证工程文档屏蔽效果的 CLI 版本才能运行自定义模式。"""
        return (self.available and self.version_supported and self.version_text in {
            "codex-cli 0.167.2", "codex-cli 0.178.0",
        })

    def capabilities(self, *, mcp_bridge_configured: bool = True) -> RuntimeCapabilityMatrix:
        ok = self.available and self.version_supported
        matrix = codex_capability_matrix(cli_supported=ok, mcp_bridge_configured=mcp_bridge_configured)
        # 仅开放通过实际协议回环的正式版本，避免预发布版本误匹配。
        if (ok and sys.platform == "linux" and self.version_text in
                {"codex-cli 0.167.2", "codex-cli 0.178.0"}):
            return replace(matrix, steer="supported")
        return matrix


def parse_codex_version(text: str) -> tuple[int, int, int] | None:
    """Extract the first ``MAJOR.MINOR.PATCH`` triple from ``codex --version`` output."""
    match = _VERSION_RE.search(text or "")
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def probe_codex_cli_sync(codex_bin: str = "codex", *, timeout: float = 5.0) -> CodexProbeResult:
    """Non-intrusive synchronous CLI binary and version check safe for HTTP capability endpoints."""
    resolved = shutil.which(codex_bin)
    if not resolved and not ("/" in codex_bin or "\\" in codex_bin):
        return CodexProbeResult(
            available=False, version=None, version_text=None,
            version_supported=False, handshake_verified=False, server_info={},
            reason="binary_not_found",
        )
    argv_prefix = resolve_codex_command(codex_bin)
    try:
        completed = subprocess.run(
            [*argv_prefix, "--version"],
            capture_output=True, text=True, errors="replace", timeout=timeout, check=False, env=build_clean_env(),
        )
    except FileNotFoundError:
        return CodexProbeResult(
            available=False, version=None, version_text=None,
            version_supported=False, handshake_verified=False, server_info={},
            reason="binary_not_found",
        )
    except (OSError, subprocess.SubprocessError):
        return CodexProbeResult(
            available=False, version=None, version_text=None,
            version_supported=False, handshake_verified=False, server_info={},
            reason="version_probe_failed",
        )
    raw = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    first_line = raw.splitlines()[0].strip() if raw else ""
    parsed = parse_codex_version(first_line)
    if completed.returncode != 0 or parsed is None:
        return CodexProbeResult(
            available=False, version=parsed, version_text=first_line or None,
            version_supported=False, handshake_verified=False, server_info={},
            reason="version_unparseable",
        )
    if parsed < MIN_CODEX_VERSION:
        return CodexProbeResult(
            available=True, version=parsed, version_text=first_line,
            version_supported=False, handshake_verified=False, server_info={},
            reason="version_below_minimum",
        )
    return CodexProbeResult(
        available=True, version=parsed, version_text=first_line,
        version_supported=True, handshake_verified=False, server_info={},
        reason=None,
    )


async def probe_codex_runtime(
    codex_bin: str = "codex",
    *,
    timeout: float = 10.0,
    codex_home: str | None = None,
) -> CodexProbeResult:
    """Full asynchronous probe: check CLI version, then run an ``initialize`` handshake over stdio."""
    cli = probe_codex_cli_sync(codex_bin, timeout=min(timeout, 5.0))
    if not cli.available or not cli.version_supported:
        return cli
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    home = codex_home
    if not home:
        temp_dir = tempfile.TemporaryDirectory(prefix="nexus_codex_probe_")
        home = temp_dir.name
    client = AsyncCodexAppServerClient(codex_bin=codex_bin, codex_home=home)
    try:
        await client.start()
        info = await client.initialize(timeout=timeout)
        safe_info = {
            key: info[key]
            for key in ("userAgent", "platformOs", "platformFamily")
            if isinstance(info.get(key), str)
        }
        return CodexProbeResult(
            available=True,
            version=cli.version,
            version_text=cli.version_text,
            version_supported=True,
            handshake_verified=True,
            server_info=safe_info,
            reason=None,
        )
    except (CodexAppServerError, OSError, TimeoutError):
        return CodexProbeResult(
            available=True,
            version=cli.version,
            version_text=cli.version_text,
            version_supported=False,
            handshake_verified=False,
            server_info={},
            reason="initialize_failed",
        )
    finally:
        await client.close()
        if temp_dir is not None:
            temp_dir.cleanup()
