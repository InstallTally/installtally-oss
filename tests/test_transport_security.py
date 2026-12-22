"""Browsers must refuse to talk to InstallTally hosts over plain HTTP."""

from starlette.testclient import TestClient

from fpmeasure.server import create_app
from fpmeasure.service import Service

HSTS = "max-age=31536000"


def test_every_api_response_asks_browsers_to_use_https_only(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://api.example.test")
    client = TestClient(create_app(service, {"synthetic-test-token": "owner"}), base_url="https://api.example.test")
    for method, path in (("GET", "/health"), ("GET", "/v1/products"), ("POST", "/mcp"), ("GET", "/r/missing")):
        response = client.request(method, path, follow_redirects=False)
        assert response.headers.get("strict-transport-security") == HSTS, (method, path, response.status_code)
