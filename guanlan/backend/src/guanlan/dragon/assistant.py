"""仅用于龙虎榜本机解读。"""

import httpx
from fastapi import HTTPException


def local(model, prompt):
    """仅使用回环地址，禁用代理及跳转，模型不能指定网络目标。"""
    if not model:
        raise HTTPException(409, "quant_no_ai")
    body = {"model": model, "stream": False, "prompt": prompt}
    try:
        with httpx.Client(trust_env=False, timeout=60) as client:
            data = (
                client.post("http://127.0.0.1:11434/api/generate", json=body)
                .raise_for_status()
                .json()
            )
            if not isinstance(data["response"], str):
                raise TypeError
            return data["response"][:12000]
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(502, "quant_ai_invalid") from exc
