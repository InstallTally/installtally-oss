"""Private Paperclip deployments use DCR + PKCE or a workspace API key."""

import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient
from test_account_api import app_client, headers, PREFIX
from test_api_keys import bearer, create, setup, PRODUCT
from test_mcp_authorization import call
from test_oauth import ORIGIN, READ, WRITE, authorize, exchange
from test_oauth_configuration import configuration

from fpmeasure.browser_api import BrowserAPI
from fpmeasure.server import create_app
from fpmeasure.service import Service

CALLBACK = "https://private.example.test/api/tools/oauth/callback"
REGISTRATION = {
    "client_name": "Paperclip private-example-test",
    "redirect_uris": [CALLBACK],
    "grant_types": ["authorization_code", "refresh_token"],
    "response_types": ["code"],
    "application_type": "web",
    "token_endpoint_auth_method": "none",
}


def runtime(service):
    return BrowserAPI.from_config(service, configuration() | {"oauth": {"paperclip_dcr": True}})


@pytest.fixture
def registered(tmp_path):
    service = Service(tmp_path / "test.sqlite", ORIGIN)
    browser = runtime(service)
    with TestClient(create_app(service, {}, browser=browser), base_url=ORIGIN) as client:
        yield client, browser, service


def test_private_callback_and_restart(registered):
    client, browser, service = registered
    assert client.get("/.well-known/oauth-authorization-server").json()["registration_endpoint"] == ORIGIN + "/register"
    response = client.post("/register", json=REGISTRATION)
    assert response.status_code == 201
    assert "no-store" in response.headers["cache-control"]
    data = response.json()
    assert "client_secret" not in data and data["redirect_uris"] == [CALLBACK]
    client_id = data["client_id"]
    assert client.post("/register", json=REGISTRATION).json()["client_id"] == client_id
    oauth = runtime(service).oauth
    info = asyncio.run(oauth.get_client(client_id))
    assert "private.example.test" in info.client_name
    assert "unverified" in info.client_name.lower()
    flow = dict(client=client)
    params = dict(client_id=client_id, redirect_uri=CALLBACK, scope=f"{READ} {WRITE}")
    bad = authorize(flow, **(params | {"redirect_uri": CALLBACK + "/other"}))
    assert bad.status_code == 400 and "location" not in bad.headers
    start = authorize(flow, **params)
    assert start.status_code == 302
    handle = parse_qs(urlsplit(start.headers["location"]).query)["request"][0]
    account = browser.accounts._account_for_verified_identity("https://id.example.test", "tester")["id"]
    workspace = browser.accounts.create_workspace(account, "Sample")["id"]
    binding = "a" * 43
    oauth.bind_request(handle, binding, account, client=info)
    redirect = oauth.approve(handle, binding, account, workspace, [READ], client=info)
    assert redirect.startswith(CALLBACK + "?")
    code = parse_qs(urlsplit(redirect).query)["code"][0]
    result = exchange(flow, code, client_id=client_id, redirect_uri=CALLBACK)
    assert result.status_code == 200 and result.json()["scope"] == READ


@pytest.mark.parametrize("changes", [
    {"redirect_uris": ["http://localhost:3100/api/tools/oauth/callback"], "application_type": "native"},
    {"redirect_uris": ["http://127.0.0.1:3100/api/tools/oauth/callback"], "application_type": "native"},
])
def test_native_registration(registered, changes):
    assert registered[0].post("/register", json=REGISTRATION | changes).status_code == 201


@pytest.mark.parametrize("changes", [
    {"redirect_uris": [CALLBACK, CALLBACK]}, {"redirect_uris": [CALLBACK + "?next=evil"]},
    {"redirect_uris": ["http://private.example.test/api/tools/oauth/callback"]},
    {"redirect_uris": ["https://user@private.example.test/api/tools/oauth/callback"]},
    {"redirect_uris": ["https://private.example.test/other"]},
    {"token_endpoint_auth_method": "client_secret_basic"}, {"scope": "admin"},
    {"client_id": "trusted"}, {"grant_types": ["client_credentials"]},
    {"response_types": ["token"]}, {"redirect_uris": [123]}, {"application_type": "native"},
])
def test_invalid_registration(registered, changes):
    response = registered[0].post("/register", json=REGISTRATION | changes)
    assert response.status_code == 400 and "location" not in response.headers


def test_registration_rejects_ambiguous_metadata_and_limits_requests(registered):
    client = registered[0]
    duplicate = '{"redirect_uris":["https://other.example/"],' + json.dumps(REGISTRATION)[1:]
    response = client.post("/register", content=duplicate, headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    for _ in range(19):
        assert client.post("/register", json=REGISTRATION).status_code == 201
    assert client.post("/register", json=REGISTRATION).status_code == 429


def test_key_tool_scope_and_revocation(app_client):
    client, _, provider = app_client
    user, workspace = setup(client, provider)
    other, foreign = setup(client, provider, "foreign")
    read = create(client, user, workspace).json()
    write = create(client, user, workspace, access="write").json()["key"]
    outside = create(client, other, foreign, access="write").json()["key"]
    product = client.post("/v1/products", headers=bearer(write), json=PRODUCT).json()["id"]

    def rpc(key, name, args):
        response = call({"client": client}, key, name, args)
        assert response.status_code == 200
        return response.json()["result"]

    args = dict(product_id=product, name="Test", country="PL", channel="meta", ad="A", test_mode=True)
    assert not rpc(read["key"], "get_report", {"product_id": product})["isError"]
    assert rpc(outside, "get_report", {"product_id": product})["isError"]
    assert rpc(read["key"], "create_link", args)["isError"]
    assert rpc(write, "archive_product", {"product_id": product})["isError"]
    assert not rpc(write, "create_link", args)["isError"]
    for key in [read["key"], write]:
        reply = client.post("/mcp", headers=bearer(key) | {"Accept": "application/json, text/event-stream"},
                            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in reply.json()["result"]["tools"]}
        assert names == {"list_workspaces", "list_products", "get_product", "get_integration",
                         "get_report", "list_links"} | ({"create_link"} if key == write else set())
    assert client.delete(PREFIX + f"/workspaces/{workspace}/api-keys/{read['id']}", headers=headers(user)).status_code == 200
    assert call({"client": client}, read["key"], "list_links", {}).status_code == 401
