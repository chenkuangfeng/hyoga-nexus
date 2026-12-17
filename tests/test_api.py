from fastapi.testclient import TestClient
from nexus_api.main import app

client = TestClient(app)

def test_health():
    assert client.get("/api/v1/health").json()["status"] == "ok"

def test_unimplemented_capabilities_are_not_advertised_as_ready():
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200
    data = response.json()
    by_name = {item["name"]: item["status"] for item in data["runtimes"]}
    assert by_name["自研 Native"] == "requires_configuration"
    assert by_name["Codex"] == "requires_configuration"
    assert by_name["Claude Code"] == "planned"
    assert by_name["DeepSeek Harness"] == "planned"
    assert all(item["status"] == "planned" for item in data["channels"][1:])
    capabilities = client.get('/api/v1/runtime-capabilities').json()
    assert capabilities['sandbox']['code_execution'] is False
    assert capabilities['sandbox']['shell'] is False
    assert capabilities['native']['streaming'] is True
    assert capabilities['codex']['status'] == 'implemented'
    assert capabilities['codex']['capability_matrix']['network_control'] == 'unverified'
    import sys
    codex = capabilities['codex']
    assert codex["model_protocols"] == capabilities["native"]["model_protocols"]
    verified = sys.platform == 'linux' and codex['cli_version'] in {'codex-cli 0.167.2', 'codex-cli 0.178.0'}
    assert (codex['capability_matrix']['steer'] == 'supported') == verified
