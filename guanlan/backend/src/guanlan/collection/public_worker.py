"""隔离第三方 SDK。每次请求先通过管道向持有任务租约的父进程申请时隙。"""

import json
import sys
from contextlib import redirect_stdout
from functools import wraps

from .public_catalog import DATASETS


def main() -> None:
    """仅接受目录内的数据集和参数，标准输出专用于协议，异常交由父进程脱敏。"""
    wire = sys.stdout

    def send(message):
        print(json.dumps(message, ensure_ascii=False), file=wire, flush=True)

    def gated(fn):
        @wraps(fn)
        def request(*args, **kwargs):
            send("gate")
            if sys.stdin.readline() != "ok\n":
                raise RuntimeError("cancelled")
            kwargs["timeout"] = 15
            try:
                response = fn(*args, **kwargs)
            except (OSError, curl.exceptions.RequestException):
                send("network_error")
                raise
            if getattr(response, "status_code", None) == 429:
                send("rate_limited")
                raise ValueError("rate_limited")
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

        name, params = json.loads(sys.stdin.readline())
        spec = DATASETS[name]
        fn = getattr(akshare, spec.function)
        for i, kw in enumerate(params):
            frame = fn(**kw)
            if len(frame) > 100000:
                raise ValueError("invalid_batch")
            for row in json.loads(
                frame.to_json(orient="records", date_format="iso", double_precision=15)
            ):
                send([i, row])
        send("done")


if __name__ == "__main__":
    main()
