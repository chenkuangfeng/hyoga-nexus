"""按日期读取公开席位观测。只下载固定仓库的名录，不向外部发送本地记录。"""

import csv
import io
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

REPO = "quantskills/skill-b7-lhb-monitor"
FOLDER = "开发产物/references/seat_data"
BUNDLED = date(2026, 6, 24)
PATTERN = re.compile(r"youzi-seat-label-collection-(\d{4}-\d{2}-\d{2})\.csv")


@dataclass(frozen=True)
class Match:
    """单个可核验的分类候选，来源评级不代表身份概率。"""

    kind: str
    name: str
    evidence: str
    confidence: int


@dataclass
class Directory:
    """保留同一全称的多个强候选，消歧失败时交给人工。"""

    day: date | None
    source: str
    matches: dict[str, list[Match]]


def key(name: str) -> str:
    """只统一全半角与空白，保留券商、城市、道路和分支机构后缀。"""
    return "".join(unicodedata.normalize("NFKC", name).split())


def parse_csv(raw: bytes, stamp: date, source: str) -> Directory:
    """仅接受现行、高置信、多次观测的记录。策略名称不能充当游资名。"""
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        if row["当前元数据有效"] != "是" or row["置信度"] != "A-高":
            continue
        tag = row["游资标签"].strip()
        name = key(row["营业部全称"])
        seen = date.fromisoformat(row["最近观测"])
        count = int(row["独立观测次数"])
        if not name or not tag or len(tag) > 55 or seen > stamp or count < 2:
            continue
        if row["标签类型"] in ("游资别名/路线席位", "地域游资集群"):
            kind = "游资"
        elif row["标签类型"] == "策略/量化集群" and tag.startswith("量化"):
            kind = "量化"
        else:
            continue
        evidence = (
            f"{REPO} · {stamp} · 营业部全称匹配 · A-高 · {count} 次观测 · 最近 {seen}"
        )
        groups[name].append(Match(kind, tag, evidence, 80))
    if not groups:
        raise ValueError("empty directory")
    return Directory(stamp, source, dict(groups))


def _download(client: httpx.Client, url: str) -> bytes:
    """限量读取固定地址，远端返回的下载地址和脚本均不使用。"""
    buf = bytearray()
    with client.stream("GET", url) as response:
        response.raise_for_status()
        for part in response.iter_bytes(65536):
            buf.extend(part)
            if len(buf) > 2_000_000:
                raise ValueError("directory too large")
    return bytes(buf)


def load_directory(day: date) -> Directory:
    """选不晚于截至日的最新名录。失败时使用有日期的本地副本，不回填未来信息。"""
    import json

    if day < BUNDLED:
        return Directory(None, "截至日无可用名录", {})
    try:
        with httpx.Client(timeout=4, follow_redirects=False) as client:
            index = json.loads(
                _download(
                    client, f"https://api.github.com/repos/{REPO}/contents/{FOLDER}"
                )
            )
            versions = []
            for entry in index:
                if match := PATTERN.fullmatch(entry["name"]):
                    stamp = date.fromisoformat(match[1])
                    if BUNDLED <= stamp <= day:
                        versions.append((stamp, entry["name"]))
            stamp, filename = max(versions)
            raw = _download(
                client,
                f"https://raw.githubusercontent.com/{REPO}/main/{FOLDER}/{filename}",
            )
            return parse_csv(raw, stamp, "在线名录")
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        csv.Error,
    ):
        path = (
            Path(__file__).with_name("seat_data")
            / f"youzi-seat-label-collection-{BUNDLED}.csv"
        )
        return parse_csv(path.read_bytes(), BUNDLED, "联网失败，使用内置名录")


def classify(name: str, directory: Directory) -> tuple[Match | None, bool]:
    """明确披露优先。陆股通是通道，外资只接受明确的境外投资者标识。"""
    full = key(name)
    if full in ("沪股通专用", "深股通专用", "沪股通", "深股通", "陆股通专用"):
        kind, label = "陆股通", full
    elif full in (
        "境外机构",
        "外资专用",
        "境外机构专用",
        "合格境外机构投资者",
    ) or re.fullmatch(r"R?QFII(?:专用)?", full, re.IGNORECASE):
        kind, label = "外资", full
    elif full.endswith(("自营专用", "自营席位", "证券自营")):
        kind, label = "券商自营", "自营席位"
    elif full in ("基金专用", "保险机构专用", "社保基金专用", "机构投资者专用"):
        kind, label = "机构", full
    else:
        matches = directory.matches.get(full, [])
        if len({(m.kind, m.name) for m in matches}) > 1:
            return None, True
        return (matches[0] if matches else None), False
    return Match(kind, label, f"龙虎榜披露名称 · {name}"[:300], 100), False
