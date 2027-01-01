"""离线执行发布脚本，模拟远端 shell 和 Docker，禁止访问真实服务器。"""

import hashlib
import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "failure",
    [
        "",
        "migration",
        "config",
        "health",
        "reuse",
        "backup",
        "rotation",
        "fallback",
        "digest",
        "driver",
        "cache",
    ],
)
def test_remote_deployment(tmp_path, failure):
    """验证压缩流传输、远端提权、失败时停止后续动作以及清理范围。"""
    prod = tmp_path / "guanlan-prod"
    prod.mkdir()
    if failure != "config":
        (prod / ".env").write_text(
            "GUANLAN_DATABASE_URL=postgresql://guanlan:test@host.docker.internal:15432/guanlan\nGUANLAN_MASTER_KEY=test\n"
        )
        if failure in ("migration", "health", "reuse", "backup", "rotation"):
            (prod / ".retain-releases").touch()
        for i in range(3):
            prefix = f"pre-{3 - i:08x}-2026010{i + 1}000000"
            checks = []
            for ext in ("dump", "tar"):
                filename = f"{prefix}.{ext}"
                (prod / filename).write_bytes(b"old")
                checks.append(f"{hashlib.sha256(b'old').hexdigest()}  {filename}\n")
            (prod / f"{prefix}.sha256").write_text("".join(checks))
        (prod / "pre-11111111-20250101000000.dump").touch()
        (prod / "manual.tar").touch()
    for name, body in {
        "ssh": 'export REMOTE=1; exec sh -c "$4"',
        "sleep": "exit 0",
        "sudo": '[[ $1 == -n && $2 == docker ]]; shift; ELEVATED=1 exec "$@"',
        "docker": """
if [[ ${REMOTE:-} ]]; then [[ ${ELEVATED:-} == 1 ]]; fi
echo "$*" >> "$HOME/events"
if [[ -z ${REMOTE:-} && $1 == image && $2 == prune ]]; then touch "$HOME/local-cleaned"; fi
case "$*" in
  version*) echo linux/amd64 ;;
  "system df"*) echo "Images 1GB" ;;
  "buildx inspect guanlan-release") if [[ $FAILURE == driver ]]; then echo "Driver: docker"; else echo "Driver: docker-container"; fi ;;
  "buildx prune --help") echo --max-used-space ;;
  "buildx prune --builder guanlan-release --max-used-space 5GB --force") [[ $FAILURE != cache ]]; echo "Total: 1GB" ;;
  "buildx du"*) echo "Total: 4GB" ;;
  "buildx build --builder guanlan-release "*) tar tf - > "$HOME/files"; grep -qx Dockerfile "$HOME/files"
    while [[ $1 != --metadata-file ]]; do shift; done
    case "$FAILURE" in
      fallback) printf '{"containerimage.digest":"sha256:%064d"}' 0 > "$2"; printf 'exporting config sha256:%064d ' 1 ;;
      digest) printf '{"containerimage.digest":"sha256:%064d","containerimage.config.digest":"sha256:%064d"}' 3 1 > "$2" ;;
      *) printf '{"containerimage.digest":"sha256:%064d","containerimage.config.digest":"sha256:%064d"}' 0 1 > "$2" ;;
    esac ;;
  port*) echo 172.17.0.1:15432 ;;
  "inspect -f {{.Image}}"*) if [[ $FAILURE == reuse ]]; then printf 'sha256:%064d' 0; else printf 'sha256:%064d' 2; fi ;;
  "exec guanlan-pg pg_dump"*) [[ $FAILURE != backup ]]; echo archive ;;
  "exec -i guanlan-pg pg_restore"*) grep -qx archive ;;
  *"--entrypoint tar"*) tar cf - --files-from /dev/null ;;
  "image inspect -f "*Labels*) echo production ;;
  tag*) echo "$3" > "$HOME/rollback" ;;
  "image ls"*) if [[ -n ${REMOTE:-} && -f $HOME/rollback ]]; then cat "$HOME/rollback"; fi
    echo guanlan-app:27dcdcfb; echo guanlan-app:before-4bba16b1; echo guanlan-app:manual; echo other:before-12345678 ;;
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
    assert not list(tmp_path.glob("guanlan-release.*"))
    failed = failure not in ("", "reuse", "rotation", "fallback", "cache")
    assert (result.returncode != 0) == failed
    log = (tmp_path / "events").read_text() if (tmp_path / "events").exists() else ""
    assert (tmp_path / "local-cleaned").exists() == (not failed and failure != "reuse")
    if failure == "config":
        assert not log
        return
    assert "volume prune" not in log and "system prune" not in log
    assert "builder prune" not in log
    assert (
        "buildx prune --builder guanlan-release --max-used-space 5GB --force" in log
    ) == (not failed and failure != "reuse")
    if failure in ("driver", "digest"):
        assert "load\n" not in log and "stop -t" not in log
        return
    if failure == "reuse":
        assert "load\n" not in log and "buildx" not in log
    else:
        assert log.index("load\n") < log.index("SELECT 1")
    assert "type=bind,src=/home/data/guanlan/warehouse,dst=/app/data/warehouse" in log
    assert "guanlan-prod_warehouse:" not in log
    assert "image rm guanlan-app:manual" not in log and "image rm other:" not in log
    assert (prod / "manual.tar").exists()
    assert (prod / "pre-11111111-20250101000000.dump").exists()
    if failure in ("", "fallback", "cache"):
        assert "pg_dump" not in log and "tag sha256:" in log
        assert log.count("image rm guanlan-app:27dcdcfb") == 2
        assert (
            log.index("run -d")
            < log.index("image rm")
            < log.index("buildx prune --builder")
        )
        assert log.count("system df") == 4
        assert log.count("buildx du --builder guanlan-release") == 2
        assert "image rm " + (tmp_path / "rollback").read_text().strip() not in log
        assert (prod / "pre-00000003-20260101000000.dump").exists()
        return
    assert (prod / "pre-00000003-20260101000000.dump").exists() == failed
    if not failed:
        for ext in ("dump", "tar", "sha256"):
            assert len(list(prod.glob(f"pre-*.{ext}"))) == (2 if ext == "dump" else 1)
    assert ("image rm guanlan-app:before-4bba16b1" in log) == (failure == "rotation")
    if failure == "backup":
        assert "start previous" in log and "alembic" not in log
        return
    assert log.index("stop -t 300") < log.index("pg_dump") < log.index("pg_restore")
    assert log.index("SELECT 1") < log.index("stop -t 300") < log.index("alembic")
    assert "volume prune" not in log and "system prune" not in log
    assert log.count("image prune -f --filter label=guanlan.deployment=production") == (
        0 if failed else 1 if failure == "reuse" else 2
    )
    if failure == "migration":
        assert "rm previous" not in log and "run -d" not in log
    else:
        assert log.count("run -d") == 1
        assert "--log-opt max-file=3" in log
        assert "-p 127.0.0.1:8710:8710 -p 192.168.10.88:8710:8710" in log
