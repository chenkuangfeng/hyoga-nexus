"""独立部署 CLI。初始化仅允许写入首个所有者，不覆盖既有账号。"""

import argparse
import time
from getpass import getpass
from pathlib import Path

import uvicorn
from cryptography.fernet import Fernet
from pwdlib import PasswordHash
from pydantic import ValidationError

from . import jobs, service
from .bootstrap import BootstrapError, bootstrap
from .bootstrap.runner import startup
from .config import Settings


def main() -> None:
    """选择单服务或独立入口。重载时仅子进程的应用工厂创建后台循环。"""
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "token", "quant-token", "revoke", "worker", "scheduler", "key", "vacuum-parquet"):
        commands.add_parser(name)
    boot = commands.add_parser("bootstrap", help="检查并补齐系统内置记录")
    boot.add_argument("--check", action="store_true", help="只读检查，缺项时退出码为 1")
    serve = commands.add_parser("serve", help="合并启动 API、任务执行和调度")
    serve.add_argument("--reload", action="store_true", help="监视后端源码")
    serve.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    cmd = args.command
    if cmd == "serve":
        uvicorn.run(
            "guanlan.api:create_service",
            factory=True,
            host=args.host,
            port=8710,
            workers=1,
            reload=args.reload,
            reload_dirs=[str(Path(__file__).parent)] if args.reload else None,
        )
        return
    if cmd == "key":
        print(Fernet.generate_key().decode())
        return
    if cmd == "bootstrap":
        try:
            report = bootstrap(Settings(), check=args.check)
        except ValidationError:
            parser.exit(2, "[Bootstrap] 请检查观澜 .env 和数据库连接配置\n")
        except BootstrapError as exc:
            parser.exit(2, f"[Bootstrap] {exc}\n")
        print(report)
        if args.check and report.items:
            raise SystemExit(1)
        return
    cfg = Settings()
    if cmd == "vacuum-parquet":
        from .warehouse import vacuum

        with cfg.db() as db:
            print(vacuum(db))
        return
    if cmd in ("scheduler","worker"):
        # 单独部署时也在独立线程做本地质量检查，不拖延调度心跳。
        from threading import Thread

        from .background import quality_loop

        startup(cfg)
        for role in (("quality","review","selection") if cmd=="scheduler" else ("quant",)):
            Thread(target=quality_loop, args=(cfg,role), daemon=True).start()
        if cmd == "worker":
            for _ in range(cfg.worker_concurrency - 1):
                Thread(target=quality_loop, args=(cfg, "worker"), daemon=True).start()
            quality_loop(cfg, "worker")
            return
    if cmd == "scheduler":
        while True:
            with cfg.db() as db:
                jobs.schedule(db)
            jobs.score_after_close(cfg)
            time.sleep(60)
    with cfg.db() as db:
        if cmd == "init":
            password = getpass("设置工作台密码（12～256 字符）：")
            if not 12 <= len(password) <= 256 or password != getpass("再次输入："):
                raise SystemExit("密码长度或两次输入不符合要求")
            if not db.execute(
                "INSERT INTO owner_account(password_hash) VALUES(%s) ON CONFLICT DO NOTHING",
                (PasswordHash.recommended().hash(password),),
            ).rowcount:
                raise SystemExit("已初始化")
            service.audit(db, "initialized")
        elif cmd in ("token", "quant-token"):
            print(service.issue(db, "quant" if cmd == "quant-token" else "probe"))
        else:
            db.execute("DELETE FROM access_key")
            service.audit(db, "revoke_all")


if __name__ == "__main__":
    main()
