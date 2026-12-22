"""Credential management is owner/session-only, never bearer REST or MCP."""

import json

import pytest
from starlette.testclient import TestClient

from fpmeasure.browser_api import BrowserAPI
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.server import create_app

pytest_plugins = ["test_play_connections"]

KEY = "fixture-app-key-at-least-32-characters"
ORIGIN = "https://app.example.test"


@pytest.fixture
def api(setup):
    s = setup
    browser = BrowserAPI(
        OidcLogin(
            s.accounts,
            OidcConfig(
                issuer="https://id.example.test",
                client_id="fixture",
                client_secret="fixture",
                app_origin=ORIGIN,
            ),
        ),
        KEY,
        play_connections=s.vault,
    )
    s.sessions = {
        role: s.accounts._start_session(getattr(s, role))
        for role in ("owner", "editor", "viewer", "outsider")
    }
    with TestClient(
        create_app(s.service, {"fixture-legacy-key": s.ws}, browser=browser),
        base_url=s.service.public_url,
    ) as client:
        s.client = client
        yield s


def headers(s, role="owner", **changes):
    session = s.sessions[role]
    return {
        "Authorization": "App " + KEY,
        "Origin": ORIGIN,
        "X-Fpmeasure-Session": session.token,
        "X-Fpmeasure-CSRF": session.csrf_token,
        "X-Fpmeasure-Workspace": s.ws,
    } | changes


def path(s, product=None):
    return f"/internal/app/products/{product or s.product}/play-connections/play"


def payload(s, **changes):
    return {
        "bucket": "pubsite_prod_rev_1234567890",
        "credentials": s.info,
        "expected_revision": 0,
        "months_back": 1,
        "breakdowns": ["country"],
        "acknowledge_account_wide_access": True,
    } | changes


def test_owner_credential_lifecycle_preserves_privacy_and_verification_limits(
    api,
):
    s = api
    assert (
        s.client.get("/internal/app/me", headers=headers(s)).json()["capabilities"][
            "google_play_connections"
        ]
        is True
    )
    missing = s.client.get(path(s), headers=headers(s))
    assert missing.status_code == 404
    assert missing.json() == {"error": "Customer source credentials not configured"}
    response = s.client.put(path(s), headers=headers(s), json=payload(s))
    assert response.status_code == 201, response.text
    assert response.json()["credential_revision"] == 1
    assert response.json()["access_verification"] == "not_asserted" and not s.calls
    assert response.headers["cache-control"] == "no-store"
    assert s.client.get(path(s), headers=headers(s)).json() == response.json()
    for secret in (
        "BEGIN PRIVATE KEY",
        s.info["client_email"],
        s.info["private_key_id"],
        "ciphertext",
        "nonce",
        "pubsite_prod",
    ):
        assert secret not in response.text
    assert (
        s.client.put(
            path(s),
            headers=headers(s),
            json=payload(s, expected_revision=1, bucket=None),
        ).status_code
        == 200
    )
    assert (
        s.client.request(
            "DELETE", path(s), headers=headers(s), json={"expected_revision": 1}
        ).status_code
        == 400
    )
    removed = s.client.request(
        "DELETE", path(s), headers=headers(s), json={"expected_revision": 2}
    )
    assert (
        removed.status_code == 200
        and removed.json()["credential_state"] == "disconnected"
    )
    assert removed.json()["source"]["enabled"] is False


@pytest.mark.parametrize("role", ["editor", "viewer", "outsider"])
def test_customer_credential_operations_are_owner_only(api, role):
    s = api
    assert s.client.put(path(s), headers=headers(s), json=payload(s)).status_code == 201
    for method, body in [
        ("GET", None),
        ("PUT", payload(s, expected_revision=1)),
        ("DELETE", {"expected_revision": 1}),
    ]:
        response = s.client.request(
            method, path(s), headers=headers(s, role), json=body
        )
        assert response.status_code == 403, (method, response.text)
    assert s.client.get(path(s), headers=headers(s)).json()["credential_revision"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"Origin": "https://attacker.test"},
        {"X-Fpmeasure-CSRF": "wrong"},
        {"X-Fpmeasure-Session": "wrong"},
        {"Authorization": "Bearer fixture-legacy-key"},
    ],
)
def test_credential_write_requires_app_key_live_session_origin_and_csrf(api, change):
    s = api
    assert s.client.put(
        path(s), headers=headers(s, **change), json=payload(s)
    ).status_code in (401, 403)
    assert s.client.get(path(s), headers=headers(s)).status_code == 404


def test_foreign_product_and_revoked_session_cannot_read_or_mutate_keys(api):
    s = api
    assert (
        s.client.put(
            path(s, s.foreign), headers=headers(s), json=payload(s)
        ).status_code
        == 400
    )
    assert s.client.put(path(s), headers=headers(s), json=payload(s)).status_code == 201
    s.accounts.logout(s.sessions["owner"].token)
    assert s.client.get(path(s), headers=headers(s)).status_code == 401


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_revision": True},
        {"months_back": "3"},
        {"credentials": {"private_key": "DO-NOT-ECHO"}},
        {"credentials_file": "/etc/passwd"},
        {"workspace": "foreign"},
        {"acknowledge_account_wide_access": False},
        {"acknowledge_account_wide_access": 1},
    ],
)
def test_credential_body_is_strict_and_never_echoes_secret_values(api, changes):
    s = api
    response = s.client.put(path(s), headers=headers(s), json=payload(s, **changes))
    assert response.status_code == 400, response.text
    assert (
        "DO-NOT-ECHO" not in response.text and "BEGIN PRIVATE KEY" not in response.text
    )
    assert s.client.get(path(s), headers=headers(s)).status_code == 404


