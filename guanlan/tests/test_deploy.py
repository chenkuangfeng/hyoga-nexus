"""离线执行发布脚本，模拟远端 shell 和 Docker，禁止访问真实服务器。"""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("failure", ["", "migration", "config", "health", "reuse"])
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
        ["bash", "scripts/deploy.sh", "--lan"],
        check=False,
        cwd=Path(__file__).resolve().parents[1],
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "FAILURE": failure,
            "GUANLAN_SSH_TARGET": "test@localhost",
            "GUANLAN_REUSE_IMAGE": "1" if failure == "reuse" else "0",
        },
        timeout=20,
    )
    failed = failure not in ("", "reuse")
    assert (result.returncode != 0) == failed
    log = (tmp_path / "events").read_text() if (tmp_path / "events").exists() else ""
    if failure == "config":
        assert not log
        return
    if failure == "reuse":
        assert "load\n" not in log and "buildx" not in log
    else:
        assert log.index("load\n") < log.index("SELECT 1")
    assert "type=bind,src=/home/data/guanlan/warehouse,dst=/app/data/warehouse" in log
    assert "guanlan-prod_warehouse:" not in log
    assert log.index("SELECT 1") < log.index("stop -t 300") < log.index("alembic")
    assert "volume prune" not in log and "system prune" not in log
    assert log.count("image prune -f --filter label=guanlan.deployment=production") == (
        1 if failed else 2
    )
    if failure == "migration":
        assert "rm previous" not in log and "run -d" not in log
    else:
        assert log.count("run -d") == 1
        assert "--log-opt max-file=3" in log
        assert "-p 127.0.0.1:8710:8710 -p 192.168.10.88:8710:8710" in log
