"""Asynchronous newline-delimited JSON-RPC 2.0 client for ``codex app-server --listen stdio://``.

Designed for Nexus's single-event-loop multi-Run worker:
- Environment is scrubbed to a minimal OS allowlist so database URLs, encryption keys and sibling
  secrets never leak into the ``codex`` subprocess tree.
- The subprocess runs in its own POSIX session/process group (``start_new_session=True``) so
  ``close()`` terminates both ``codex`` and any child MCP/command processes it spawned.
- Outbound ``-32001`` overload errors retry with bounded exponential backoff + symmetric jitter,
  honoring cancellation and sharing a single timeout across retries.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import platform
import random
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nexus_core.runtime import CancellationTokenPort

from .buffer import AppServerWireEvent, WireBuffer

#: 16 MiB per JSON-RPC line so large ``aggregatedOutput`` payloads never hit asyncio's 64 KiB default.
STDIO_LINE_LIMIT = 16 * 1024 * 1024
OVERLOAD_ERROR_CODE = -32001
TRANSPORT_CLOSED_CODE = -32000

_ENV_ALLOWLIST = (
    "PATH",
    "PATHEXT",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMSPEC",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "WINDIR",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TMPDIR",
    "TMP",
    "TEMP",
    "USER",
    "USERNAME",
    "LOGNAME",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
)

_CMD_JS_RE = re.compile(r'["\']?([^"\'\r\n]*?codex\.js)["\']?', re.IGNORECASE)


def _resolve_windows_npm_shim(shim_path: Path) -> list[str] | None:
    """Resolve a Windows npm/pnpm/yarn ``codex.cmd`` shim directly to native ``codex.exe`` or ``node codex.js``.

    Bypassing ``cmd.exe`` prevents batch meta-character mangling on ``-c key="value"`` TOML overrides and
    attaches stdio JSON-RPC pipes directly to the Codex process.
    """
    shim_dir = shim_path.parent
    candidate_js: list[Path] = [shim_dir / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"]
    with contextlib.suppress(OSError):
        raw = shim_path.read_text(encoding="utf-8", errors="ignore")[:16384]
        for match in _CMD_JS_RE.finditer(raw):
            token = match.group(1)
            for marker in ("%~dp0\\", "%~dp0/", "%~dp0", "%dp0%\\", "%dp0%/", "%dp0%"):
                if token.lower().startswith(marker.lower()):
                    token = str(shim_dir / token[len(marker):])
                    break
            candidate_js.insert(0, Path(token))

    for js_path in candidate_js:
        if not js_path.is_file():
            continue
        pkg_root = js_path.resolve().parent.parent
        node_modules_dir = pkg_root.parent.parent
        machine = (os.environ.get("PROCESSOR_ARCHITECTURE") or "").lower()
        targets = (
            [
                ("@openai/codex-win32-arm64", "aarch64-pc-windows-msvc"),
                ("@openai/codex-win32-x64", "x86_64-pc-windows-msvc"),
            ]
            if "arm" in machine
            else [
                ("@openai/codex-win32-x64", "x86_64-pc-windows-msvc"),
                ("@openai/codex-win32-arm64", "aarch64-pc-windows-msvc"),
            ]
        )
        for pkg_name, triple in targets:
            # npm 可将平台包安装在 codex 自己的 node_modules 下，或提升到同级。
            for vendor_root in (pkg_root / "node_modules" / pkg_name / "vendor",
                                node_modules_dir / pkg_name / "vendor", pkg_root / "vendor"):
                native_exe = vendor_root / triple / "bin" / "codex.exe"
                if native_exe.is_file():
                    return [str(native_exe)]
        local_node = shim_dir / "node.exe"
        node_bin = str(local_node) if local_node.is_file() else shutil.which("node")
        if node_bin:
            return [node_bin, str(js_path)]
    return None


def resolve_codex_command(codex_bin: str) -> list[str]:
    """Resolve ``codex_bin`` to an ``asyncio.create_subprocess_exec``-compatible argv prefix."""
    resolved = shutil.which(codex_bin)
    if not resolved and Path(codex_bin).is_file():
        resolved = str(Path(codex_bin))
    if not resolved:
        return [codex_bin]
    if os.name == "nt" and Path(resolved).suffix.lower() in (".cmd", ".bat"):
        direct = _resolve_windows_npm_shim(Path(resolved))
        if direct is not None:
            return direct
        comspec = os.environ.get("COMSPEC") or shutil.which("cmd.exe") or "cmd.exe"
        return [comspec, "/d", "/c", resolved]
    return [resolved]


#: 官方 npm 包在 Unix 下的原生二进制布局。命名权限档位只挂载显式列出的根，
#: 因此 CLI 在沙箱内重建命令进程时必须能再次读取自身安装路径。
_NPM_NATIVE_BINARIES = {
    ("linux", "x86_64"): ("@openai/codex-linux-x64", "x86_64-unknown-linux-musl"),
    ("linux", "aarch64"): ("@openai/codex-linux-arm64", "aarch64-unknown-linux-musl"),
    ("darwin", "x86_64"): ("@openai/codex-darwin-x64", "x86_64-apple-darwin"),
    ("darwin", "arm64"): ("@openai/codex-darwin-arm64", "aarch64-apple-darwin"),
}


def _npm_native_binary_dir(js_path: Path) -> Path | None:
    """从 npm 包装器定位平台原生二进制目录，找不到时不猜测其他安装位置。"""
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64"}.get(machine, machine)
    entry = _NPM_NATIVE_BINARIES.get((sys.platform, machine))
    if entry is None:
        return None
    package, triple = entry
    pkg_root = js_path.resolve().parent.parent
    node_modules_dir = pkg_root.parent.parent
    for vendor_root in (pkg_root / "node_modules" / package / "vendor",
                        node_modules_dir / package / "vendor", pkg_root / "vendor"):
        binary = vendor_root / triple / "bin" / "codex"
        if binary.is_file():
            return binary.parent
    return None


def codex_sandbox_read_paths(codex_bin: str) -> tuple[str, ...]:
    """列出命名权限档位需要只读放行的 CLI 安装路径。

    Codex 在执行模型命令时会于沙箱内重新执行自身；只列出工作区和命令行覆盖项时，
    安装在用户主目录的 CLI 会被挡在挂载根之外，``bwrap`` 报 ``execvp ...: No such file
    or directory``。这里只返回实际存在的可执行文件及其同目录辅助程序，不放行整个主目录。
    """
    roots: dict[str, None] = {}
    for argument in resolve_codex_command(codex_bin):
        path = Path(argument)
        if not path.is_file():
            continue
        resolved = path.resolve()
        roots[str(resolved)] = None
        if resolved.suffix.lower() == ".js":
            native_dir = _npm_native_binary_dir(resolved)
            if native_dir is not None:
                roots[str(native_dir)] = None
        else:
            roots[str(resolved.parent)] = None
    return tuple(roots)


_SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bnxr_[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[^\s'\",]+"),
)


def build_clean_env(
    *,
    codex_home: str | None = None,
    extra_env: dict[str, str] | None = None,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Construct a secret-scrubbed environment for ``codex app-server``."""
    source = os.environ if base_env is None else base_env
    clean = {key: source[key] for key in _ENV_ALLOWLIST if key in source and isinstance(source[key], str)}
    clean.setdefault("RUST_LOG", "warn")
    if codex_home:
        clean["CODEX_HOME"] = codex_home
    if extra_env:
        for key, value in extra_env.items():
            if isinstance(key, str) and key and isinstance(value, str):
                clean[key] = value
    return clean