def test_credentials_are_absent_from_public_rest_mcp_and_head_cannot_write(api):
    s = api
    public = path(s).replace("/internal/app", "/v1")
    response = s.client.put(
        public, headers={"Authorization": "Bearer fixture-legacy-key"}, json=payload(s)
    )
    assert response.status_code in (404, 405)
    assert (
        s.client.request(
            "HEAD", path(s), headers=headers(s), json=payload(s)
        ).status_code
        == 404
    )
    tools = s.client.post(
        "/mcp",
        headers={
            "Authorization": "Bearer fixture-legacy-key",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    ).json()["result"]["tools"]
    assert len(tools) == 36
    assert all("credentials" not in json.dumps(tool["inputSchema"]) for tool in tools)
    assert s.client.get(path(s), headers=headers(s)).status_code == 404


def test_default_browser_configuration_has_no_customer_credential_surface(setup):
    s = setup
    browser = BrowserAPI(
        OidcLogin(
            s.accounts,
            OidcConfig(
                issuer="https://id.example.test",
                client_id="fixture",
                client_secret="fixture",
                app_origin=ORIGIN,
            ),
        ),
        KEY,
    )
    s.sessions = {"owner": s.accounts._start_session(s.owner)}
    with TestClient(
        create_app(s.service, {"fixture-legacy-key": s.ws}, browser=browser),
        base_url=s.service.public_url,
    ) as client:
        assert (
            client.get("/internal/app/me", headers=headers(s)).json()["capabilities"][
                "google_play_connections"
            ]
            is False
        )
        assert (
            client.put(path(s), headers=headers(s), json=payload(s)).status_code == 404
        )


@pytest.mark.parametrize(
    "change",
    [
        {"encryption": {}},
        {"interval_seconds": True},
        {"interval_seconds": 0},
        {"max_jobs": 101},
        {"extra": True},
    ],
)
def test_invalid_activation_is_redacted_and_precedes_optional_account_schema(
    setup, monkeypatch, change
):
    import base64
    import sys

    from fpmeasure.server import main

    s = setup
    config = {
        "encryption": {
            "active_key": "first",
            "keys": {"first": base64.urlsafe_b64encode(b"a" * 32).decode()},
        }
    } | change

    def forbidden(*args, **kwargs):
        pytest.fail("Invalid provider configuration reached account construction")

    monkeypatch.setattr(BrowserAPI, "from_config", forbidden)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-server"])
    monkeypatch.setenv(
        "FPMEASURE_RUNTIME_JSON",
        json.dumps(
            {
                "db_path": s.service.db_path,
                "public_url": s.service.public_url,
                "credentials": {"fixture-legacy-key": s.ws},
                "browser": {},
                "customer_google_play": config,
            }
        ),
    )
    with pytest.raises(ValueError, match="Invalid customer Google Play configuration"):
        main()


def test_runtime_activation_composes_private_api_and_stored_source_worker(
    setup, monkeypatch
):
    import base64
    import sys
    import time

    import uvicorn
    from test_play_connections import connect

    from fpmeasure.server import main
    from fpmeasure.worker_runtime import read_status

    s = setup
    connect(s)

    # A provider failure establishes a scheduled attempt without real I/O.
    def no_network(_info):
        from fpmeasure.connectors.google_play_download import DownloadError

        raise DownloadError("permission_denied")

    import fpmeasure.play_connections as module

    original = module.PlayConnections.__init__

    def initialized(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.downloader_factory = no_network

    monkeypatch.setattr(module.PlayConnections, "__init__", initialized)
    session = s.accounts._start_session(s.owner)
    s.sessions = {"owner": session}

    def serve(app, **kwargs):
        with TestClient(app, base_url=s.service.public_url) as client:
            assert client.get(path(s), headers=headers(s)).status_code == 200
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with s.service.db() as db:
                    observed = read_status(db, s.product, "play")
                if observed["state"] == "waiting":
                    break
                time.sleep(0.01)
            assert observed["state"] == "waiting"
            result = client.get(
                f"/internal/app/products/{s.product}/store-sources/play/jobs",
                headers=headers(s),
            ).json()
            assert (
                result["jobs"][0]["state"] == "failed"
                and result["jobs"][0]["error_code"] == "permission_denied"
            )

    monkeypatch.setattr(uvicorn, "run", serve)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-server"])
    monkeypatch.setenv(
        "FPMEASURE_RUNTIME_JSON",
        json.dumps(
            {
                "db_path": s.service.db_path,
                "public_url": s.service.public_url,
                "credentials": {"fixture-legacy-key": s.ws},
                "browser": {
                    "issuer": "https://id.example.test",
                    "client_id": "fixture",
                    "client_secret": "fixture",
                    "app_origin": ORIGIN,
                    "application_key": KEY,
                },
                "customer_google_play": {
                    "encryption": {
                        "active_key": "first",
                        "keys": {"first": base64.urlsafe_b64encode(b"a" * 32).decode()},
                    },
                    "interval_seconds": 60,
                    "max_jobs": 1,
                },
            }
        ),
    )
    main()
    with s.service.db() as db:
        assert read_status(db, s.product, "play")["state"] == "stopped"


def test_deep_json_is_rejected_without_internal_error_or_echo(api):
    s = api
    raw = '{"credentials":' + ("[" * 1500) + '"PRIVATE-MARKER"' + ("]" * 1500) + "}"
    response = s.client.put(
        path(s), headers=headers(s) | {"Content-Type": "application/json"}, content=raw
    )
    assert response.status_code == 400
    assert "PRIVATE-MARKER" not in response.text
