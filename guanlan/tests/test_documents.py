"""隔离库和合成 PDF，不请求真实文档源。"""

import io
import socket
from email.message import Message

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from guanlan.api import create_app
from guanlan.research import pdf_io
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def test_real_parser():
    writer = PdfWriter()
    page = writer.add_blank_page(300, 300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page["/Resources"][NameObject("/Font")] = DictionaryObject(
        {NameObject("/F1"): font}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 20 Td (Annual report) Tj ET")
    page[NameObject("/Contents")] = stream
    writer.add_blank_page(300, 300)
    out = io.BytesIO()
    writer.write(out)
    assert pdf_io.parse(out.getvalue()) == ["Annual report", ""]
    assert pdf_io.parse(b"not a PDF") == []


def test_download_boundary(monkeypatch):
    url = "https://static.cninfo.com.cn/finalpage/2025-01-01/123.PDF"
    for bad in (
        url + "?x",
        url.replace("https", "http"),
        url.replace("finalpage", ".."),
        url.replace("cninfo.com.cn", "cninfo.com.cn.example"),
        url.replace("finalpage", "%2e%2e"),
    ):
        with pytest.raises(ValueError):
            pdf_io.target(bad)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, 0, ("127.0.0.1", 443))]
    )
    with pytest.raises(ValueError, match="pdf_address"):
        pdf_io.download(url)

    class Response(io.BytesIO):
        status = 200
        headers = Message()

        def getheader(self, name, default=None):
            return self.headers.get(name, default)

    data = b"%PDF-1.7\n%%EOF"
    r = Response(data)
    with pytest.raises(ValueError, match="pdf_type"):
        pdf_io._read(r, float("inf"))
    r.headers["Content-Type"] = "application/pdf"
    r.status = 302
    with pytest.raises(ValueError, match="pdf_type"):
        pdf_io._read(r, float("inf"))
    r.status = 200
    assert pdf_io._read(r, float("inf")) == data
    monkeypatch.setattr(pdf_io, "LIMIT", 5)
    with pytest.raises(ValueError, match="pdf_size"):
        pdf_io._read(Response(data), float("inf"))


def test_document_lifecycle(cfg, monkeypatch):
    command.downgrade(Config("alembic.ini"), "029")
    with cfg.db() as db:
        db.execute("""INSERT INTO job(request_key,payload,kind) VALUES ('index','{}','collection');
        INSERT INTO document_index(market,symbol,business_date,provider,identity_key,job_id,document_id,title,url)
        VALUES ('SH','SH.600000','2025-01-01','cninfo','a',1,'123','公告','https://static.cninfo.com.cn/finalpage/123.PDF'),
        ('HK','HK.00700','2024-12-01','csv','hkex',1,'ex123','披露易公告','https://www1.hkexnews.hk/listedco/listconews/sehk/2024/1201/123.pdf'),
        ('HK','HK.00700','2025-01-01','cninfo','b',1,'456','年报','https://static.cninfo.com.cn/finalpage/456.PDF');
        INSERT INTO research_report(market,symbol,business_date,provider,identity_key,job_id,report_id,institution,extra)
        VALUES ('SH','SH.600000','2025-01-02','eastmoney','c',1,'AP123','机构','{"published_at":"2025-01-02","title":"研报"}')""")
    command.upgrade(Config("alembic.ini"), "head")
    monkeypatch.setattr(pdf_io, "download", lambda url: b"first")
    monkeypatch.setattr(
        pdf_io,
        "parse",
        lambda data: ["营收增长", "营收下降风险"] if data == b"first" else ["更正数据"],
    )
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        path = "research/documents/SH.600000"
        hk = "research/documents/HK.00700"
        assert c.get(path).status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        items = c.get(path).json()["candidates"]
        assert items[0]["metadata"]["url"] == "https://pdf.dfcfw.com/pdf/H3_AP123_1.pdf"
        token = {"token": items[1]["token"]}
        assert c.post(hk, json=token).status_code == 409
        assert (
            c.post(path, json={**token, "url": "https://example.org"}).status_code
            == 422
        )
        first = c.post(path, json=token).json()["id"]
        assert c.post(path, json=token).json() == {"id": first, "reused": True}
        other = c.post(
            hk, json={"token": c.get(hk).json()["candidates"][0]["token"]}
        ).json()["id"]
        assert c.get(f"{hk}/{first}").status_code == 404
        assert c.get(f"{path}/{first}").content == b"first"
        with cfg.db() as db:
            assert db.execute("SELECT count(*) n FROM pdf_object").fetchone()["n"] == 1
        search = path + "/search?q=营收&as_of=2025-01-01"
        assert not c.get(search.replace("2025-01-01", "2024-12-31")).json()["match"]
        results = c.get(search).json()
        assert results["positive"][0]["citation"] == f"[ID:{first}.1.1]"
        assert results["risk"][0]["page_no"] == 2
        assert results["risk"][0]["location"] == {"line": 1}
        monkeypatch.setattr(pdf_io, "download", lambda url: b"revised")
        assert c.post(path, json=token).json()["id"] != first
        assert not c.get(search).json()["match"]
        ref = search.replace("营收", f"[ID:{first}.2.1]")
        assert c.get(ref).json()["match"][0]["passage"] == "营收下降风险"
        assert not c.get(ref.replace(path, hk)).json()["match"]
        assert len(c.get(search + f"&version={first}").json()["match"]) == 2
        assert c.put("research/options", json={"disabled": ["cninfo"]}).is_success
        assert not c.get(search + f"&version={first}").json()["match"]
        assert c.get(f"{path}/{first}").status_code == 404
        assert c.post(path, json=token).status_code == 409
        assert c.delete(f"{path}/{first}").is_success
        assert c.put("research/options", json={"disabled": []}).is_success
        assert c.get(path).json()["versions"] == []
        assert not c.get(ref).json()["match"]
        assert c.get(f"{hk}/{other}").content == b"first"
        assert c.delete(f"{hk}/{other}").is_success
        hkex = c.get(hk).json()["candidates"][1]
        assert hkex["provider"] == "hkex"
        monkeypatch.setattr(pdf_io, "parse", lambda data: [""])
        scan = c.post(hk, json={"token": hkex["token"]}).json()["id"]
        assert c.get(hk).json()["versions"][0]["status"] == "pending"
        monkeypatch.setattr(pdf_io, "parse", lambda data: ["风险说明", ""])
        assert c.post(hk, json={"token": hkex["token"]}).json()["reused"]
        assert c.get(hk).json()["versions"][0]["status"] == "partial"
        assert c.delete(f"{hk}/{scan}").is_success
        with cfg.db() as db:
            assert db.execute("SELECT count(*) n FROM pdf_object").fetchone()["n"] == 0