def redact_diagnostic_text(text: str, *, extra_secrets: tuple[str, ...] = ()) -> str:
    """Strip bearer tokens, API keys and caller-supplied secret values from stderr diagnostics."""
    cleaned = text or ""
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


@dataclass
class CodexAppServerError(RuntimeError):
    """JSON-RPC error returned by ``codex app-server``."""

    code: int
    message: str
    data: Any = None

    def __str__(self) -> str:
        return f"codex app-server error {self.code}: {self.message}"


class CodexTransportClosedError(CodexAppServerError):
    """The stdio pipe closed or ``close()`` terminated the subprocess while a request was in flight."""


class AsyncCodexAppServerClient:
    """Bidirectional JSON-RPC 2.0 client over ``codex app-server --listen stdio://``."""

    def __init__(
        self,
        *,
        codex_bin: str = "codex",
        command: tuple[str, ...] = (),
        codex_home: str | None = None,
        cwd: str | None = None,
        extra_args: list[str] | tuple[str, ...] = (),
        extra_env: dict[str, str] | None = None,
        redact_secrets: tuple[str, ...] = (),
    ) -> None:
        self._codex_bin = codex_bin
        self._command = command
        self._codex_home = codex_home
        self._cwd = cwd
        self._extra_args = tuple(extra_args)
        self._extra_env = dict(extra_env or {})
        self._redact_secrets = tuple(s for s in redact_secrets if s)

        self._proc: asyncio.subprocess.Process | None = None
        self._next_id = 1
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._events = WireBuffer()
        self._stderr_tail: list[str] = []
        self._stdout_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._initialized = False
        self._closed = False
        self._eof_seen = False
        self._line_limit_hit = False

    @property
    def returncode(self) -> int | None:
        return None if self._proc is None else self._proc.returncode

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None and not self._closed

    async def start(self) -> None:
        """Spawn the ``codex app-server`` subprocess and start pipe reader tasks."""
        if self._proc is not None:
            return
        env = build_clean_env(codex_home=self._codex_home, extra_env=self._extra_env)
        cmd = [*(self._command or resolve_codex_command(self._codex_bin)), "app-server", "--listen", "stdio://", *self._extra_args]
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self._cwd,
            env=env,
            limit=STDIO_LINE_LIMIT,
            start_new_session=(os.name != "nt"),
        )
        self._stdout_task = asyncio.create_task(self._read_stdout())
        self._stderr_task = asyncio.create_task(self._read_stderr())

    async def initialize(
        self,
        *,
        client_name: str = "hyoga-nexus",
        client_title: str = "Hyoga Nexus",
        client_version: str = "0.1.0",
        capabilities: dict[str, Any] | None = None,
        timeout: float = 15.0,
        token: CancellationTokenPort | None = None,
    ) -> dict[str, Any]:
        """Perform the ``initialize`` request followed by ``initialized`` notification."""
        if self._initialized:
            raise RuntimeError("codex app-server client already initialized")
        if self._proc is None:
            await self.start()
        result = await self.request(
            "initialize",
            {
                "clientInfo": {"name": client_name, "title": client_title, "version": client_version},
                "capabilities": capabilities or {},
            },
            timeout=timeout,
            token=token,
        )
        await self.notify("initialized")
        self._initialized = True
        return result

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
        token: CancellationTokenPort | None = None,
        overload_retries: int = 3,
        base_backoff_seconds: float = 0.5,
        on_attempt: Callable[[], Awaitable[None] | None] | None = None,
    ) -> dict[str, Any]:
        """Send a JSON-RPC request and await its result, with ``-32001`` overload backoff."""
        # 包含退避、写入及等待响应的总截止时间。超时后不重放结果未知的调用。
        async with asyncio.timeout(timeout):
            return await self._request_with_retries(
                method, params, timeout, token, overload_retries, base_backoff_seconds, on_attempt
            )

    async def _request_with_retries(
        self, method: str, params: dict[str, Any] | None, timeout: float,
        token: CancellationTokenPort | None, overload_retries: int, base_backoff_seconds: float,
        on_attempt: Callable[[], Awaitable[None] | None] | None,
    ) -> dict[str, Any]:
        attempt = 0
        while True:
            if on_attempt is not None:
                maybe = on_attempt()
                if asyncio.iscoroutine(maybe):
                    await maybe
            try:
                return await self._request_once(method, params, timeout=timeout, token=token)
            except CodexAppServerError as exc:
                if isinstance(exc, CodexTransportClosedError) or exc.code != OVERLOAD_ERROR_CODE:
                    raise
                if attempt >= overload_retries:
                    raise
                delay = min(8.0, base_backoff_seconds * (2 ** attempt)) * (0.75 + 0.5 * random.random())
                attempt += 1
                await self._sleep_cancellable(delay, token)

    async def _request_once(
        self,
        method: str,
        params: dict[str, Any] | None,
        *,
        timeout: float,
        token: CancellationTokenPort | None,
    ) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        rid = self._next_id
        self._next_id += 1
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[rid] = fut
        try:
            await self._send({"id": rid, "method": method, "params": params or {}})
        except Exception:
            self._pending.pop(rid, None)
            raise
        cancel_task: asyncio.Task[Any] | None = None
        try:
            if token is not None:
                cancel_task = asyncio.create_task(token.wait())
                done, _ = await asyncio.wait(
                    {fut, cancel_task},
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if cancel_task in done and not fut.done():
                    raise asyncio.CancelledError("codex request cancelled by platform token")
                if not done:
                    raise TimeoutError(f"codex app-server method {method!r} timed out after {timeout}s")
                msg = fut.result()
            else:
                msg = await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(rid, None)
            if cancel_task is not None:
                cancel_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cancel_task
        if "error" in msg:
            err = msg["error"] if isinstance(msg["error"], dict) else {}
            code = int(err.get("code", -1)) if isinstance(err.get("code"), int) else -1
            message = str(err.get("message") or "")
            data = err.get("data")
            if msg.get("transportLost"):
                raise CodexTransportClosedError(code=code, message=message, data=data)
            raise CodexAppServerError(code=code, message=message, data=data)
        result = msg.get("result")
        return result if isinstance(result, dict) else {}

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Send a JSON-RPC notification (no ``id``)."""
        await self._send({"method": method, "params": params or {}})

    async def respond(self, request_id: Any, result: dict[str, Any]) -> None:
        """Send a JSON-RPC response to a server-initiated request (e.g. approval prompt)."""
        await self._send({"id": request_id, "result": result})

    async def respond_error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        """Send a JSON-RPC error response to an unsupported server-initiated request."""
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        await self._send({"id": request_id, "error": error})

    async def next_event(
        self,
        *,
        timeout: float = 0.5,
        token: CancellationTokenPort | None = None,
    ) -> AppServerWireEvent | None:
        """Await the next notification, server request or EOF; returns ``None`` on poll timeout."""
        # 先等可读信号，再同步取出消息，避免轮询超时和数据到达竞态吞掉事件。
        if self._events.qsize():
            return self._events.get_nowait()
        get_task = asyncio.create_task(self._events.ready.wait())
        cancel_task = asyncio.create_task(token.wait()) if token is not None else None
        wait_set: set[asyncio.Task[Any]] = {get_task}
        if cancel_task is not None:
            wait_set.add(cancel_task)
        try:
            done, _ = await asyncio.wait(wait_set, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if get_task in done:
                return self._events.get_nowait()
            return None
        finally:
            if not get_task.done():
                get_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await get_task
            if cancel_task is not None and not cancel_task.done():
                cancel_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cancel_task

    def drain_nowait(self, limit: int = 16) -> list[AppServerWireEvent]:
        """Drain up to ``limit`` already-queued wire events without waiting."""
        drained: list[AppServerWireEvent] = []
        for _ in range(limit):
            try:
                event = self._events.get_nowait()
            except asyncio.QueueEmpty:
                break
            drained.append(event)
            if event.kind == "eof":
                break
        return drained

    @property
    def buffer_overflowed(self) -> bool:
        """缓冲超限时消费者必须中断，不能把残缺输出当作完整结果。"""
        return self._events.overflowed

    def buffer_metrics(self) -> dict[str, int]:
        """返回不含内容的缓冲高水位和合并计数。"""
        return {"peak_wire_bytes": self._events.peak_bytes, "peak_batches": self._events.peak_batches,
                "merged_deltas": self._events.merged}

    def stderr_tail(self, lines: int = 20) -> list[str]:
        """Return the last ``lines`` sanitized lines of stderr."""
        return [
            redact_diagnostic_text(line, extra_secrets=self._redact_secrets)
            for line in self._stderr_tail[-lines:]
        ]

    async def transport_diagnostics(self) -> dict[str, str | int]:
        """在主动清理前短暂等待自然退出，只返回退出码和固定分类。

        stdout EOF、stderr 和进程退出回调可能乱序。管道断开时进程也可能仍在运行，
        因此总共最多等待 250 ms，不把 close() 发出的终止信号误记为故障。
        """
        details: dict[str, str | int] = {}
        if self._proc is not None and not self._closed:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(0.25):
                    await self._proc.wait()
                    if self._stderr_task is not None:
                        await asyncio.shield(self._stderr_task)
            if self._proc.returncode is not None:
                details["exit_code"] = self._proc.returncode
        tail = "\n".join(self.stderr_tail()).lower()
        if self._line_limit_hit:
            details["diagnostic"] = "line_limit"
        elif ("permission denied" in tail or "access is denied" in tail
              or (os.name == "nt" and "os error 5)" in tail)):
            details["diagnostic"] = "permission"
        elif any(s in tail for s in ("no space left on device", "not enough space on the disk")):
            details["diagnostic"] = "disk_full"
        elif any(s in tail for s in ("wire_api =", "error loading config", "failed to load config",
                                     "toml parse error", "invalid configuration",
                                     "unknown configuration field", "unrecognized configuration setting")):
            details["diagnostic"] = "configuration"
        return details

    async def close(self, *, grace_seconds: float = 2.0) -> None:
        """Close stdin and terminate the entire ``codex`` subprocess group."""
        if self._closed:
            return
        self._closed = True
        self._fail_pending("codex app-server client closed")
        proc = self._proc
        if proc is not None:
            if proc.stdin is not None:
                with contextlib.suppress(Exception):
                    proc.stdin.close()
            await self._terminate_process_group(proc, grace_seconds=grace_seconds)
        for task in (self._stdout_task, self._stderr_task):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def _terminate_process_group(self, proc: asyncio.subprocess.Process, *, grace_seconds: float) -> None:
        if proc.returncode is not None:
            return
        pgid: int | None = None
        if os.name != "nt" and proc.pid:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                pgid = os.getpgid(proc.pid)
        if pgid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(pgid, signal.SIGTERM)
        else:
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=grace_seconds)
            return
        except TimeoutError:
            pass
        if pgid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(pgid, signal.SIGKILL)
        elif os.name == "nt" and proc.pid:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=3.0,
                    check=False,
                )
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.kill()
        else:
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.kill()
        with contextlib.suppress(TimeoutError, Exception):
            await asyncio.wait_for(proc.wait(), timeout=1.0)

    async def _send(self, payload: dict[str, Any]) -> None:
        if self._closed or self._eof_seen or self._proc is None or self._proc.stdin is None or self._proc.stdin.is_closing():
            raise CodexTransportClosedError(code=TRANSPORT_CLOSED_CODE, message="codex app-server stdin is closed")
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            try:
                self._proc.stdin.write(line)
                await self._proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise CodexTransportClosedError(
                    code=TRANSPORT_CLOSED_CODE, message="codex app-server pipe write failed"
                ) from exc

    async def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        reader = self._proc.stdout
        try:
            while True:
                try:
                    raw = await reader.readline()
                except ValueError:
                    # StreamReader.readline 将 LimitOverrunError 包装为 ValueError。
                    self._line_limit_hit = True
                    break
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                has_id = "id" in msg and msg["id"] is not None
                has_method = isinstance(msg.get("method"), str) and bool(msg["method"])
                if has_id and not has_method:
                    fut = self._pending.pop(msg["id"], None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                elif has_id and has_method:
                    if not self._events.offer(AppServerWireEvent("server_request", msg), len(raw)):
                        break
                elif has_method:
                    if not self._events.offer(AppServerWireEvent("notification", msg), len(raw)):
                        break
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            self._eof_seen = True
            self._fail_pending("codex app-server stdout closed")
            self._events.offer(AppServerWireEvent("eof", {}), 0)

    async def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        reader = self._proc.stderr
        try:
            while True:
                try:
                    raw = await reader.readline()
                except ValueError:
                    # 超长诊断行已被丢弃，继续排空以免子进程阻塞。
                    continue
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    self._stderr_tail.append(line[:2000])
                    if len(self._stderr_tail) > 60:
                        del self._stderr_tail[:-40]
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    def _fail_pending(self, reason: str) -> None:
        if not self._pending:
            return
        pending = list(self._pending.values())
        self._pending.clear()
        synthetic = {"error": {"code": TRANSPORT_CLOSED_CODE, "message": reason}, "transportLost": True}
        for fut in pending:
            if not fut.done():
                fut.set_result(synthetic)

    @staticmethod
    async def _sleep_cancellable(seconds: float, token: CancellationTokenPort | None) -> None:
        if token is None:
            await asyncio.sleep(seconds)
            return
        waiter = asyncio.create_task(token.wait())
        try:
            done, _ = await asyncio.wait({waiter}, timeout=seconds)
            if waiter in done:
                raise asyncio.CancelledError("codex backoff cancelled")
        finally:
            if not waiter.done():
                waiter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await waiter
