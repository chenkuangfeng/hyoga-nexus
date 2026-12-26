"""独立部署 CLI。初始化仅允许写入首个所有者，不覆盖既有账号。"""

import argparse
import time
from getpass import getpass

from cryptography.fernet import Fernet
from pwdlib import PasswordHash

from . import jobs, service
from .config import Settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command", choices=["init", "token", "revoke", "worker", "scheduler", "key"]
    )
    cmd = parser.parse_args().command
    if cmd == "key":
        print(Fernet.generate_key().decode())
        return
    cfg = Settings()
    if cmd in ("worker", "scheduler"):
        while True:
            if cmd == "worker":
                if not jobs.run_one(cfg):
                    time.sleep(1)
            else:
                with cfg.db() as db:
                    jobs.schedule(db)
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
        elif cmd == "token":
            print(service.issue(db, "probe"))
        else:
            db.execute("DELETE FROM access_key")
            service.audit(db, "revoke_all")


if __name__ == "__main__":
    main()
