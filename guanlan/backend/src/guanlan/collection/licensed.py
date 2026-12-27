"""授权源沪深不复权日线。仅固定 HTTPS 地址接收凭据，任务结束即释放令牌。"""

from datetime import timedelta
from decimal import Decimal

from cryptography.fernet import Fernet, InvalidToken

NAMES = {"ifind": "同花顺 iFinD", "tushare_pro": "Tushare Pro"}
IFIND = "https://quantapi.51ifind.com/api/v1/"
PRICES = ("open", "high", "low", "close")


def credential(db, cfg, provider):
    """只在实际取数时解密，缺失或部署密钥不匹配时禁止外发。"""
    row = db.execute(
        "SELECT encrypted FROM provider_secret WHERE name=%s", (provider,)
    ).fetchone()
    if not row or not cfg.master_key:
        raise ValueError("credential_missing")
    try:
        return (
            Fernet(cfg.master_key.get_secret_value())
            .decrypt(bytes(row["encrypted"]))
            .decode()
        )
    except InvalidToken:
        raise ValueError("credential_invalid") from None


def _ifind(call, cache, code, start, end):
    """每个任务首次取数前兑换短期令牌，禁止使用会使其他客户端令牌失效的刷新接口。"""
    if "access" not in cache:
        result = call(
            IFIND + "get_access_token",
            headers={"refresh_token": cache["token"]},
            json={},
        ).json()
        access = (result.get("data") or {}).get("access_token")
        if not access:
            raise ValueError("credential_invalid")
        cache["access"] = access
    result = call(
        IFIND + "cmd_history_quotation",
        headers={"access_token": cache["access"], "ifindlang": "cn"},
        json={
            "codes": code,
            "indicators": "open,high,low,close,volume,amount",
            "startdate": str(start),
            "enddate": str(end),
            "functionpara": {"CPS": "1", "Fill": "Omit", "Currency": "MHB"},
        },
    ).json()
    if result["errorcode"] != 0:
        raise ValueError("source_rejected")
    for block in result["tables"]:
        if block["thscode"] != code:
            raise ValueError("identity")
        columns = block["table"]
        fields = (*PRICES, "volume", "amount")
        for day, *values in zip(
            block["time"], *(columns[k] for k in fields), strict=True
        ):
            yield dict(
                zip(fields, values, strict=True), trade_date=day, volume_unit="share"
            )


def _tushare(call, cache, code, start, end):
    """daily 成交量由手换算成股，成交额由千元换算成元。"""
    result = call(
        "https://api.tushare.pro",
        json={
            "api_name": "daily",
            "token": cache["token"],
            "params": {
                "ts_code": code,
                "start_date": start.strftime("%Y%m%d"),
                "end_date": end.strftime("%Y%m%d"),
            },
            "fields": "ts_code,trade_date,open,high,low,close,vol,amount",
        },
    ).json()
    if result["code"] != 0:
        raise ValueError("source_rejected")
    data = result["data"]
    for values in data["items"]:
        row = dict(zip(data["fields"], values, strict=True))
        if row["ts_code"] != code:
            raise ValueError("identity")
        yield {
            **{k: row[k] for k in PRICES},
            "trade_date": row["trade_date"],
            "raw_volume": row["vol"],
            "volume_unit": "lot_100",
            "volume": str(Decimal(str(row["vol"])) * 100),
            "amount": str(Decimal(str(row["amount"])) * 1000),
        }


def daily(call, ds, market, symbols, start, end, cache):
    """按证券分窗取数，限定单次跨度，逐行交由公共校验和存储流程处理。"""
    if ds != "日线" or market not in ("SH", "SZ"):
        raise ValueError("unsupported_source")
    fetch = {"ifind": _ifind, "tushare_pro": _tushare}[cache["provider"]]
    for symbol in symbols:
        exchange, code = symbol.split(".")
        if exchange != market:
            raise ValueError("identity")
        first = start
        while first <= end:
            last = min(first + timedelta(days=3650), end)
            for row in fetch(call, cache, f"{code}.{market}", first, last):
                yield {**row, "security_id": symbol, "adjust": "none"}
            first = last + timedelta(days=1)
