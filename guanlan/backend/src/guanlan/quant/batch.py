"""一次计算特征和标签，按交易日可见的分组独立前推拟合，聚合为一个可审核版本。"""

import hashlib
import time

import numpy as np
import pandas as pd

from ..backtesting.portfolio import number
from ..selection.store import Gap
from .evaluation import diagnose
from .evaluation_portfolio import evaluate_portfolio
from .learner import export_model, fit, predict
from .segments import splits
from .supplement import members
from .targets import BINARY, MULTI, RISK, options, outcomes
from .training import features, read_model
from .universe import dragon_mask, freeze_pool


def base_pool(db, inputs, pool):
    """数据集股票池确定截面处理和超额收益的基准，分组不改变基准。"""
    _, raw, eligible = inputs
    pool = freeze_pool(db, pool)
    out = eligible.copy()
    if pool.scope == "dragon":
        out &= dragon_mask(db, out, pool.dragon_days)
    if pool.scope == "concept":
        members(db, out, pool.subjects, True)
    if pool.scope == "industry":
        from .ranking import industries

        snapshots = industries(db, out.index)
        for d in out.index:
            out.loc[d] &= [
                snapshots[d].get(s[3:]) in pool.subjects for s in out.columns
            ]
    if pool.age:
        out &= raw["age"] >= pool.age
    if pool.indices:
        members(db, out, pool.indices)
    if pool.symbols:
        out.loc[:, ~out.columns.isin(pool.symbols)] = False
    return out


def partitions(db, base, batch):
    """返回组名和行列坐标，行业变更只从观测日生效。"""
    from .ranking import industries

    pool = base.copy()
    labels = None
    if batch.mode == "industry":
        snapshots = industries(db, pool.index)
        labels = pd.DataFrame(
            [[snapshots[d].get(s[3:]) for s in pool.columns] for d in pool.index],
            index=pool.index,
            columns=pool.columns,
        )
        pool &= labels.notna()
    if batch.mode == "stock":
        expected = (
            batch.pool.symbols
            if batch.pool.symbols
            else pool.columns[pool.any()].tolist()
        )
        for key in dict.fromkeys(expected):
            i = (
                np.flatnonzero(pool[key].to_numpy())
                if key in pool
                else np.array([], dtype=int)
            )
            yield (
                key,
                i,
                np.full_like(i, pool.columns.get_loc(key) if key in pool else 0),
            )
    else:
        i, j = np.nonzero(pool.to_numpy())
        if batch.mode == "industry":
            codes, keys = pd.factorize(labels.to_numpy()[i, j])
            order = np.argsort(codes, kind="stable")
            for key, idx in zip(
                keys, np.split(order, np.cumsum(np.bincount(codes))[:-1])
            ):
                yield str(key), i[idx], j[idx]
        else:
            yield "统一", i, j


