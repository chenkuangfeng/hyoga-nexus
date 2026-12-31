"""自定义列随实验冻结公式，目录仅负责保存可复用名称和说明。"""

import ast
import math
import re
from functools import lru_cache

from pydantic import BaseModel, Field, model_validator

FIELDS = {"open", "high", "low", "close", "volume", "vwap"}
ROLLING = {"ts_mean", "ts_std", "ts_delay", "ts_delta", "ts_max", "ts_min", "ts_sum"}


@lru_cache(maxsize=512)
def expression(key: str) -> ast.expr:
    """只接受有限长度的日线算术和向后窗口，拒绝任意 Python 调用及纯标量输出。"""
    if len(key) > 80 or not re.fullmatch(r"X\.[A-Za-z][A-Za-z0-9_]{0,15}=.+", key):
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
            if n.func.id == "abs" and len(n.args) == 1 and check(n.args[0]):
                return True
            if n.func.id in ROLLING and len(n.args) == 2 and check(n.args[0]):
                w = n.args[1]
                if (
                    isinstance(w, ast.Constant)
                    and type(w.value) == int
                    and 1 <= w.value <= 60
                ):
                    return True
        raise ValueError("仅允许日线字段、四则运算、abs 和 1～60 日历史窗口")

    if not check(node):
        raise ValueError("公式必须引用行情字段")
    return node


class Custom(BaseModel, extra="forbid"):
    """名称与公式一起注册，已保存的版本不可覆盖。"""

    code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
    formula: str = Field(max_length=77)
    description: str = Field(min_length=1, max_length=96, pattern=r"\S")

    @property
    def key(self):
        return f"X.{self.code}={self.formula.strip()}"

    @model_validator(mode="after")
    def validate_formula(self):
        expression(self.key)
        return self


def register(api, authenticated):
    """校验和预览使用可复现的合成行情，明确保存后加入目录。"""
    import numpy as np
    import pandas as pd
    from fastapi import HTTPException
    from psycopg import Connection
    from psycopg.types.json import Jsonb

    from ..service import audit
    from .factors import compute

    @api.post("/features")
    def create(body: Custom, save: bool = False, db: Connection = authenticated):
        x = pd.DataFrame(np.arange(1, 1501, dtype=float))
        data = {k: x + i for i, k in enumerate(sorted(FIELDS))}
        values = compute(body.key, data).iloc[-3:, 0]
        if save:
            db.execute("SELECT pg_advisory_xact_lock(7349182)")
            if db.execute(
                "SELECT 1 FROM quant_recipe WHERE kind='自定义特征' AND name=%s",
                (body.code,),
            ).fetchone():
                raise HTTPException(409, "invalid_input")
            audit(db, "quant.feature")
            db.execute(
                "INSERT INTO quant_recipe(name,kind,body) VALUES(%s,'自定义特征',%s)",
                (body.code, Jsonb(body.model_dump())),
            )
        return {
            "key": body.key,
            "sample": [None if pd.isna(v) else float(v) for v in values],
        }


def catalog(db):
    """每次读取独立目录，避免跨数据库污染内置缓存。"""
    return {
        x.key: {"group": "自定义", "formula": x.formula, "description": x.description}
        for r in db.execute(
            "SELECT body FROM quant_recipe WHERE kind='自定义特征' ORDER BY id"
        )
        for x in [Custom(**r["body"])]
    }
