"""Optional runtime activation with synthetic clients and no provider network."""

import json

import pytest
from starlette.testclient import TestClient
from test_oauth import APP, CALLBACK, CHALLENGE, CLIENTS, ORIGIN, READ, RESOURCE

from fpmeasure.browser_api import BrowserAPI
from fpmeasure.server import create_app, main
from fpmeasure.service import Service


def configuration():
    return dict(
        issuer="https://identity.example.test",
        client_id="fixture-login-client",
        client_secret="private-fixture-provider-secret",
        app_origin=APP,
        application_key="private-fixture-application-key-at-least-32-characters",
    )


@pytest.mark.parametrize("flag", ["1", "0", "invalid"])
def test_paperclip_deployment_flag_preserves_cimd(tmp_path, monkeypatch, flag):
    runtime = dict(
        db_path=str(tmp_path / "oauth.sqlite"),
        public_url=ORIGIN,
        browser=configuration() | {"oauth": {"cimd": True}},
    )
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps(runtime))
    monkeypatch.setenv("INSTALLTALLY_PAPERCLIP_DCR", flag)
    monkeypatch.setattr("sys.argv", ["fpmeasure-service"])

    def run(app, **kwargs):
        with TestClient(app, base_url=ORIGIN) as client:
            metadata = client.get("/.well-known/oauth-authorization-server").json()
            assert metadata["client_id_metadata_document_supported"]
            assert ("registration_endpoint" in metadata) == (flag == "1")

    monkeypatch.setattr("uvicorn.run", run)
    main()


def schema(service):
    with service.db() as db:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master")}


@pytest.mark.parametrize("setting", ["absent", None])
def test_runtime_oauth_stays_disabled_without_explicit_configuration(tmp_path, setting):
    service = Service(tmp_path / "disabled.sqlite", ORIGIN)
    config = configuration()
    if setting is None:
        config["oauth"] = None
    browser = BrowserAPI.from_config(service, config)
    assert browser.oauth is None
    assert not any(name.startswith("oauth_") for name in schema(service))
    with TestClient(
        create_app(service, {"legacy-fixture-key": "legacy"}, browser=browser),
        base_url=ORIGIN,
    ) as client:
        assert client.get("/.well-known/oauth-authorization-server").status_code == 404
        assert (
            client.get(
                "/v1/products", headers={"Authorization": "Bearer legacy-fixture-key"}
            ).status_code
            == 200
        )


def test_runtime_enables_same_resource_and_private_consent_boundary(tmp_path):
    service = Service(tmp_path / "enabled.sqlite", ORIGIN)
    browser = BrowserAPI.from_config(
        service, configuration() | {"oauth": {"clients": CLIENTS}}
    )
    assert browser.oauth.grants.accounts is browser.accounts
    assert browser.oauth.grants.resource == RESOURCE
    assert browser.oauth.app_origin == APP
    with TestClient(
        create_app(service, {"legacy-fixture-key": "legacy"}, browser=browser),
        base_url=ORIGIN,
    ) as client:
        metadata = client.get("/.well-known/oauth-authorization-server").json()
        assert metadata["issuer"] == ORIGIN + "/"
        assert "registration_endpoint" not in metadata
        assert not metadata.get("client_id_metadata_document_supported", False)
        response = client.get(
            "/authorize",
            params=dict(
                client_id=CLIENTS[0]["client_id"],
                redirect_uri=CALLBACK,
                code_challenge=CHALLENGE,
                code_challenge_method="S256",
                response_type="code",
                scope=READ,
                resource=RESOURCE,
            ),
            follow_redirects=False,
        )
        assert response.status_code == 302
        assert response.headers["location"].startswith(
            APP + "/oauth/authorize?request="
        )
        assert client.post("/internal/app/oauth/approve", json={}).status_code == 401


@pytest.mark.parametrize(
    "oauth",
    [
        True,
        {},
        {"clients": []},
        {"clients": CLIENTS, "resource": "https://other.example/mcp"},
        {"clients": [CLIENTS[0], CLIENTS[0]]},
        {
            "clients": [
                CLIENTS[0] | {"redirect_uris": ["http://external.example/callback"]}
            ]
        },
        {
            "clients": [
                CLIENTS[0]
                | {"redirect_uris": ["https://client.example/cb?state=forged"]}
            ]
        },
        {"clients": [CLIENTS[0] | {"scope": "admin"}]},
        {"clients": [CLIENTS[0] | {"client_secret": "private-client-secret"}]},
        {"clients": [CLIENTS[0] | {"redirect_uris": "https://client.example/cb"}]},
        {"clients": [CLIENTS[0] | {"client_id": 123}]},
        {"clients": [None]},
        {"clients": [CLIENTS[0] | {"client_id": f"client-{i}"} for i in range(101)]},
    ],
)
def test_invalid_oauth_rejected_before_any_account_schema_and_without_secret_details(
    tmp_path, oauth
):
    service = Service(tmp_path / "invalid.sqlite", ORIGIN)
    before = schema(service)
    with pytest.raises(ValueError) as failure:
        BrowserAPI.from_config(service, configuration() | {"oauth": oauth})
    assert "private-" not in str(failure.value)
    assert schema(service) == before