def test_pinned_connection(monkeypatch):
    """模拟 TLS 连接，确认连接目标与校验证书的域名分别受控。"""
    from unittest.mock import MagicMock

    host = "pdf.dfcfw.com"
    raw = b"%PDF-1.7\n%%EOF"
    addresses = [(0, 0, 0, 0, ("1.1.1.1", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: addresses)
    connect = MagicMock()
    context = MagicMock()
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(pdf_io.ssl, "create_default_context", lambda: context)
    tls = context.wrap_socket.return_value.__enter__.return_value
    tls.makefile.return_value = io.BytesIO(
        b"HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\nConnection: close\r\n\r\n"
        + raw
    )
    url = f"https://{host}/pdf/H3_AP123_1.pdf"
    assert pdf_io.download(url) == raw
    assert connect.call_args.args[0] == ("1.1.1.1", 443)
    assert context.wrap_socket.call_args.kwargs["server_hostname"] == host
    addresses.append((0, 0, 0, 0, ("::1", 443)))
    with pytest.raises(ValueError, match="pdf_address"):
        pdf_io.download(url)
    assert connect.call_count == 1


def test_interactions(cfg):
    with cfg.db() as db:
        db.execute("""INSERT INTO job(request_key,payload,kind) VALUES ('qa','{}','collection');
        INSERT INTO public_stock_sns_sseinfo(market,symbol,business_date,provider,identity_key,job_id,subject,record_id,question,reply,replied_time,updated_at)
        SELECT 'SH',s,'2025-01-01','akshare',k,1,s,k,k,'答复',t,d::timestamptz
        FROM (VALUES ('SH.600001','问题','2025-01-03','2025-01-03'),
                     ('SH.600002','其他股票','2025-01-02','2025-01-02'),
                     ('SH.600001','迟到','2025-01-02','2025-02-01'),
                     ('SH.600001','未来','2025-02-01','2025-01-03'),
                     ('SH.600001','无日期','未知','2025-01-03')) v(s,k,t,d);
        INSERT INTO public_stock_irm_cninfo(market,symbol,business_date,provider,identity_key,job_id,subject,record_id,question,answer,updated_time,updated_at)
        VALUES ('SZ','SZ.000001','2025-01-01','akshare','sz',1,'SZ.000001','1','产能','一万吨','2025-01-02 15:36:00','2025-01-03')""")
    with TestClient(create_app(cfg), base_url="http://testserver/api/v1/") as c:
        path = "research/interactions/"
        day = "?as_of=2025-01-04"
        assert c.get(path + "SH.600001" + day).status_code == 401
        c.headers["X-Guanlan"] = "1"
        assert c.post("login", json={"password": "test-password"}).is_success
        rows = c.get(path + "SH.600001" + day).json()
        assert {r["question"]: r["answer"] for r in rows} == {
            "问题": "答复",
            "未来": None,
            "无日期": None,
        }
        assert c.get(path + "SZ.000001" + day).json()[0]["answer"] == "一万吨"
        assert c.put("research/options", json={"disabled": ["cninfo"]}).is_success
        assert not c.get(path + "SZ.000001" + day).json()
        assert c.get(path + "SH.600001" + day).json()


def test_pdf_positions():
    from guanlan.research.locations import locate, restore

    text = "第一章 业务\n单位：万元\n项目|今年|上年\n营收|156|105\n成本|110|89"
    page = "x" * 715 + "\n" + text + "\n" + "y" * 900
    blocks = [
        {"part": i + 1, "passage": page[j : j + 800]}
        for i, j in enumerate(range(0, len(page) - 80, 720))
    ]
    assert restore(blocks) == page
    pos = locate(page, 2, blocks[1]["passage"], "156")
    assert pos == {
        "line": 5,
        "section": "第一章 业务",
        "unit": "万元",
        "header_line": 4,
        "column": 2,
        "header": "今年",
        "row": "营收",
    }
    assert "column" not in locate(text + "|90", 1, text, "156")
    assert "column" not in locate(text, 1, text, "")
    assert restore(blocks[1:]) is None
    blocks[1]["passage"] = "损坏"
    assert restore(blocks) is None
