from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from starlette.testclient import TestClient
from test_oidc import Provider

from fpmeasure.accounts import Accounts
from fpmeasure.browser_api import BrowserAPI
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.server import create_app
from fpmeasure.service import Service

APP_KEY = "synthetic-application-key-at-least-32-characters"
APP_ORIGIN = "https://app.example.test"
PREFIX = "/internal/app"


@pytest.fixture
def app_client(tmp_path):
    service = Service(tmp_path / "api.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    provider = Provider()
    login = OidcLogin(
        accounts,
        OidcConfig(
            issuer=provider.issuer,
            client_id="fixture-client",
            client_secret="fixture-client-secret",
            app_origin=APP_ORIGIN,
        ),
        transport=httpx2.MockTransport(provider.request),
    )
    browser = BrowserAPI(login, APP_KEY)
    with TestClient(
        create_app(service, {"legacy-secret": "legacy"}, browser=browser),
        base_url=service.public_url,
    ) as client:
        yield client, browser, provider


def headers(session=None, **extra):
    result = {"Authorization": "App " + APP_KEY, "Origin": APP_ORIGIN}
    if session:
        result |= {
            "X-Fpmeasure-Session": session["token"],
            "X-Fpmeasure-CSRF": session["csrf_token"],
        }
    return result | extra


def signed_login(client, provider, subject="customer-123", **claims):
    provider.claim_changes = {"sub": subject} | claims
    response = client.post(PREFIX + "/login/start", headers=headers(), json={})
    assert response.status_code == 200, response.text
    started = response.json()
    provider.authorization = parse_qs(urlsplit(started["url"]).query)
    response = client.post(
        PREFIX + "/login/complete",
        headers=headers(),
        json={
            "state": provider.authorization["state"][0],
            "binding": started["binding"],
            "code": "provider-code",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def new_workspace(client, session):
    response = client.post(
        PREFIX + "/workspaces", headers=headers(session), json={"name": "Orbit Notes"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_application_server_key_is_required_even_for_login(app_client):
    client, _, _ = app_client
    for supplied in (
        {},
        {"Authorization": "Bearer legacy-secret"},
        {"Authorization": "App wrong-key"},
    ):
        response = client.post(PREFIX + "/login/start", headers=supplied, json={})
        assert response.status_code == 401
        assert response.headers["cache-control"] == "no-store"
    assert client.get(PREFIX + "/me", headers=headers()).status_code == 401


def test_verified_customer_can_create_workspace_product_import_and_read_report(
    app_client,
):
    client, browser, provider = app_client
    session = signed_login(client, provider)
    me = client.get(PREFIX + "/me", headers=headers(session)).json()
    assert me["workspaces"] == []
    ws = new_workspace(client, session)
    auth = headers(session, **{"X-Fpmeasure-Workspace": ws["id"]})
    response = client.post(
        PREFIX + "/products",
        headers=auth,
        json={
            "slug": "orbit-notes",
            "name": "Orbit Notes",
            "android_package": "com.example.orbit",
        },
    )
    assert response.status_code == 201, response.text
    product = response.json()
    assert product["config"]["measurement_mode"] == "aggregate"
    response = client.post(
        PREFIX + f"/products/{product['id']}/imports/outcomes",
        headers=auth,
        json={
            "source": "synthetic-store-report",
            "rows": [
                {
                    "day": "2026-11-01",
                    "channel": "google",
                    "campaign": "launch",
                    "country": "PL",
                    "platform": "android",
                    "installs": 42,
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    report = client.get(PREFIX + f"/products/{product['id']}/report", headers=auth)
    assert report.status_code == 200
    assert report.json()["aggregate_outcomes"][0]["installs"] == 42
    assert report.json()["totals"]["installs"] is None
    assert report.headers["cache-control"] == "no-store"
    assert browser.accounts.list_workspaces(me["account"]["id"])[0]["role"] == "owner"


def test_workspace_header_is_checked_and_roles_change_without_new_login(app_client):
    client, _, provider = app_client
    owner = signed_login(client, provider, "owner")
    viewer = signed_login(client, provider, "viewer")
    ws = new_workspace(client, owner)
    viewer_id = client.get(PREFIX + "/me", headers=headers(viewer)).json()["account"][
        "id"
    ]
    owner_auth = headers(owner, **{"X-Fpmeasure-Workspace": ws["id"]})
    viewer_auth = headers(viewer, **{"X-Fpmeasure-Workspace": ws["id"]})
    assert client.get(PREFIX + "/products", headers=viewer_auth).status_code == 403
    member_url = PREFIX + f"/workspaces/{ws['id']}/members/{viewer_id}"
    assert (
        client.put(
            member_url, headers=headers(owner), json={"role": "viewer"}
        ).status_code
        == 200
    )
    assert client.get(PREFIX + "/products", headers=viewer_auth).status_code == 200
    payload = {"slug": "orbit", "name": "Orbit", "android_package": "com.example.orbit"}
    assert (
        client.post(PREFIX + "/products", headers=viewer_auth, json=payload).status_code
        == 403
    )
    assert (
        client.put(
            member_url, headers=headers(viewer), json={"role": "owner"}
        ).status_code
        == 403
    )
    assert (
        client.put(
            member_url, headers=headers(owner), json={"role": "editor"}
        ).status_code
        == 200
    )
    assert (
        client.post(PREFIX + "/products", headers=viewer_auth, json=payload).status_code
        == 201
    )
    assert client.delete(member_url, headers=headers(owner)).status_code == 200
    assert client.get(PREFIX + "/products", headers=viewer_auth).status_code == 403
    assert client.get(PREFIX + "/products", headers=owner_auth).status_code == 200
    assert client.get(PREFIX + "/products", headers=headers(owner)).status_code == 403
    assert (
        client.get(
            PREFIX + "/products",
            headers=headers(owner, **{"X-Fpmeasure-Workspace": "legacy"}),
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "override",
    [
        {"Origin": "https://evil.example.test"},
        {"Origin": "null"},
        {"Origin": ""},
        {"X-Fpmeasure-CSRF": "wrong"},
        {"X-Fpmeasure-CSRF": ""},
    ],
)
def test_unsafe_operations_require_application_origin_and_session_csrf(
    app_client, override
):
    client, _, provider = app_client
    session = signed_login(client, provider)
    response = client.post(
        PREFIX + "/workspaces",
        headers=headers(session, **override),
        json={"name": "Denied"},
    )
    assert response.status_code == 403, response.text
    assert client.get(PREFIX + "/workspaces", headers=headers(session)).json() == []


def test_invalid_account_payloads_are_rejected_and_owner_cannot_be_removed(app_client):
    client, _, provider = app_client
    session = signed_login(client, provider)
    for payload in ({"name": "Name", "id": "legacy"}, {"name": 123}, []):
        assert (
            client.post(
                PREFIX + "/workspaces", headers=headers(session), json=payload
            ).status_code
            == 400
        )
    ws = new_workspace(client, session)
    account = client.get(PREFIX + "/me", headers=headers(session)).json()["account"]
    member_url = PREFIX + f"/workspaces/{ws['id']}/members/{account['id']}"
    assert client.delete(member_url, headers=headers(session)).status_code == 400
    assert (
        client.put(
            member_url, headers=headers(session), json={"role": "viewer"}
        ).status_code
        == 400
    )
    assert client.get(
        PREFIX + f"/workspaces/{ws['id']}/members", headers=headers(session)
    ).json() == [{"account_id": account["id"], "role": "owner"}]


def test_logout_and_expiry_deny_existing_session_and_legacy_access_still_works(
    app_client,
):
    client, browser, provider = app_client
    session = signed_login(client, provider)
    assert (
        client.post(PREFIX + "/logout", headers=headers(session), json={}).status_code
        == 200
    )
    assert client.get(PREFIX + "/me", headers=headers(session)).status_code == 401
    session = signed_login(client, provider)
    browser.accounts.clock = lambda: session["expires_at"]
    assert client.get(PREFIX + "/me", headers=headers(session)).status_code == 401
    assert (
        client.get(
            "/v1/products", headers={"Authorization": "Bearer legacy-secret"}
        ).status_code
        == 200
    )
    # Browser sessions and the application key are not measurement bearer grants.
    assert client.get("/v1/products", headers=headers(session)).status_code == 401
    assert client.post("/mcp", headers=headers(session), json={}).status_code == 401


def test_internal_routes_require_explicit_configuration(tmp_path):
    service = Service(tmp_path / "legacy.sqlite", "https://api.example.test")
    with TestClient(
        create_app(service, {"legacy-secret": "legacy"}), base_url=service.public_url
    ) as client:
        assert (
            client.post(PREFIX + "/login/start", headers=headers(), json={}).status_code
            == 404
        )
    with service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='accounts'"
            ).fetchone()
            is None
        )


def test_head_requests_cannot_bypass_write_permissions_or_csrf(app_client):
    client, browser, provider = app_client
    owner = signed_login(client, provider, "owner")
    viewer = signed_login(client, provider, "viewer")
    ws = new_workspace(client, owner)
    viewer_id = client.get(PREFIX + "/me", headers=headers(viewer)).json()["account"][
        "id"
    ]
    client.put(
        PREFIX + f"/workspaces/{ws['id']}/members/{viewer_id}",
        headers=headers(owner),
        json={"role": "viewer"},
    )
    product = browser.accounts.service.create_product(
        ws["id"], "existing", "Existing", android_package="com.example.existing"
    )
    auth = headers(
        viewer,
        **{"X-Fpmeasure-Workspace": ws["id"], "Origin": "", "X-Fpmeasure-CSRF": ""},
    )
    for path, body in [
        (
            "/products",
            {
                "slug": "forbidden",
                "name": "Forbidden",
                "android_package": "com.example.forbidden",
            },
        ),
        (
            f"/products/{product['id']}/links",
            {"name": "Forbidden", "channel": "google", "country": "PL", "ad": "bad"},
        ),
        ("/workspaces", {"name": "Forged workspace"}),
    ]:
        response = client.request("HEAD", PREFIX + path, headers=auth, json=body)
        assert response.status_code == 200, path
    assert len(browser.accounts.service.list_products(ws["id"])) == 1
    assert browser.accounts.service.list_links(ws["id"], product["id"]) == []
    assert len(browser.accounts.list_workspaces(viewer_id)) == 1


def test_runtime_browser_configuration_is_explicit_and_validated_before_schema_change(
    tmp_path,
):
    service = Service(tmp_path / "configured.sqlite", "https://api.example.test")
    config = {
        "issuer": "https://identity.example.test",
        "client_id": "fixture-client",
        "client_secret": "fixture-client-secret",
        "app_origin": APP_ORIGIN,
        "application_key": APP_KEY,
    }
    for invalid in (
        config | {"application_key": "short"},
        config | {"app_origin": "http://untrusted.example.test"},
        config | {"unexpected": True},
    ):
        with pytest.raises(ValueError):
            BrowserAPI.from_config(service, invalid)
        with service.db() as db:
            assert (
                db.execute(
                    "SELECT name FROM sqlite_master WHERE name='accounts'"
                ).fetchone()
                is None
            )
    browser = BrowserAPI.from_config(service, config)
    assert browser.login.config.callback_url == APP_ORIGIN + "/auth/callback"
    with TestClient(
        create_app(service, {"legacy-secret": "legacy"}, browser=browser),
        base_url=service.public_url,
    ) as client:
        assert client.get(PREFIX + "/me", headers=headers()).status_code == 401
