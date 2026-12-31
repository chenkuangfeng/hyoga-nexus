"""隔离第三方 SDK。每次请求先通过管道向持有任务租约的父进程申请时隙。"""

import json
import sys
from contextlib import redirect_stdout
from functools import wraps
from io import BytesIO

from .public_catalog import DATASETS


class EmptyReport(Exception):
    """东财明确声明报告无记录，仅结束当前查询。"""


def main() -> None:
    """仅接受目录内的数据集和参数，标准输出专用于协议，异常交由父进程脱敏。"""
    wire = sys.stdout
    name = ""
    report_seen = False

    def send(message):
        print(json.dumps(message, ensure_ascii=False), file=wire, flush=True)

    def gated(fn):
        @wraps(fn)
        def request(*args, **kwargs):
            nonlocal report_seen
            send("gate")
            if sys.stdin.readline() != "ok\n":
                raise RuntimeError("cancelled")
            kwargs["timeout"] = 15
            try:
                response = fn(*args, **kwargs)
            except (OSError, curl.exceptions.RequestException):
                send("network_error")
                raise
            if getattr(response, "status_code", None) in (401, 403):
                send("source_rejected")
                raise ValueError("source_rejected")
            if getattr(response, "status_code", None) == 429:
                send("rate_limited")
                raise ValueError("rate_limited")
            # SDK 会直接索引 result.pages。只有首次报告响应明确为空才可跳过，
            # 分页中断必须继续按异常处理，不能将残缺报表发布为成功。
            if (
                name in {"商誉减值专题", "商誉减值预期专题", "北向板块排行"}
                and not report_seen
                and response.url.startswith("https://datacenter-web.eastmoney.com/api/data/v1/get?")
                and response.status_code == 200
            ):
                report_seen = True
                payload = response.json()
                if str(payload.get("code")) == "9201" and payload.get("result") is None:
                    raise EmptyReport
            return response

        return request

    with redirect_stdout(sys.stderr):
        import urllib.request

        import requests
        from curl_cffi import requests as curl

        requests.Session.send = gated(requests.Session.send)
        curl.Session.request = gated(curl.Session.request)
        urllib.request.urlopen = gated(urllib.request.urlopen)
        import akshare

        name, params, *extra = json.loads(sys.stdin.readline())
        if name == "沪市互动问答" and extra:
            from importlib import import_module

            module = import_module("akshare.stock_feature.stock_sns_sseinfo")
            directory = extra[0]
            if not directory:
                directory = module._fetch_stock_uid()
                send({"sse_directory": directory})
            # 此进程只服务当前 SDK 调用，不改写安装目录和其他任务。
            module._fetch_stock_uid = lambda: directory
        alternate = {
            "ths:行业日线": "stock_board_industry_index_ths",
            "ths:概念日线": "stock_board_concept_index_ths",
        }
        function = alternate[name] if name in alternate else DATASETS[name].function
        if name == "深市ETF份额":
            # 锁定版 SDK 传递原始 xlsx 字节，pandas 3 要求文件对象。仅适配本次子进程。
            import pandas as pd

            read_excel = pd.read_excel

            def read_workbook(source, *args, **kwargs):
                return read_excel(BytesIO(source) if isinstance(source, bytes) else source, *args, **kwargs)

            pd.read_excel = read_workbook
        if name in ("行业资金历史", "概念资金历史"):
            # 锁定版资金接口只接受名称，在隔离进程内为已核实的代码省去目录请求。
            from akshare.stock import stock_fund_em

            lookup = ("_get_stock_sector_fund_flow_summary_code" if name == "行业资金历史"
                      else "_get_stock_concept_fund_flow_summary_code")
            original = getattr(stock_fund_em, lookup)
            known = {kw["symbol"]: kw["symbol"] for kw in params if kw["symbol"].startswith("BK")}
            if known:
                mapping = known if len(known) == len({kw["symbol"] for kw in params}) else {**original(), **known}
                setattr(stock_fund_em, lookup, lambda: mapping)
        fn = getattr(akshare, function)
        for i, kw in enumerate(params):
            report_seen = False
            try:
                frame = fn(**kw)
            except EmptyReport:
                continue
            if len(frame) > 100000:
                raise ValueError("invalid_batch")
            for row in json.loads(
                frame.to_json(orient="records", date_format="iso", double_precision=15)
            ):
                send([i, row])
        send("done")


if __name__ == "__main__":
    main()
