"""Workflow entry points must be discoverable through the real MCP protocol."""

import json

import pytest
from starlette.testclient import TestClient

from fpmeasure.server import create_app
from fpmeasure.service import Service


def test_setup_and_read_only_doctor_are_available_without_embedded_credentials(
    tmp_path,
):
    service = Service(tmp_path / "workflows.sqlite", "https://api.example.test")
    secret = "synthetic-workflow-bearer"
    with TestClient(
        create_app(service, {secret: "workspace"}), base_url=service.public_url
    ) as client:

        def request(method, params, authenticated=True):
            headers = {"Accept": "application/json, text/event-stream"}
            if authenticated:
                headers["Authorization"] = "Bearer " + secret
            return client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )

        assert request("prompts/list", {}, False).status_code == 401
        listed = request("prompts/list", {}).json()["result"]["prompts"]
        assert {"setup", "doctor", "connect_product"} <= {p["name"] for p in listed}
        setup = request(
            "prompts/get",
            {"name": "setup", "arguments": {"product_name": "Orbit Notes"}},
        )
        assert setup.status_code == 200
        setup_text = json.dumps(setup.json()["result"])
        assert (
            "Orbit Notes" in setup_text
            and "create_product" in setup_text
            and "test" in setup_text
        )
        assert "Automatically detect" in setup_text
        assert "setup-app-store-reports" in setup_text
        assert "setup-google-play-reports" in setup_text
        assert "prepare-store-access" in setup_text
        assert "ask iOS, Android or both before any" not in setup_text
        assert "private panel for provider keys" not in setup_text
        diagnostic = request(
            "prompts/get",
            {"name": "doctor", "arguments": {"product_id": "selected-app-id"}},
        )
        assert diagnostic.status_code == 200
        text = json.dumps(diagnostic.json()["result"])
        assert "selected-app-id" in text and "read-only" in text.lower()
        assert "get_integration" in text and "get_report" in text
        assert "PASS" in text and "NOT RUN" in text and "unknown" in text
        assert secret not in setup_text + text


@pytest.mark.parametrize("platforms", ["auto", "ask", "ios", "android", "both"])
def test_setup_accepts_explicit_platform_scope(tmp_path, platforms):
    service = Service(tmp_path / "platform-scope.sqlite", "https://api.example.test")
    with TestClient(
        create_app(service, {"synthetic-platform-bearer": "team"}),
        base_url=service.public_url,
    ) as client:
        response = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer synthetic-platform-bearer",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "prompts/get",
                "params": {
                    "name": "setup",
                    "arguments": {"product_name": "Orbit", "platforms": platforms},
                },
            },
        )
    body = response.json()
    assert "error" not in body, body
    assert response.status_code == 200
    text = json.dumps(body["result"])
    if platforms in {"auto", "ask"}:
        assert "Automatically detect" in text
        assert "ask iOS, Android or both before any" not in text
    else:
        assert f"Selected platforms: {platforms}." in text
    assert service.list_products("team") == []


def test_setup_rejects_unknown_platform_instead_of_selecting_both(tmp_path):
    service = Service(tmp_path / "bad-platform.sqlite", "https://api.example.test")
    with TestClient(
        create_app(service, {"synthetic-platform-bearer": "team"}),
        base_url=service.public_url,
    ) as client:
        response = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer synthetic-platform-bearer",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "prompts/get",
                "params": {"name": "setup", "arguments": {"platforms": "windows"}},
            },
        )
    assert "error" in response.json()
    assert service.list_products("team") == []
