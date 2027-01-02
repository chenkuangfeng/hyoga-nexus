"""冻结模型实际使用的数值输入。分块压缩，回放只加载固定数值类型。"""

import hashlib
import zlib
from datetime import date
from pathlib import Path

import numpy as np

from ..selection.store import Gap
from .configuration import Learning


class Frozen(dict):
    """只将索引写入 JSON，二进制块随模型在同一事务落库。"""


def code_version():
    """计算量化实现的内容版本，部署镜像无需包含 Git 仓库。"""
    h = hashlib.sha256()
    root = Path(__file__).parent.parent
    files = [
        *root.joinpath("quant").glob("*.py"),
        root / "market/inputs.py",
        root / "backtesting/data.py",
        root / "backtesting/estimators.py",
    ]
    for path in sorted(files):
        h.update(path.relative_to(root).as_posix().encode())
        h.update(path.read_bytes())
    return h.hexdigest()


def freeze(
    artifact, result, x, y, pool, predictions, groups=(), usable=None, good=None
):
    """按训练顺序保存坐标、分组、标签及预测，缺失保持 NaN。"""
    frozen = Frozen(artifact)
    frozen.blocks = []
    arrays = {}

    def save(name, values):
        a = np.ascontiguousarray(values)
        if a.dtype.kind not in "ifb":
            raise Gap("不支持的训练输入类型")
        view = memoryview(a).cast("B") if a.size else b""
        start = len(frozen.blocks)
        for pos in range(0, len(view), 4194304):
            frozen.blocks.append(zlib.compress(view[pos : pos + 4194304], 1))
        arrays[name] = {
            "shape": list(a.shape),
            "dtype": a.dtype.str,
            "start": start,
            "end": len(frozen.blocks),
            "sha256": hashlib.sha256(view).hexdigest(),
        }

    save("x", x)
    save("y", y)
    save("pool", pool.to_numpy(dtype=bool))
    save("oos", predictions)
    if usable is not None:
        save("usable", usable)
        save("good", good)
    for key, i, j in groups:
        if key in artifact["groups"]:
            save("group:" + key, np.stack((i, j)))
    frozen["manifest"] = {
        "code": code_version(),
        "features": list(artifact["features"]),
        "dates": list(map(str, pool.index)),
        "symbols": list(pool.columns),
        "arrays": arrays,
        "blocks": len(frozen.blocks),
        "seed": None if artifact["learning"]["algorithm"] == "Ridge" else 42,
        "format": 1,
    }
    result["snapshot"] = {
        "code": frozen["manifest"]["code"],
        "shape": list(x.shape),
        "bytes": sum(map(len, frozen.blocks)),
        "sha256": arrays["x"]["sha256"],
    }
    return frozen


def replay(db, row):
    """独立复算各折预测，检查全部样本位置与误差，不读取最新行情或修改模型。"""
    from .batch import train_group
    from .learner import fit, score
    from .segments import splits
    from .training import read_model

    artifact = read_model(row)
    m = artifact.get("manifest")
    if not m or m["code"] != code_version():
        raise Gap("缺少快照或量化代码版本不一致")
    for _ in verified_history(db, row):
        pass
    blocks = [
        r["payload"]
        for r in db.execute(
            "SELECT payload FROM quant_input_block WHERE model_id=%s ORDER BY ordinal",
            (row["id"],),
        )
    ]
    if len(blocks) != m["blocks"]:
        raise Gap("训练快照分块缺失")

    def load(name):
        info = m["arrays"][name]
        try:
            data = b"".join(
                zlib.decompress(v) for v in blocks[info["start"] : info["end"]]
            )
        except zlib.error as exc:
            raise Gap("训练快照损坏") from exc
        if hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise Gap("训练快照摘要不符")
        return np.frombuffer(data, dtype=info["dtype"]).reshape(info["shape"])

    x, y, pool, expected = map(load, ("x", "y", "pool", "oos"))
    dates = [date.fromisoformat(d) for d in m["dates"]]
    spec = Learning(**artifact["learning"])
    actual = np.full(y.shape, np.nan)
    if "groups" in artifact:
        for key in artifact["groups"]:
            i, j = load("group:" + key)
            a, b, pred = train_group(x, y, i, j, np.array(dates), spec)[-3:]
            actual[a, b] = pred
    else:
        good = load("good")
        available = pool & np.isfinite(x).all(axis=2)
        for _, train, test in splits(load("usable"), dates, spec):
            i, j = np.nonzero(good[train])
            model = fit(x[train[i], j], y[train[i], j], spec)
            i, j = np.nonzero(available[test])
            actual[test[i], j] = score(model, x[test[i], j], spec.target)
    if not np.allclose(actual, expected, rtol=1e-6, atol=1e-8, equal_nan=True):
        raise Gap("样本外预测回放不一致")
    return {
        "verified": True,
        "predictions": int(np.isfinite(actual).sum()),
        "code": m["code"],
    }


def prediction_digest(samples):
    """用日期、样本索引和分数校验发布的样本外序列，忽略数据库数字格式差异。"""
    h = hashlib.sha256()
    for index, day, value, *_ in samples:
        if value is not None:
            h.update(f"{index}|{day}|{float(value) or 0.0!r}\n".encode())
    return h.hexdigest()


def verified_history(db, row):
    """验证模型清单及整套预测，防止部分股票缺失后排名静默变化。"""
    from .training import read_model

    artifact = read_model(row)
    expected = artifact.get("manifest", {}).get("history")
    if expected is None:
        raise Gap("缺少样本外清单")
    seen = set()
    for rec in db.execute(
        "SELECT symbol,samples FROM quant_oos WHERE model_id=%s", (row["id"],)
    ):
        symbol = rec["symbol"]
        if expected.get(symbol) != prediction_digest(rec["samples"]):
            raise Gap(f"{symbol} 样本外预测与训练清单不一致")
        seen.add(symbol)
        yield rec
    if seen != expected.keys():
        raise Gap("样本外预测不完整")
