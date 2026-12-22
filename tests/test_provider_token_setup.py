"""Complete missing iOS campaign setup without replacing apps or retagging links."""

import concurrent.futures
import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient

from fpmeasure.server import create_app
from fpmeasure.service import Service, ServiceError


@pytest.fixture
def service(tmp_path):
    return Service(tmp_path / "setup.sqlite", "https://api.example.test")


def app(service, **extra):
    return service.create_product(
        "team",
        "both",
        "Both",
        android_package="com.example.both",
        ios_app_id="1234567890",
        **extra,
    )


def test_token_can_be_added_later_without_replacing_app_or_link(service):
    product = app(service)
    link = service.create_link(
        "team", product["id"], "Launch", "test", "PL", "launch", True
    )
    android = service.resolve_link(link["slug"], "android")["url"]
    with pytest.raises(ServiceError):
        service.resolve_link(link["slug"], "ios")
    result = service.set_apple_provider_token("team", product["id"], "123456")
    assert result["id"] == product["id"]
    assert result["config"] == product["config"] | {"apple_provider_token": "123456"}
    assert service.list_links("team", product["id"]) == [link]
    assert service.resolve_link(link["slug"], "android")["url"] == android
    query = parse_qs(urlsplit(service.resolve_link(link["slug"], "ios")["url"]).query)
    assert query["pt"] == ["123456"]
    assert query["ct"] == [link["campaign_token"]]
    assert service.integration_status("team", product["id"])["ios"][
        "provider_token_configured"
    ]
    assert service.set_apple_provider_token("team", product["id"], "123456") == result
    with service.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM audit WHERE operation='set_apple_provider_token'"
            ).fetchone()[0]
            == 1
        )
        assert db.execute("SELECT count(*) FROM clicks").fetchone()[0] == 0


@pytest.mark.parametrize(
    "token",
    [
        None,
        123,
        "",
        " ",
        " 123",
        "123 ",
        "abc",
        "1\n",
        "https://example.com?pt=1",
        "1" * 31,
    ],
)
def test_invalid_tokens_never_change_settings(service, token):
    product = app(service)
    with pytest.raises(ServiceError):
        service.set_apple_provider_token("team", product["id"], token)
    assert service.get_product("team", product["id"]) == product


def test_existing_token_cannot_be_changed_or_cleared(service):
    product = app(service, apple_provider_token="111")
    for token in ["222", "", None]:
        with pytest.raises(ServiceError):
            service.set_apple_provider_token("team", product["id"], token)
    assert service.get_product("team", product["id"]) == product


def test_missing_foreign_archived_and_android_only_products_are_denied(service):
    product = app(service)
    for workspace, pid in [("foreign", product["id"]), ("team", "missing")]:
        with pytest.raises(ServiceError):
            service.set_apple_provider_token(workspace, pid, "123")
    android = service.create_product(
        "team", "android", "Android", android_package="com.example.android"
    )
    with pytest.raises(ServiceError):
        service.set_apple_provider_token("team", android["id"], "123")
    service.archive_product("team", product["id"])
    with pytest.raises(ServiceError):
        service.set_apple_provider_token("team", product["id"], "123")


def test_competing_first_tokens_cannot_overwrite_each_other(service):
    product = app(service)

    def set_token(token):
        try:
            return service.set_apple_provider_token("team", product["id"], token)[
                "config"
            ]["apple_provider_token"]
        except ServiceError:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(set_token, ["111", "222"]))
    assert values.count(None) == 1
    assert (
        service.get_product("team", product["id"])["config"]["apple_provider_token"]
        in values
    )


def test_audit_failure_rolls_back_the_setting(service):
    product = app(service)
    with service.db() as db:
        db.execute(
            "CREATE TRIGGER fail_setup BEFORE INSERT ON audit "
            "WHEN NEW.operation='set_apple_provider_token' "
            "BEGIN SELECT RAISE(ABORT, 'fixture'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        service.set_apple_provider_token("team", product["id"], "123")
    assert service.get_product("team", product["id"]) == product


def test_rest_strict_input_and_workspace_boundary(service):
    product = app(service)
    with TestClient(
        create_app(
            service, {"team-setup-secret": "team", "other-setup-secret": "other"}
        ),
        base_url=service.public_url,
    ) as client:
        path = "/v1/products/" + product["id"] + "/apple-provider-token"
        assert client.put(path, json={"apple_provider_token": "123"}).status_code == 401
        assert (
            client.put(
                path,
                json={"apple_provider_token": "123"},
                headers={"Authorization": "Bearer other-setup-secret"},
            ).status_code
            == 400
        )
        headers = {"Authorization": "Bearer team-setup-secret"}
        for data in [
            {},
            {"apple_provider_token": 123},
            {"apple_provider_token": "123", "workspace": "other"},
        ]:
            assert client.put(path, json=data, headers=headers).status_code == 400
        response = client.put(
            path, json={"apple_provider_token": "123"}, headers=headers
        )
        assert response.status_code == 200
        assert response.json()["id"] == product["id"]
        assert (
            client.put(
                path, json={"apple_provider_token": "456"}, headers=headers
            ).status_code
            == 400
        )


@pytest.mark.parametrize("token", [None, "123456"])
def test_integration_explains_token_and_report_setup_independently(service, token):
    product = app(service, apple_provider_token=token)
    before = service.get_product("team", product["id"])
    status = service.integration_status("team", product["id"])
    setup = status["ios"]["setup"]
    provider = setup["provider_token"]
    assert provider["status"] == ("configured" if token else "needs_campaign_link")
    assert provider["parameter"] == "pt"
    assert provider["lookup_api"] == "not_documented"
    assert (
        provider["help_url"]
        == "https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links"
    )
    assert provider["can_defer"] is True
    assert len(provider["steps"]) >= 3
    assert "pt=123456" in provider["example_link"]
    reports = setup["reports"]
    assert reports["provider_token_required"] is False
    assert reports["key_role"] == "Sales and Reports"
    assert reports["request_type"] == "ONGOING"
    assert reports["request_creation_role"] == "Admin"
    assert reports["campaign_report"] == "App Store Downloads Detailed"
    assert reports["campaign_dimension"] == "Campaign"
    assert reports["campaign_parameter"] == "ct"
    assert reports["setup_transport"] == "private_mcp_companion"
    assert reports["browser_fallback"] is False
    assert provider["browser_fallback"] is False
    assert "panel_action" not in reports
    assert not any("private Connect App Store form" in step for step in reports["steps"])
    assert reports["provider_access_check"] == "not_performed_by_guidance"
    assert service.get_product("team", product["id"]) == before


def test_android_only_setup_does_not_request_apple_credentials(service):
    product = service.create_product(
        "team", "android-guidance", "Android", android_package="com.example.android"
    )
    assert service.integration_status("team", product["id"])["ios"]["setup"] is None


def test_mcp_integration_returns_setup_without_requiring_skill_installation(service):
    product = app(service)
    with TestClient(
        create_app(service, {"synthetic-setup-bearer": "team"}),
        base_url=service.public_url,
    ) as client:
        result = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer synthetic-setup-bearer",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "get_integration",
                    "arguments": {"product_id": product["id"]},
                },
            },
        )
    assert result.status_code == 200
    message = result.json()["result"]
    assert not message.get("isError", False)
    import json

    payload = json.loads(
        next(item["text"] for item in message["content"] if item["type"] == "text")
    )
    assert payload["ios"]["setup"]["provider_token"]["status"] == "needs_campaign_link"
    assert payload["ios"]["setup"]["reports"]["provider_token_required"] is False
