"""Linux Codex 的 Run 级技能挂载。只有宿主 Worker 可向源目录原子发布文件。"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from threading import Lock

from nexus_core.runtime import RuntimeFault
from nexus_skills.versions import content_hash


class SkillMount:
    """在独立挂载命名空间暴露 /skills。仅支持无第三方依赖的 Python 和 Node。"""

    def __init__(self, parent: Path):
        self.source = parent / "published"
        self.source.mkdir(mode=0o700)
        self.lock = Lock()
        self.interpreters = {}

    def command(self, executable, home, workspace, outputs):
        """生成 CLI 启动前缀，并以同样的挂载检查只读属性与可见解释器。"""
        binary = Path(shutil.which(executable) or executable).resolve()
        if binary.name == "codex.js":
            candidates = list(binary.parents[1].glob("node_modules/@openai/codex-linux-*/vendor/*/bin/codex"))
            if len(candidates) != 1:
                raise RuntimeFault("runtime_capability_unavailable")
            binary = candidates[0]
        prefix = ["/usr/bin/bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc",
                  "--unshare-uts", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                  "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
                  "--ro-bind", str(binary), "/runtime/bin/codex", "--ro-bind", str(self.source), "/skills",
                  "--setenv", "PATH", "/runtime/bin:/runtime/codex-path:/runtime:/usr/bin:/bin", "--setenv", "SHELL", "/bin/bash"]
        for resource in ("codex-resources/bwrap", "codex-path/rg", "bin/codex-code-mode-host"):
            host = binary.parents[1] / resource
            if host.is_file():
                prefix.extend(["--ro-bind", str(host), "/runtime/" + resource])
        for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/lib64", "/usr/share/nodejs",
                     "/etc/ssl/certs", "/etc/resolv.conf", "/etc/hosts"):
            if Path(path).exists():
                prefix.extend(["--ro-bind", path, path])
        for path in (home, workspace, outputs):
            if path.resolve() != path or not path.is_dir():
                raise RuntimeFault("runtime_capability_unavailable")
            prefix.extend(["--bind", str(path), str(path)])
        for suffix, host, dest in ((".py", "/usr/bin/python3", "/runtime/python3"),
                                   (".js", "/usr/bin/node", "/runtime/node")):
            if Path(host).is_file():
                prefix.extend(["--ro-bind", str(Path(host).resolve()), dest])
                self.interpreters[suffix] = dest
        prefix.extend(["--chdir", str(workspace), "--"])
        for interpreter in self.interpreters.values():
            subprocess.run([*prefix, interpreter, "--version"], check=True, timeout=5, env={},
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([*prefix, "/bin/sh", "-c", "test -r /skills && ! test -w /skills"],
                       check=True, timeout=5, env={})
        return [*prefix, "/runtime/bin/codex"]

    def publish(self, version, digest, files, *, executable):
        """校验完整发布包，拒绝跨目录路径，未获脚本权限时不交付脚本。"""
        text = {k: v for k, v in files.items() if k != "SKILL.md" and isinstance(v, str)}
        binary = {k: v for k, v in files.items() if isinstance(v, bytes)}
        if content_hash(files["SKILL.md"], text, binary) != digest:
            raise RuntimeFault("skill_integrity_failed")
        if any(p in files for p in ("requirements.txt", "package.json", "package-lock.json")):
            executable = False
        selected = {}
        interpreters = {}
        for name, value in files.items():
            if "\\" in name or any(part in ("", ".", "..") for part in name.split("/")):
                raise RuntimeFault("skill_integrity_failed")
            if name.startswith("scripts/"):
                interpreter = self.interpreters.get(Path(name).suffix)
                if not executable or not interpreter or not isinstance(value, str):
                    continue
                interpreters[name] = interpreter
            selected[name] = value
        key = str(version) + ("-exec" if interpreters else "-read")
        if not key.replace("-", "").isalnum():
            raise RuntimeFault("skill_integrity_failed")
        target = self.source / key
        with self.lock:
            if not target.exists():
                staging = Path(tempfile.mkdtemp(dir=self.source.parent))
                try:
                    for name, data in selected.items():
                        path = staging / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(data.encode() if isinstance(data, str) else data)
                    os.rename(staging, target)
                finally:
                    if staging.exists():
                        shutil.rmtree(staging)
        root = "/skills/" + key
        return {"root": root, "entry": root + "/SKILL.md", "files": sorted(selected),
                "interpreters": interpreters, "executable": bool(interpreters),
                "reason": None if interpreters else "script_or_environment_unavailable"}
