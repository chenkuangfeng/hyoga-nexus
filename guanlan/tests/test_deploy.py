"""离线执行发布脚本，模拟远端 shell 和 Docker，禁止访问真实服务器。"""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("failure", ["", "migration", "config", "health"])
def test_remote_deployment(tmp_path, failure):
    """验证压缩流传输、远端提权、失败时停止后续动作以及清理范围。"""
    prod = tmp_path / "guanlan-prod"
    prod.mkdir()
    if failure != "config":
        (prod / ".env").write_text(
            "GUANLAN_DATABASE_URL=postgresql://test\nGUANLAN_MASTER_KEY=test\n"
        )
    for name, body in {
        "ssh": 'export REMOTE=1; exec sh -c "$4"',
        "sleep": "exit 0",
        "sudo": '[[ $1 == -n && $2 == docker ]]; shift; ELEVATED=1 exec "$@"',
        "docker": """
if [[ ${REMOTE:-} ]]; then [[ ${ELEVATED:-} == 1 ]]; fi
echo "$*" >> "$HOME/events"
case "$*" in
  version*) echo linux/amd64 ;;
  buildx*) tar tf - > "$HOME/files"; grep -qx Dockerfile "$HOME/files" ;;
  "image inspect"*) printf 'sha256:%064d\\n' 0 ;;
  save*) echo payload ;;
  load) gzip -dc | grep -qx payload ;;
  "ps -aq"*) echo previous ;;
  inspect*) echo production ;;
  *"alembic upgrade head") [[ $FAILURE != migration ]] ;;
  exec*) [[ $FAILURE != health ]] ;;
esac
""",
    }.items():
        stub = tmp_path / name
        stub.write_text("#!/bin/bash\nset -euo pipefail\n" + body)
        stub.chmod(0o755)
    result = subprocess.run(
        ["bash", "scripts/deploy.sh"],
        check=False,
        cwd=Path(__file__).resolve().parents[1],
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "FAILURE": failure,
            "GUANLAN_SSH_TARGET": "test@localhost",
        },
        timeout=20,
    )
    assert (result.returncode != 0) == bool(failure)
    log = (tmp_path / "events").read_text() if (tmp_path / "events").exists() else ""
    if failure == "config":
        assert not log
        return
    assert (
        log.index("load\n")
        < log.index("SELECT 1")
        < log.index("stop -t 300")
        < log.index("alembic")
    )
    assert "volume prune" not in log and "system prune" not in log
    assert log.count("image prune -f --filter label=guanlan.deployment=production") == (
        1 if failure else 2
    )
    if failure == "migration":
        assert "rm previous" not in log and "run -d" not in log
    else:
        assert log.count("run -d") == 1
        assert "--log-opt max-file=3" in log