def train_group(x, y, i, j, dates, spec):
    """标签只进入到期后的训练段。验证段不写入交易预测。"""
    stop = len(dates) - spec.horizon
    keep = (i < stop) & np.isfinite(x[i, j]).all(axis=1)
    if spec.segments:
        start, end = spec.segments.train[0], spec.segments.test[1]
        if start < dates[0] or end > dates[-1]:
            raise Gap("固定分段超出历史窗口")
        keep &= (i >= np.searchsorted(dates, start)) & (
            i + spec.horizon < np.searchsorted(dates, end, side="right")
        )
    i, j = i[keep], j[keep]
    usable = np.unique(i)
    if len(usable) < 60:
        raise Gap("有效日期不足 60 日")
    valid = np.isfinite(y[i, j])

    def build(mask):
        ids = mask & valid
        if ids.sum() < 20 or np.std(y[i[ids], j[ids]]) < 1e-10:
            raise Gap("训练样本不足或标签恒定")
        return fit(x[i[ids], j[ids]], y[i[ids], j[ids]], spec)

    pred = np.full(len(i), np.nan)
    starts = []
    reference = np.full(len(i), np.nan) if spec.target in RISK | {"peak"} else None
    # 三类概率只在组内计算损失，按已结算条数合并。补训可直接复用其他组统计。
    losses = []
    correct = []
    for name, train, test in splits(usable, dates, spec):
        model = build(np.isin(i, train))
        mask = np.isin(i, test)
        estimates, probs = predict(model, x[i[mask], j[mask]], spec.target)
        if not np.isfinite(estimates).all():
            raise Gap("分组预测存在非有限值")
        if name != "valid":
            starts.append(int(test[0]))
            pred[mask] = estimates
            if reference is not None:
                train_ids = np.isin(i, train) & valid
                reference[mask] = np.median(y[i[train_ids], j[train_ids]])
            if probs is not None:
                actual = y[i[mask & valid], j[mask & valid]].astype(int) + 1
                observed = probs[valid[mask]]
                losses.append(((observed - np.eye(3)[actual]) ** 2).sum(axis=1))
                correct.append(observed.argmax(axis=1) == actual)
    ids = valid & np.isfinite(pred)
    if ids.sum() < 5:
        raise Gap("样本外标签不足 5 条")
    actual = y[i[ids], j[ids]]
    estimate = pred[ids]
    threshold = 0.5 if spec.target in BINARY or spec.target == "percentile" else 0
    baseline = reference[ids] if reference is not None else threshold
    accuracy = number(((estimate > threshold) == (actual > threshold)).mean())
    if spec.target in RISK | {"peak"}:
        accuracy = None
    if correct:
        accuracy = number(np.concatenate(correct).mean())
    delta = estimate - actual
    metrics = {
        "starts": starts,
        "samples": int(valid.sum()),
        "tested": int(ids.sum()),
        "mae": number(np.abs(delta).mean()),
        "rmse": number(np.sqrt(np.mean(delta**2))),
        "accuracy": accuracy,
        **({"multi_brier": number(np.concatenate(losses).mean())} if losses else {}),
        "baseline": number(np.abs(actual - baseline).mean()),
    }
    payload, version, importance = export_model(build(valid), spec)
    return payload, version, importance, metrics, i, j, pred