def test_invalid_oauth_service_origin_rejected_before_account_schema(tmp_path):
    service = Service(
        tmp_path / "invalid-origin.sqlite", "https://api.example.test/path"
    )
    before = schema(service)
    with pytest.raises(ValueError):
        BrowserAPI.from_config(
            service, configuration() | {"oauth": {"clients": CLIENTS}}
        )
    assert schema(service) == before


def test_http_entrypoint_uses_optional_runtime_config_without_touching_client_settings(
    tmp_path, monkeypatch
):
    runtime = dict(
        db_path=str(tmp_path / "entry.sqlite"),
        public_url=ORIGIN,
        credentials={"legacy-fixture-key": "legacy"},
        browser=configuration() | {"oauth": {"clients": CLIENTS}},
    )
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps(runtime))
    monkeypatch.setattr("sys.argv", ["fpmeasure-service"])
    seen = []

    def run(app, **kwargs):
        seen.append(kwargs)
        with TestClient(app, base_url=ORIGIN) as client:
            assert (
                client.get("/.well-known/oauth-authorization-server").status_code == 200
            )
            assert client.post("/mcp", json={}).status_code == 401

    monkeypatch.setattr("uvicorn.run", run)
    main()
    assert len(seen) == 1
    assert seen[0]["access_log"] is False
    assert seen[0]["proxy_headers"] is False


@pytest.mark.parametrize("setting", ["omitted", "empty"])
def test_http_entrypoint_can_start_self_service_oauth_without_workspace_bearers(
    tmp_path, monkeypatch, setting
):
    runtime = dict(
        db_path=str(tmp_path / "self-service.sqlite"),
        public_url=ORIGIN,
        browser=configuration() | {"oauth": {"clients": CLIENTS}},
    )
    if setting == "empty":
        runtime["credentials"] = {}
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps(runtime))
    monkeypatch.setattr("sys.argv", ["fpmeasure-service"])
    seen = []

    def run(app, **kwargs):
        seen.append(kwargs)
        with TestClient(app, base_url=ORIGIN) as client:
            assert client.get("/health").status_code == 200
            assert (
                client.get("/.well-known/oauth-authorization-server").status_code == 200
            )
            challenge = client.post("/mcp", json={})
            assert challenge.status_code == 401
            assert (
                'resource_metadata="' + ORIGIN in challenge.headers["www-authenticate"]
            )
            assert client.get("/v1/products").status_code == 401
            assert client.get("/internal/app/me").status_code == 401

    monkeypatch.setattr("uvicorn.run", run)
    main()
    assert len(seen) == 1
    assert seen[0]["access_log"] is False
    assert seen[0]["proxy_headers"] is False


@pytest.mark.parametrize("browser_enabled", [False, True])
def test_empty_credentials_without_oauth_cannot_start_an_unprotected_service(
    tmp_path, browser_enabled
):
    service = Service(tmp_path / "unprotected.sqlite", ORIGIN)
    browser = (
        BrowserAPI.from_config(service, configuration()) if browser_enabled else None
    )
    with pytest.raises(ValueError):
        create_app(service, {}, browser=browser)


@pytest.mark.parametrize(
    "credentials",
    [
        None,
        [],
        "private-malformed-value",
        {123: "workspace"},
        {"private-malformed-value": 123},
        {"short": "workspace"},
        {"private-malformed-value": ""},
    ],
)
def test_malformed_legacy_credentials_are_rejected_even_with_oauth(
    tmp_path, credentials
):
    service = Service(tmp_path / "invalid-credentials.sqlite", ORIGIN)
    browser = BrowserAPI.from_config(
        service, configuration() | {"oauth": {"clients": CLIENTS}}
    )
    with pytest.raises(ValueError) as failure:
        create_app(service, credentials, browser=browser)
    assert "private-malformed-value" not in str(failure.value)
