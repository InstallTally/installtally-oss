import json
import pytest
from starlette.testclient import TestClient
from fpmeasure.service import Service
from fpmeasure.server import create_app


@pytest.fixture
def client(tmp_path):
    service = Service(tmp_path / "service.sqlite", "http://127.0.0.1:8766")
    with TestClient(
        create_app(service, {"owner-secret": "owner", "other-secret": "other"}),
        base_url="http://127.0.0.1:8766",
    ) as client:
        yield client


def auth(key="owner-secret"):
    return {"Authorization": f"Bearer {key}"}


def new_product(client):
    response = client.post(
        "/v1/products",
        headers=auth(),
        json={
            "measurement_mode": "referral",
            "slug": "mommy",
            "name": "Example App",
            "android_package": "com.example.mommy",
            "ios_app_id": "1234567890",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_rest_auth_and_end_to_end(client):
    assert client.get("/v1/products").status_code == 401
    p = new_product(client)
    assert client.get("/v1/products", headers=auth("other-secret")).json() == []
    assert (
        client.get(
            f"/v1/products/{p['id']}/report", headers=auth("other-secret")
        ).status_code
        == 400
    )
    link = client.post(
        f"/v1/products/{p['id']}/links",
        headers=auth(),
        json={
            "name": "H1",
            "channel": "meta",
            "country": "PL",
            "ad": "h1",
            "test_mode": True,
        },
    ).json()
    redirect = client.get(
        "/r/" + link["slug"], headers={"user-agent": "Android"}, follow_redirects=False
    )
    assert redirect.status_code == 302
    from urllib.parse import parse_qs, urlsplit

    ref = parse_qs(
        parse_qs(urlsplit(redirect.headers["location"]).query)["referrer"][0]
    )
    event = {
        "product_id": p["id"],
        "installation_id": "random-install",
        "platform": "android",
        "referral_token": ref["fp_click"][0],
    }
    assert client.post("/v1/installs", json=event).json()["attributed"]
    assert client.post("/v1/installs", json=event).json()["duplicate"]
    assert (
        client.get(f"/v1/products/{p['id']}/report", headers=auth()).json()["totals"][
            "installs"
        ]
        == 0
    )
    assert (
        client.get(
            f"/v1/products/{p['id']}/report?test_mode=true", headers=auth()
        ).json()["totals"]["installs"]
        == 1
    )


def test_no_user_supplied_workspace_and_no_public_arbitrary_redirect(client):
    assert (
        client.post(
            "/v1/products",
            headers=auth(),
            json={
                "workspace": "other",
                "slug": "aa",
                "name": "A",
                "android_package": "com.a.a",
            },
        ).status_code
        == 400
    )
    p = new_product(client)
    link = client.post(
        f"/v1/products/{p['id']}/links",
        headers=auth(),
        json={"name": "H1", "channel": "meta", "country": "PL", "ad": "h1"},
    ).json()
    response = client.get(
        "/r/" + link["slug"] + "?url=https://evil.example",
        headers={"user-agent": "Android"},
        follow_redirects=False,
    )
    assert "play.google.com" in response.headers["location"]
    assert "evil" not in response.headers["location"]
    assert client.post("/v1/installs", json={"anything": "wrong"}).status_code == 400


def test_mcp_protocol_discovery_and_workspace_bound_product_creation(client):
    headers = auth() | {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
    )
    assert response.status_code == 200, response.text
    response = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    tools = response.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {
        "create_product",
        "list_products",
        "create_link",
        "get_integration",
        "get_report",
        "import_spend",
        "import_outcomes",
    } <= names
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "create_product",
                "arguments": {
                    "slug": "from-mcp",
                    "name": "Other Product",
                    "android_package": "com.example.other",
                },
            },
        },
    )
    assert response.status_code == 200 and not response.json()["result"].get(
        "isError"
    ), response.text
    assert client.get("/v1/products", headers=auth()).json()[0]["slug"] == "from-mcp"
    assert client.get("/v1/products", headers=auth("other-secret")).json() == []
    assert (
        client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"}
        ).status_code
        == 401
    )


def test_body_limit_and_public_rate_limit(client):
    assert client.post("/v1/installs", content="x" * 70000).status_code == 413
    for _ in range(60):
        response = client.post("/v1/installs", json={})
    assert response.status_code == 429


@pytest.mark.parametrize(
    "payload",
    [
        {"slug": 123, "name": "A", "android_package": "com.example.a"},
        {"slug": "aa", "name": "A", "android_package": ["com.example.a"]},
        {"slug": "aa", "name": "A", "web_url": 123},
    ],
)
def test_malformed_product_returns_validation_error(client, payload):
    assert client.post("/v1/products", headers=auth(), json=payload).status_code == 400


def test_import_payload_types_are_validated(client):
    p = new_product(client)
    r = client.post(
        f"/v1/products/{p['id']}/imports/spend", headers=auth(), json={"rows": [None]}
    )
    assert r.status_code == 400


def test_mcp_supplies_product_scoped_sdk_without_a_management_secret(client):
    p = new_product(client)
    headers = auth() | {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_flutter_sdk", "arguments": {"product_id": p["id"]}},
        },
    )
    result = response.json()["result"]
    assert not result.get("isError"), result
    data = json.loads(result["content"][0]["text"])
    assert "lib/fpmeasure_flutter.dart" in data["files"]
    assert p["id"] in data["initialization"]
    assert "owner-secret" not in json.dumps(data)
    response = client.post(
        "/mcp",
        headers=auth("other-secret")
        | {"Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_flutter_sdk", "arguments": {"product_id": p["id"]}},
        },
    )
    assert response.json()["result"]["isError"]


def test_mcp_default_onboarding_has_no_sdk_or_person_level_attribution(client):
    headers = auth() | {"Accept": "application/json, text/event-stream"}

    def call(name, args):
        r = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            },
        )
        return r.json()["result"]

    result = call(
        "create_product",
        {
            "slug": "private",
            "name": "Private",
            "android_package": "com.example.private",
        },
    )
    assert not result.get("isError")
    p = json.loads(result["content"][0]["text"])
    assert p["config"]["measurement_mode"] == "aggregate"
    result = call("get_integration", {"product_id": p["id"]})
    status = json.loads(result["content"][0]["text"])
    assert not status["sdk_required"] and "event_example" not in status
    result = call("get_flutter_sdk", {"product_id": p["id"]})
    assert result["isError"] and "Aggregate" in result["content"][0]["text"]
    kit = call("get_ios_quality_kit", {"product_id": p["id"], "events": ["trial", "onboarding"]})
    assert not kit.get("isError"), kit
    data = json.loads(kit["content"][0]["text"])
    assert data["initialization"] == "InstallTallyQuality(enabled: [.onboarding, .trial])"
    assert data["swift_package"] == {
        "url": "https://github.com/InstallTally/installtally-oss.git",
        "product": "InstallTally",
        "initialization": "AppleQuality(enabled: [.onboarding, .trial], isNewInstall: isNewInstall)",
    }
    assert set(data["files"]) == {"InstallTallyQuality.swift", "LICENSE", "QUALITY.md"}
    assert "SKAdNetwork" in data["files"]["InstallTallyQuality.swift"]
    assert p["id"] not in json.dumps(data)
    for events in [[], ["custom"], ["trial", "trial"]]:
        assert call("get_ios_quality_kit", {"product_id": p["id"], "events": events})["isError"]
