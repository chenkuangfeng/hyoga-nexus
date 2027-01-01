"""自定义列随实验冻结公式，目录仅负责保存可复用名称和说明。"""

import ast
import math
import re
from functools import lru_cache

from pydantic import BaseModel, Field, model_validator

from .supplement import EXTRA

EXTERNAL = {
    "main_net_inflow": "FLOW.net",
    "main_net_ratio": "FLOW.net_ratio",
    **{k.split(".")[1]: k for k in EXTRA if k.startswith(("VAL.", "FIN."))},
}
FIELDS = set(EXTERNAL) | {"open", "high", "low", "close", "volume", "vwap"}
ROLLING = {"ts_mean", "ts_std", "ts_delay", "ts_delta", "ts_max", "ts_min", "ts_sum"}


@lru_cache(maxsize=512)
def expression(key: str) -> ast.expr:
    """只接受有限长度的日线算术和向后窗口，拒绝任意 Python 调用及纯标量输出。"""
    if len(key) > 196 or not re.fullmatch(r"X\.[A-Za-z][A-Za-z0-9_]{0,15}=.+", key):
        raise ValueError("编号或公式长度无效")
    try:
        node = ast.parse(key.split("=", 1)[1], mode="eval").body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("公式语法错误") from exc

    def check(n):
        if isinstance(n, ast.Name) and n.id in FIELDS:
            return True
        if (
            isinstance(n, ast.Constant)
            and type(n.value) in (int, float)
            and math.isfinite(n.value)
            and abs(n.value) <= 1e12
        ):
            return False
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return check(n.operand)
        if isinstance(n, ast.BinOp) and isinstance(
            n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            a, b = check(n.left), check(n.right)
            if (a or b) and (
                not isinstance(n.op, ast.Div)
                or b
                or isinstance(n.right, ast.Constant)
                and n.right.value
            ):
                return True
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            if (
                n.func.id in ("abs", "cs_rank", "log")
                and len(n.args) == 1
                and check(n.args[0])
            ):
                return True
            if n.func.id in ROLLING and len(n.args) == 2 and check(n.args[0]):
                w = n.args[1]
                if (
                    isinstance(w, ast.Constant)
                    and type(w.value) == int
                    and 1 <= w.value <= 60
                ):
                    return True
        raise ValueError(
            "仅允许日线字段、四则运算、abs、log、cs_rank 和 1～60 日历史窗口"
        )

    if not check(node):
        raise ValueError("公式必须引用行情字段")
    return node


class Custom(BaseModel, extra="forbid"):
    """名称与公式一起注册，已保存的版本不可覆盖。"""

    code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
    formula: str = Field(max_length=176)
    description: str = Field(min_length=1, max_length=96, pattern=r"\S")

    @property
    def key(self):
        return f"X.{self.code}={self.formula.strip()}"

    @model_validator(mode="after")
    def validate_formula(self):
        expression(self.key)
        return self


def dependencies(key):
    """提取公式实际使用的外部字段，按需读取时点数据。"""
    return {
        EXTERNAL[n.id]
        for n in ast.walk(expression(key))
        if isinstance(n, ast.Name) and n.id in EXTERNAL
    }


def preview(body: Custom):
    """合成日线只校验数值与形状，不能作为预测证据。"""
    import numpy as np
    import pandas as pd

    from .factors import compute

    rng = np.random.default_rng(541)
    x = pd.DataFrame(rng.lognormal(3, 0.08, (512, 32)))
    data = {EXTERNAL.get(k, k): x + i for i, k in enumerate(sorted(FIELDS))}
    values = compute(body.key, data).iloc[-3:, 0]
    return {
        "key": body.key,
        "sample": [None if pd.isna(v) else float(v) for v in values],
        "synthetic": True,
    }


def save_definition(db, body: Custom, retry=False):
    """同编号不可覆盖，智能体重试相同内容返回原记录。"""
    from psycopg.types.json import Jsonb

    from ..service import audit

    db.execute("SELECT pg_advisory_xact_lock(7349182)")
    row = db.execute(
        "SELECT id,body FROM quant_recipe WHERE kind='自定义特征' AND name=%s",
        (body.code,),
    ).fetchone()
    if row:
        if retry and row["body"] == body.model_dump():
            return row["id"]
        raise ValueError("编号已存在，请更换编号")
    audit(db, "quant.feature")
    return db.execute(
        "INSERT INTO quant_recipe(name,kind,body) VALUES(%s,'自定义特征',%s) RETURNING id",
        (body.code, Jsonb(body.model_dump())),
    ).fetchone()["id"]


def register(api, authenticated):
    """校验与保存共用受限解释器。"""
    from fastapi import HTTPException
    from psycopg import Connection

    @api.get("/feature-fields")
    def fields(db: Connection = authenticated):
        """返回公式白名单及实际对应的面板输入。"""
        from .coverage import describe

        return [dict(token=k, **describe(EXTERNAL.get(k, k))) for k in sorted(FIELDS)]

    @api.post("/features")
    def create(body: Custom, save: bool = False, db: Connection = authenticated):
        result = preview(body)
        if save:
            try:
                save_definition(db, body)
            except ValueError as exc:
                raise HTTPException(409, "invalid_input") from exc
        return result


def catalog(db):
    """每次读取独立目录，避免跨数据库污染内置缓存。"""
    return {
        x.key: {"group": "自定义", "formula": x.formula, "description": x.description}
        for r in db.execute(
            "SELECT body FROM quant_recipe WHERE kind='自定义特征' ORDER BY id"
        )
        for x in [Custom(**r["body"])]
    }
