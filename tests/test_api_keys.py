"""Workspace API keys: created by an owner, shown once, limited and revocable."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from test_account_api import (  # noqa: F401 - app_client is a fixture
    APP_KEY,
    PREFIX,
    app_client,
    headers,
    new_workspace,
    signed_login,
)

from fpmeasure.accounts import AccountError, Accounts, PermissionDenied
from fpmeasure.api_keys import ApiKeys
from fpmeasure.service import Service

PRODUCT = {"slug": "orbit", "name": "Orbit", "android_package": "com.example.orbit"}


def bearer(key):
    return {"Authorization": "Bearer " + key}


def setup(client, provider, subject="owner"):
    session = signed_login(client, provider, subject)
    return session, new_workspace(client, session)["id"]


def create(client, session, workspace, name="Nightly export", access="read", request_id=None):
    return client.post(
        PREFIX + f"/workspaces/{workspace}/api-keys",
        headers=headers(session),
        json={"name": name, "access": access, "request_id": str(uuid4()) if request_id is None else request_id},
    )


def test_owner_creates_a_key_that_works_on_the_rest_api(app_client):
    client, browser, provider = app_client
    session, workspace = setup(client, provider)
    response = create(client, session, workspace, access="write")
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["key"].startswith("itk_")
    assert created["name"] == "Nightly export"
    assert created["access"] == "write"
    assert client.post(
        "/v1/products", headers=bearer(created["key"]), json=PRODUCT
    ).status_code == 201
    products = client.get("/v1/products", headers=bearer(created["key"])).json()
    assert [p["slug"] for p in products] == ["orbit"]


def test_key_is_shown_once_and_stored_only_as_a_hash(app_client):
    client, browser, provider = app_client
    session, workspace = setup(client, provider)
    created = create(client, session, workspace).json()
    listed = client.get(
        PREFIX + f"/workspaces/{workspace}/api-keys", headers=headers(session)
    )
    assert listed.status_code == 200
    assert created["key"] not in listed.text
    [row] = listed.json()
    assert "key" not in row and "key_hash" not in row
    assert row["hint"] == created["key"][-4:]
    assert row["status"] == "active"
    with browser.accounts.service.db() as db:
        dump = "\n".join(db.iterdump())
    assert created["key"] not in dump
    assert created["key"].removeprefix("itk_") not in dump


def test_read_key_cannot_change_anything(app_client):
    client, _, provider = app_client
    session, workspace = setup(client, provider)
    key = create(client, session, workspace, access="read").json()["key"]
    assert client.get("/v1/products", headers=bearer(key)).status_code == 200
    refused = client.post("/v1/products", headers=bearer(key), json=PRODUCT)
    assert refused.status_code == 403
    assert "read" in refused.json()["error"].lower()
    assert client.get("/v1/products", headers=bearer(key)).json() == []


def test_read_key_is_refused_for_every_method_that_writes(app_client):
    client, _, provider = app_client
    session, workspace = setup(client, provider)
    writer = create(client, session, workspace, access="write").json()["key"]
    reader = create(client, session, workspace, access="read").json()["key"]
    product = client.post("/v1/products", headers=bearer(writer), json=PRODUCT).json()
    url = f"/v1/products/{product['id']}"
    for method, path in (
        ("DELETE", url),
        ("PUT", url + "/apple-provider-token"),
        ("PATCH", url),
        ("POST", url + "/links"),
    ):
        refused = client.request(method, path, headers=bearer(reader), json={})
        assert refused.status_code == 403, (method, path)
    assert len(client.get("/v1/products", headers=bearer(reader)).json()) == 1


def test_sending_the_create_form_twice_makes_one_key(app_client):
    client, _, provider = app_client
    session, workspace = setup(client, provider)
    request_id = str(uuid4())
    assert create(client, session, workspace, request_id=request_id).status_code == 201
    again = create(client, session, workspace, request_id=request_id)
    assert again.status_code == 400
    assert "already created" in again.json()["error"]
    listed = client.get(
        PREFIX + f"/workspaces/{workspace}/api-keys", headers=headers(session)
    ).json()
    assert len(listed) == 1
    assert create(client, session, workspace, request_id="").status_code == 400


@pytest.mark.parametrize(
    "change, expected", [("revoke", 401), ("remove", 401), ("demote", 403)]
)
def test_access_lost_while_the_body_is_arriving_stops_the_write(app_client, change, expected):
    client, browser, _ = app_client
    accounts, keys = browser.accounts, browser.api_keys
    owner, member = (
        accounts._account_for_verified_identity("https://issuer.example", s)["id"] for s in "om"
    )
    workspace = accounts.create_workspace(owner, "Orbit")["id"]
    accounts.set_member(owner, workspace, member, "owner")
    created = keys.create(member, workspace, "Import", "write")
    body, sent, parts = json.dumps(PRODUCT).encode(), [], []

    async def receive():
        parts.append(1)
        if len(parts) == 1:
            return {"type": "http.request", "body": body[:5], "more_body": True}
        if change == "revoke":
            keys.revoke(owner, workspace, created["id"])
        elif change == "remove":
            accounts.remove_member(owner, workspace, member)
        else:
            accounts.set_member(owner, workspace, member, "viewer")
        return {"type": "http.request", "body": body[5:], "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(client.app({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "https", "path": "/v1/products",
        "raw_path": b"/v1/products", "query_string": b"", "root_path": "",
        "headers": [(b"host", client.base_url.host.encode()),
                    (b"authorization", b"Bearer " + created["key"].encode()),
                    (b"content-type", b"application/json")],
        "client": ("192.0.2.1", 1), "server": (client.base_url.host, 443),
    }, receive, send))
    assert sent[0]["status"] == expected
    assert accounts.service.list_products(workspace) == []


def test_key_reaches_only_its_own_workspace_and_cannot_access_browser_api(app_client):
    client, _, provider = app_client
    first, first_workspace = setup(client, provider, "first")
    second, second_workspace = setup(client, provider, "second")
    one = create(client, first, first_workspace, access="write").json()["key"]
    two = create(client, second, second_workspace, access="write").json()["key"]
    product = client.post("/v1/products", headers=bearer(one), json=PRODUCT).json()
    assert client.get("/v1/products", headers=bearer(two)).json() == []
    assert client.get(
        f"/v1/products/{product['id']}", headers=bearer(two)
    ).status_code in (400, 404)
    assert client.post("/mcp", headers=bearer("invalid"), json={}).status_code == 401
    assert client.get(PREFIX + "/me", headers=bearer(one)).status_code == 401


def test_revoked_key_stops_working_at_once(app_client):
    client, _, provider = app_client
    session, workspace = setup(client, provider)
    created = create(client, session, workspace).json()
    url = PREFIX + f"/workspaces/{workspace}/api-keys/{created['id']}"
    assert client.delete(url, headers=headers(session)).status_code == 200
    assert client.get("/v1/products", headers=bearer(created["key"])).status_code == 401
    [row] = client.get(
        PREFIX + f"/workspaces/{workspace}/api-keys", headers=headers(session)
    ).json()
    assert row["status"] == "revoked"


def test_only_an_owner_manages_keys(app_client):
    client, _, provider = app_client
    owner, workspace = setup(client, provider, "owner")
    editor = signed_login(client, provider, "editor")
    editor_id = client.get(PREFIX + "/me", headers=headers(editor)).json()["account"]["id"]
    client.put(
        PREFIX + f"/workspaces/{workspace}/members/{editor_id}",
        headers=headers(owner),
        json={"role": "editor"},
    )
    created = create(client, owner, workspace).json()
    url = PREFIX + f"/workspaces/{workspace}/api-keys"
    assert create(client, editor, workspace).status_code == 403
    assert client.get(url, headers=headers(editor)).status_code == 403
    assert client.delete(f"{url}/{created['id']}", headers=headers(editor)).status_code == 403
    assert client.get("/v1/products", headers=bearer(created["key"])).status_code == 200


def test_invalid_input_is_refused(app_client):
    client, _, provider = app_client
    session, workspace = setup(client, provider)
    for name, access in (("", "read"), ("x" * 81, "read"), ("line\nbreak", "read"), ("ok", "admin")):
        assert create(client, session, workspace, name, access).status_code == 400
    missing_csrf = {"Authorization": "App " + APP_KEY, "Origin": "https://app.example.test",
                    "X-Fpmeasure-Session": session["token"]}
    assert client.post(
        PREFIX + f"/workspaces/{workspace}/api-keys",
        headers=missing_csrf, json={"name": "ok", "access": "read", "request_id": str(uuid4())},
    ).status_code == 403


@pytest.mark.parametrize("candidate", ["", "itk_", "itk_" + "a" * 42, "itk_" + "é" * 43, "itk_" + "a" * 43, "x" * 5000])
def test_unknown_keys_are_refused(app_client, candidate):
    client, _, _ = app_client
    raw = ("Bearer " + candidate).encode("latin1")
    assert client.get("/v1/products", headers={"Authorization": raw}).status_code == 401


class Clock:
    now = 1_800_000_000

    def __call__(self):
        return self.now


@pytest.fixture
def store(tmp_path):
    clock = Clock()
    accounts = Accounts(Service(tmp_path / "keys.sqlite", "https://api.example.test"), clock=clock)
    owner, other = (
        accounts._account_for_verified_identity("https://issuer.example", s)["id"] for s in ("a", "b")
    )
    workspace = accounts.create_workspace(owner, "Orbit")["id"]
    return accounts, ApiKeys(accounts, clock=clock), clock, owner, other, workspace


def test_key_expires(store):
    _, keys, clock, owner, _, workspace = store
    created = keys.create(owner, workspace, "Export", "read")
    assert created["expires_at"] == clock.now + ApiKeys.LIFETIME
    assert keys.load(created["key"])["workspace_id"] == workspace
    clock.now = created["expires_at"]
    assert keys.load(created["key"]) is None
    assert keys.list(owner, workspace)[0]["status"] == "expired"


def test_key_follows_the_role_of_the_person_who_created_it(store):
    accounts, keys, _, owner, other, workspace = store
    accounts.set_member(owner, workspace, other, "owner")
    key = keys.create(other, workspace, "Export", "write")["key"]
    assert keys.load(key)["access"] == "write"
    accounts.set_member(owner, workspace, other, "viewer")
    assert keys.load(key)["access"] == "read"
    accounts.remove_member(owner, workspace, other)
    assert keys.load(key) is None
    # A person who returns does not bring an old key back to life.
    accounts.set_member(owner, workspace, other, "owner")
    assert keys.load(key) is None
    # The owner must not see a dead key listed as working.
    assert [row["status"] for row in keys.list(owner, workspace)] == ["revoked"]


def test_active_keys_are_limited_and_revoking_frees_a_slot(store):
    _, keys, _, owner, _, workspace = store
    created = [keys.create(owner, workspace, f"Key {i}", "read") for i in range(ApiKeys.MAX_ACTIVE)]
    with pytest.raises(AccountError, match="Revoke"):
        keys.create(owner, workspace, "One more", "read")
    keys.revoke(owner, workspace, created[0]["id"])
    keys.create(owner, workspace, "One more", "read")


def test_expired_keys_do_not_use_up_the_limit(store):
    _, keys, clock, owner, _, workspace = store
    for i in range(ApiKeys.MAX_ACTIVE):
        keys.create(owner, workspace, f"Key {i}", "read")
    clock.now += ApiKeys.LIFETIME
    keys.create(owner, workspace, "Next year", "read")


def test_parallel_requests_cannot_pass_the_limit(store):
    _, keys, _, owner, _, workspace = store

    def attempt(i):
        try:
            return keys.create(owner, workspace, f"Key {i}", "read")
        except AccountError:
            return None

    with ThreadPoolExecutor(8) as pool:
        made = [key for key in pool.map(attempt, range(24)) if key]
    assert len(made) == ApiKeys.MAX_ACTIVE


def test_an_owner_cannot_revoke_a_key_of_another_workspace(store):
    accounts, keys, _, owner, other, workspace = store
    foreign = accounts.create_workspace(other, "Other")["id"]
    created = keys.create(owner, workspace, "Export", "read")
    with pytest.raises(PermissionDenied):
        keys.revoke(other, foreign, created["id"])
    assert keys.load(created["key"])


def test_cleanup_deletes_keys_thirty_days_after_they_end(store):
    from fpmeasure.maintenance import DAY, cleanup_credentials

    accounts, keys, clock, owner, _, workspace = store
    revoked = keys.create(owner, workspace, "Old script", "read")
    active = keys.create(owner, workspace, "Export", "read")
    keys.revoke(owner, workspace, revoked["id"])

    def clean():
        return cleanup_credentials(accounts.service.db_path, apply=True, now=clock.now)["counts"]["api_keys"]

    clock.now += 30 * DAY - 1
    assert clean() == 0
    clock.now += 1
    assert clean() == 1
    assert [row["id"] for row in keys.list(owner, workspace)] == [active["id"]]
    clock.now = active["expires_at"] + 30 * DAY
    assert clean() == 1
    assert keys.list(owner, workspace) == []


def test_restored_backup_does_not_bring_revoked_keys_back(store, tmp_path):
    import sqlite3

    from fpmeasure.recovery_auth import invalidate_restored_auth

    accounts, keys, clock, owner, other, workspace = store
    accounts.set_member(owner, workspace, other, "owner")
    leaked = keys.create(owner, workspace, "Leaked", "write")
    departed = keys.create(other, workspace, "Departed", "write")
    backup = tmp_path / "backup.sqlite"
    with accounts.service.db() as source, sqlite3.connect(backup) as target:
        source.backup(target)
    keys.revoke(owner, workspace, leaked["id"])
    accounts.remove_member(owner, workspace, other)

    result = invalidate_restored_auth(backup, apply=True, quarantined=True, now=clock.now)
    assert result["counts"]["api_keys"] == 2
    restored = ApiKeys(Accounts(Service(backup, "https://api.example.test"), clock=clock), clock=clock)
    assert restored.load(leaked["key"]) is None
    assert restored.load(departed["key"]) is None


def test_key_changes_are_audited_without_the_secret(store):
    accounts, keys, _, owner, other, workspace = store
    created = keys.create(owner, workspace, "Export", "read")
    with pytest.raises(PermissionDenied):
        keys.revoke(other, workspace, created["id"])
    keys.revoke(owner, workspace, created["id"])
    keys.revoke(owner, workspace, created["id"])
    with accounts.service.db() as db:
        rows = db.execute(
            "SELECT subject_id, operation FROM account_audit WHERE operation LIKE 'api_key.%' ORDER BY id"
        ).fetchall()
    assert [tuple(r) for r in rows] == [
        (created["id"], "api_key.created"), (created["id"], "api_key.revoked")]


def test_keys_do_not_work_on_the_legacy_host(tmp_path):
    import httpx2
    from starlette.testclient import TestClient
    from test_oidc import Provider

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.oidc import OidcConfig, OidcLogin
    from fpmeasure.server import create_app

    service = Service(tmp_path / "legacy.sqlite", "https://api.example.test")
    accounts, provider = Accounts(service), Provider()
    login = OidcLogin(
        accounts,
        OidcConfig(issuer=provider.issuer, client_id="fixture-client",
                   client_secret="fixture-client-secret", app_origin="https://app.example.test"),
        transport=httpx2.MockTransport(provider.request),
    )
    browser = BrowserAPI(login, APP_KEY)
    owner = accounts._account_for_verified_identity("https://issuer.example", "a")["id"]
    workspace = accounts.create_workspace(owner, "Orbit")["id"]
    key = browser.api_keys.create(owner, workspace, "Export", "read")["key"]
    app = create_app(service, {"legacy-secret": "legacy"}, browser=browser,
                     public_host_aliases=("old.example.test",))
    with TestClient(app, base_url=service.public_url) as client:
        assert client.get("/v1/products", headers=bearer(key)).status_code == 200
        legacy = bearer(key) | {"Host": "old.example.test"}
        assert client.get("/v1/products", headers=legacy).status_code == 401


def test_the_contract_documents_the_read_only_refusal():
    from fpmeasure.public_contracts import build_openapi

    for path, operations in build_openapi()["paths"].items():
        for method, operation in operations.items():
            private_write = operation["security"] and method != "get"
            assert ("403" in operation["responses"]) == bool(private_write), (method, path)
