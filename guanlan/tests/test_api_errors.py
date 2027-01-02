"""使用隔离库验证工作台异常边界，不向浏览器和日志输出异常正文。"""

from fastapi.testclient import TestClient
from guanlan.api import create_app
from psycopg import OperationalError


def test_api_errors(cfg, caplog):
    app = create_app(cfg)

    @app.get("/api/v1/probe/{case}")
    def probe(case: str):
        if case == "schema":
            with cfg.db() as db:
                db.execute("SELECT private_missing_column FROM lhb_seat")
        if case == "connection":
            raise OperationalError("private_connection")
        raise RuntimeError("private_body")

    # 应用最后挂载 MCP 兜底路由，测试探针须优先匹配。
    app.router.routes.insert(0, app.router.routes.pop())
    with TestClient(app) as client:
        for case, status, code in [
            ("schema", 503, "database_schema_unavailable"),
            ("connection", 503, "database_unavailable"),
            ("other", 500, "internal_error"),
        ]:
            result = client.get(f"/api/v1/probe/{case}?secret=private_query")
            trace = result.headers["x-request-id"]
            assert result.status_code == status
            assert result.json() == {"detail": code, "request_id": trace}
            assert trace in caplog.text
            assert result.headers["cache-control"] == "no-store"
            assert "private_" not in caplog.text + result.text
        assert client.get("/api/v1/workspace").status_code == 401
