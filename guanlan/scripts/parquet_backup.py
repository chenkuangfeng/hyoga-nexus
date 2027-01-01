"""停写期间按 pg_dump 自带的清单复制文件，恢复前校验摘要，拒绝覆盖。"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def rows(dump: Path, name: str):
    """只解析 pg_restore 数据段中 COPY 的列名与行，路径字段另行限定字符集。"""
    data = subprocess.check_output(
        ["pg_restore", "--data-only", "--table", name, "--file=-", str(dump)]
    ).decode("utf-8")
    columns = None
    for line in data.split("\n"):
        if line.startswith("COPY "):
            columns = line.split("(", 1)[1].split(")", 1)[0].split(", ")
        elif line == r"\.":
            columns = None
        elif columns:
            values = line.split("\t")
            if len(values) != len(columns):
                raise ValueError("invalid warehouse manifest")
            yield {col: values[i] for i, col in enumerate(columns)}


def copy_files(action: str, dump: Path) -> None:
    """按仓库 ID 隔离文件，旧数据库备份没有仓库元数据时无需复制。"""
    stores = list(rows(dump, "parquet_store"))
    if not stores:
        return
    (store,) = stores
    key = store["id"]
    if not re.fullmatch("[a-f0-9]{32}", key):
        raise ValueError("invalid warehouse id")
    root = Path(os.environ.get("GUANLAN_WAREHOUSE_DIR", "data/warehouse")) / key
    sidecar = Path(str(dump) + ".parquet") / key
    source, target = (root, sidecar) if action == "backup" else (sidecar, root)
    target.mkdir(parents=True, exist_ok=False)
    try:
        copied = {}
        for row in rows(dump, "parquet_file"):
            table, file_id = row["dataset"], row["file_id"]
            if not re.fullmatch("[a-z0-9_]+", table) or not re.fullmatch(
                "[a-f0-9]{32}", file_id
            ):
                raise ValueError("invalid warehouse path")
            rel = Path(table) / (file_id + ".parquet")
            if rel in copied:
                if copied[rel] != row["checksum"]:
                    raise ValueError("parquet checksum mismatch")
                continue
            copied[rel] = row["checksum"]
            dest = target / rel
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(source / rel, dest)
            digest = hashlib.sha256()
            with dest.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != row["checksum"]:
                raise ValueError("parquet checksum mismatch")
    except Exception:
        shutil.rmtree(target)
        raise


if __name__ == "__main__":
    copy_files(sys.argv[1], Path(sys.argv[2]))