def train(db, inputs, spec, request, progress):
    """逐组训练，只有完整批次的产物可进入版本库。重试时样本指纹须完全一致。"""
    start = time.monotonic()
    batch = spec.batch
    base = base_pool(db, inputs, batch.pool)
    raw, excess, labels = outcomes(db, inputs[0], base, spec)
    y = labels.to_numpy()
    x = features(inputs[0], spec.features, spec=spec, eligible=base, db=db)
    dates = base.index.to_numpy()
    fingerprint = hashlib.sha256(str((list(dates), list(base.columns))).encode())
    if options(spec):
        fingerprint.update(str(options(spec)).encode())
    for a in (x, y, base.to_numpy()):
        fingerprint.update(np.ascontiguousarray(a))
    groups = list(partitions(db, base, batch))
    if not groups:
        raise Gap("范围内没有证券，请检查自选股或行业成分历史")
    for key, i, j in groups:
        fingerprint.update(key.encode())
        fingerprint.update(i.tobytes())
        fingerprint.update(j.tobytes())
    signature = fingerprint.hexdigest()
    predictions = np.full(y.shape, np.nan)
    models = {}
    details = {}
    version = None
    if request.get("retry"):
        row = db.execute(
            "SELECT m.*,e.result FROM quant_model m JOIN quant_experiment e USING(id) WHERE id=%s",
            (request["retry"],),
        ).fetchone()
        if not row:
            # 失败批次无模型产物，仅重跑指定组，不能因缺少版本而扩大执行范围。
            old = db.execute(
                "SELECT result FROM quant_experiment WHERE id=%s", (request["retry"],)
            ).fetchone()["result"]
            if old["fingerprint"] != signature:
                raise Gap("样本已变化，请重新训练完整批次")
            details = {g["key"]: g for g in old["groups"]}
        if row:
            previous = read_model(row)
            if previous["fingerprint"] != signature:
                raise Gap("样本已变化，请重新训练完整批次")
            models = previous["groups"]
            version = previous["version"]
            details = {g["key"]: g for g in row["result"]["groups"]}
            for r in db.execute(
                "SELECT symbol,samples FROM quant_oos WHERE model_id=%s", (row["id"],)
            ):
                j = base.columns.get_loc(r["symbol"])
                for sample in r["samples"]:
                    predictions[sample[0], j] = sample[2]
    for n, (key, i, j) in enumerate(groups, 1):
        if n == 1 or n % 10 == 0 or n == len(groups):
            progress(n - 1, len(groups), key)
        if key in details and key not in request.get("groups", []):
            continue
        predictions[i, j] = np.nan
        models.pop(key, None)
        try:
            model, version, importance, metrics, a, b, scores = train_group(
                x, y, i, j, dates, spec
            )
            predictions[a, b] = scores
            models[key] = model
            details[key] = {
                "key": key,
                "state": "完成",
                **metrics,
                "importance": list(map(float, importance)),
            }
        except (Gap, ValueError, RuntimeError) as exc:
            if not batch.skip_short and isinstance(exc, Gap):
                raise
            details[key] = {
                "key": key,
                "state": "跳过" if isinstance(exc, Gap) else "失败",
                "reason": str(exc)[:180],
            }
    active = [r for r in details.values() if r["state"] == "完成"]
    scores = pd.DataFrame(predictions, index=base.index, columns=base.columns)
    rank = icir = report = None
    if active:
        ages = np.zeros(y.shape, dtype=np.int16)
        ages[np.isfinite(predictions)] = -1  # 补训旧版本无折起点，仍区分未覆盖样本。
        for key, i, j in groups:
            starts = np.asarray(details[key].get("starts", []), dtype=int)
            if starts.size:
                selected = np.isfinite(predictions[i, j])
                rows = i[selected]
                ages[rows, j[selected]] = (
                    rows - starts[np.searchsorted(starts, rows, side="right") - 1] + 1
                )
        report, daily = diagnose(
            scores,
            labels,
            raw,
            excess,
            ages,
            spec.horizon,
            spec.target in BINARY,
            kind=spec.target,
            top_k=spec.top_k,
        )
        rank, icir = report["rank_ic"], report["rank_icir"]
        report["portfolio"], report["identity"] = evaluate_portfolio(
            db, inputs, base, daily, ages, spec
        )

        del daily, ages

    def mean(field):
        return (
            number(
                np.average(
                    [r[field] for r in active], weights=[r["tested"] for r in active]
                )
            )
            if active and all(r.get(field) is not None for r in active)
            else None
        )

    if report:
        report.update(target=spec.target, **options(spec))
        if spec.target in MULTI:
            report["multi_brier"] = mean("multi_brier")
        if spec.target in RISK | {"peak"}:
            report["mae_skill"] = (
                number(1 - mean("mae") / mean("baseline")) if mean("baseline") else None
            )
    passed = bool(active) and (
        mean("mae") < mean("baseline")
        if batch.mode == "stock" or rank is None
        else rank > 0
    )
    history = {}
    for j, symbol in enumerate(base.columns):
        ids = np.flatnonzero(np.isfinite(predictions[:, j]))
        if len(ids):
            history[symbol] = [
                [int(i), str(dates[i]), float(predictions[i, j]), number(y[i, j]), []]
                for i in ids
            ]
    importance = (
        np.mean([g["importance"] for g in active], axis=0)
        if active
        else np.zeros(len(spec.features))
    )
    result = {
        "evaluation": report,
        "task": "market",
        "count": sum(g["samples"] for g in active),
        "days": len(dates),
        "passed": passed,
        "criterion": (
            "样本外 MAE 低于训练段中位数基线"
            if spec.target in RISK | {"peak"}
            else "样本外 MAE 低于零值或 0.5 基线"
        )
        if batch.mode == "stock" or rank is None
        else "样本外平均 Rank IC 为正",
        "target": spec.target,
        "features": spec.features,
        "folds": [],
        "groups": list(details.values()),
        "completed": len(active),
        "fingerprint": signature,
        "importance": dict(zip(spec.features, map(float, importance))),
        "rank_ic": rank,
        "icir": icir,
        "mae": mean("mae"),
        "accuracy": mean("accuracy"),
        "seconds": round(time.monotonic() - start, 2),
    }
    if not active:
        return result
    artifact = {
        "groups": models,
        "fingerprint": signature,
        "features": spec.features,
        "version": version,
        "contract": "signal-v1",
        "learning": spec.model_dump(mode="json"),
        "universe": {k: request["rules"][k] for k in ("amount", "include_bj")},
    }
    return result, artifact, history
