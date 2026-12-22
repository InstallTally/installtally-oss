"""CIMD through the SDK OAuth routes and existing private consent API."""

import json
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient
from test_account_api import APP_KEY, headers
from test_cimd import DOCUMENT, URL
from test_oauth import APP, CHALLENGE, ORIGIN, READ, RESOURCE, VERIFIER, WRITE

from fpmeasure.accounts import Accounts
from fpmeasure.browser_api import BrowserAPI
from fpmeasure.cimd import ClientMetadata
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.server import create_app
from fpmeasure.service import Service

CALLBACK = "http://127.0.0.1:49152/callback"


@pytest.fixture
def flow(tmp_path):
    service = Service(tmp_path / "cimd.sqlite", ORIGIN)
    accounts = Accounts(service)
    account = accounts._account_for_verified_identity(
        "https://identity.example.test", "fixture"
    )["id"]
    session = accounts._start_session(account)
    workspace = accounts.create_workspace(account, "Fixture workspace")["id"]
    current, fetched = [DOCUMENT.copy()], []

    async def fetch(url):
        fetched.append(url)
        return {b"cache-control": b"no-store"}, json.dumps(current[0]).encode()

    metadata = ClientMetadata(fetch=fetch)
    oauth = OAuthServer(OAuthGrants(accounts, RESOURCE), APP, [], metadata=metadata)
    browser = BrowserAPI(
        OidcLogin(
            accounts,
            OidcConfig(
                issuer="https://identity.example.test",
                client_id="fixture",
                client_secret="fixture-secret",
                app_origin=APP,
            ),
        ),
        APP_KEY,
        oauth=oauth,
    )
    with TestClient(
        create_app(service, {"legacy-fixture-key": "legacy"}, browser=browser),
        base_url=ORIGIN,
    ) as client:
        yield dict(
            client=client,
            oauth=oauth,
            browser=browser,
            current=current,
            fetched=fetched,
            session={"token": session.token, "csrf_token": session.csrf_token},
            workspace=workspace,
        )


def begin(flow, callback=CALLBACK):
    return flow["client"].get(
        "/authorize",
        params=dict(
            client_id=URL,
            redirect_uri=callback,
            response_type="code",
            code_challenge=CHALLENGE,
            code_challenge_method="S256",
            scope=f"{READ} {WRITE}",
            resource=RESOURCE,
            state="fixture-state",
        ),
        follow_redirects=False,
    )


def pending(flow):
    response = begin(flow)
    assert response.status_code == 302, response.text
    handle = parse_qs(urlsplit(response.headers["location"]).query)["request"][0]
    data = {"request": handle, "binding": secrets.token_urlsafe(32)}
    assert post(flow, "start", data).status_code == 200
    assert post(flow, "consent", data).status_code == 200
    return data


def post(flow, action, data):
    return flow["client"].post(
        "/internal/app/oauth/" + action, headers=headers(flow["session"]), json=data
    )


def test_dynamic_metadata_sdk_exchange_refresh_and_private_consent_revocation(flow):
    discovery = flow["client"].get("/.well-known/oauth-authorization-server").json()
    assert discovery["client_id_metadata_document_supported"] is True
    assert "registration_endpoint" not in discovery
    data = pending(flow)
    # One resolution per HTTP operation even when metadata says no-store.
    assert len(flow["fetched"]) == 3
    result = post(
        flow, "approve", data | {"workspace_id": flow["workspace"], "scopes": [READ]}
    )
    assert result.status_code == 200, result.text
    query = parse_qs(urlsplit(result.json()["url"]).query)
    assert query["iss"] == [ORIGIN + "/"]
    response = flow["client"].post(
        "/token",
        data=dict(
            client_id=URL,
            grant_type="authorization_code",
            code=query["code"][0],
            redirect_uri=CALLBACK,
            code_verifier=VERIFIER,
            resource=RESOURCE,
        ),
    )
    assert response.status_code == 200, response.text
    tokens = response.json()
    assert len(flow["fetched"]) == 5
    refresh = flow["client"].post(
        "/token",
        data=dict(
            client_id=URL,
            grant_type="refresh_token",
            refresh_token=tokens["refresh_token"],
            resource=RESOURCE,
        ),
    )
    assert refresh.status_code == 200
    access = refresh.json()["access_token"]
    assert flow["oauth"].grants.load_access(access).scopes == [READ]
    grants = (
        flow["client"]
        .get("/internal/app/oauth/grants", headers=headers(flow["session"]))
        .json()
    )
    assert post(flow, f"grants/{grants[0]['id']}/revoke", {}).status_code == 200
    assert (
        flow["client"]
        .post("/mcp", headers={"Authorization": "Bearer " + access}, json={})
        .status_code
        == 401
    )


@pytest.mark.parametrize(
    "callback",
    [
        "http://localhost:49152/callback",
        "http://127.0.0.1:49152/other",
        "http://127.0.0.1:49152/callback?state=x",
        "http://127.0.0.1:0/callback",
    ],
)
def test_dynamic_callback_matching_does_not_expand_host_path_or_query(flow, callback):
    response = begin(flow, callback)
    assert response.status_code == 400
    assert "location" not in response.headers


def test_metadata_change_after_consent_cannot_replace_approved_client(flow):
    data = pending(flow)
    flow["current"][0] = DOCUMENT | {"client_name": "Changed identity"}
    assert (
        post(
            flow,
            "approve",
            data | {"workspace_id": flow["workspace"], "scopes": [READ]},
        ).status_code
        == 400
    )
    assert (
        flow["oauth"].list_grants(
            flow["oauth"].grants.accounts.authenticate(flow["session"]["token"])
        )
        == []
    )


def test_runtime_cimd_is_explicit_and_accepts_no_static_clients(tmp_path):
    from test_oauth_configuration import configuration

    service = Service(tmp_path / "configured.sqlite", ORIGIN)
    browser = BrowserAPI.from_config(
        service, configuration() | {"oauth": {"cimd": True}}
    )
    assert browser.oauth.metadata is not None
    with TestClient(
        create_app(service, {"legacy-fixture-key": "legacy"}, browser=browser),
        base_url=ORIGIN,
    ) as client:
        assert (
            client.get("/.well-known/oauth-authorization-server").json()[
                "client_id_metadata_document_supported"
            ]
            is True
        )
