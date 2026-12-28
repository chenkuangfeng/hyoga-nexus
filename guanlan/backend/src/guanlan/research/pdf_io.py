"""仅允许已登记的官方 PDF 路径。校验全部解析地址，连接固定 IP，TLS 仍校验原主机。"""

import http.client
import ipaddress
import json
import re
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

LIMIT = 30 * 1024 * 1024
PATHS = {
    "static.cninfo.com.cn": r"/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.pdf",
    "pdf.dfcfw.com": r"/pdf/H3_[A-Za-z0-9]+_1\.pdf",
    "www1.hkexnews.hk": r"/listedco/listconews/(?:sehk|gem)/\d{4}/\d{4}/[a-z0-9]+\.pdf",
}


def target(url: str) -> tuple[str, str]:
    """拒绝自定义端口、身份、参数、路径转义与非 HTTPS。"""
    if (
        not isinstance(url, str)
        or len(url) > 1024
        or not url.isascii()
        or any(ord(c) <= 32 for c in url)
    ):
        raise ValueError("pdf_url")
    parsed = urlsplit(url)
    host = parsed.netloc
    if (
        host not in PATHS
        or url != f"https://{host}{parsed.path}"
        or not re.fullmatch(PATHS[host], parsed.path, re.IGNORECASE)
    ):
        raise ValueError("pdf_url")
    return host, parsed.path


def _read(response, deadline: float) -> bytes:
    """禁止所有跳转和压缩传输，按实收大小二次限流。"""
    if (
        response.status != 200
        or response.headers.get_content_type() != "application/pdf"
        or response.getheader("Content-Encoding", "identity") != "identity"
    ):
        raise ValueError("pdf_type")
    size = response.getheader("Content-Length")
    if size is not None and (not size.isdecimal() or not 0 < int(size) <= LIMIT):
        raise ValueError("pdf_size")
    data = bytearray()
    while chunk := response.read1(65536):
        if time.monotonic() > deadline or len(data) + len(chunk) > LIMIT:
            raise ValueError("pdf_size")
        data.extend(chunk)
    if (
        (size and int(size) != len(data))
        or not data.startswith(b"%PDF-")
        or b"%%EOF" not in data[-4096:]
    ):
        raise ValueError("pdf_format")
    return bytes(data)


def download(url: str) -> bytes:
    """直接连接已核验的公网 IP，禁用代理、二次域名解析和自动跳转。"""
    host, path = target(url)
    addresses = [
        ipaddress.ip_address(r[4][0])
        for r in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses
    ):
        raise ValueError("pdf_address")
    address = min(addresses, key=lambda ip: ip.version)
    deadline = time.monotonic() + 30
    context = ssl.create_default_context()
    with (
        socket.create_connection((str(address), 443), timeout=8) as sock,
        context.wrap_socket(sock, server_hostname=host) as tls,
    ):
        tls.sendall(
            f"GET {path} HTTP/1.1\r\nHost: {host}\r\nAccept: application/pdf\r\nConnection: close\r\n\r\n".encode(
                "ascii"
            )
        )
        with http.client.HTTPResponse(tls) as response:
            response.begin()
            return _read(response, deadline)


def parse(data: bytes) -> list[str]:
    """解析失败保留待处理原件，子进程不继承数据库配置或应用密钥。"""
    try:
        process = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("pdf_worker.py"))],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
            timeout=18,
            check=True,
        )
        return json.loads(process.stdout)["pages"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        return []
