"""OAuth owners manage intents; only private owner sessions receive tickets."""

import base64
import hashlib
import json

import pytest
from starlette.testclient import TestClient

from fpmeasure.browser_api import BrowserAPI
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.server import create_app
from fpmeasure.play_connections import PlayConnectionConfig

KEY = "fixture-private-application-key-32-characters"
ORIGIN = "https://app.example.test"
pytest_plugins = ["test_provider_setups"]


def test_runtime_can_opt_in_to_private_mcp_setup_using_existing_provider_encryption(world):
    import base64
    setups = world[0]
    config = dict(issuer="https://id.example.test", client_id="test", client_secret="test",
                  app_origin=ORIGIN, application_key=KEY, private_mcp_setup=True,
                  oauth={"clients": [{"client_id": "test", "client_name": "Test",
                                      "redirect_uris": ["https://client.example.test/callback"]}], "cimd": False})
    play = PlayConnectionConfig.from_config({"encryption": {"active_key": "active",
        "keys": {"active": base64.urlsafe_b64encode(b"x" * 32).decode()}}})
    browser = BrowserAPI.from_config(setups.service, config, play_config=play)
    assert browser.provider_setups is not None
    assert browser.provider_setups.accounts is browser.accounts
    assert browser.provider_setups.keys.active_key == "active"


@pytest.fixture
def api(world):
    setups, accounts, owner, ws, product, _ = world
    editor = accounts._account_for_verified_identity(
        "https://id.example.test", "editor"
    )["id"]
    accounts.set_member(owner, ws, editor, "editor")
    grants = OAuthGrants(accounts, setups.service.public_url + "/mcp")
    browser = BrowserAPI(
        OidcLogin(
            accounts,
            OidcConfig(
                issuer="https://id.example.test",
                client_id="test",
                client_secret="test",
                app_origin=ORIGIN,
            ),
        ),
        KEY,
        provider_setups=setups,
    )
    session = accounts._start_session(owner)
    headers = {
        "Authorization": "App " + KEY,
        "Origin": ORIGIN,
        "X-Fpmeasure-Session": session.token,
        "X-Fpmeasure-CSRF": session.csrf_token,
        "X-Fpmeasure-Workspace": ws,
    }

    def token(actor=owner, scopes=(READ, WRITE)):
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(b"x" * 43).digest())
            .rstrip(b"=")
            .decode()
        )
        code = grants.issue_code(
            actor,
            ws,
            "test",
            "https://client.example.test/callback",
            challenge,
            list(scopes),
        )
        return grants.exchange_code("test", code.code)

    with TestClient(
        create_app(
            setups.service,
            {"fixture-legacy-key": ws},
            browser=browser,
            oauth_grants=grants,
        ),
        base_url=setups.service.public_url,
    ) as client:
        yield dict(
            client=client,
            setups=setups,
            accounts=accounts,
            owner=owner,
            editor=editor,
            ws=ws,
            product=product,
            headers=headers,
            token=token,
            grants=grants,
        )


def mcp(api, token, name, **arguments):
    return api["client"].post(
        "/mcp",
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments,
            },
        },
    )


def value(response):
    return json.loads(response.json()["result"]["content"][0]["text"])


def test_oauth_setup_is_repeatable_without_returning_an_upload_capability(api):
    token = api["token"]()
    args = dict(product_id=api["product"], provider="app_store")
    first = mcp(api, token.access_token, "begin_provider_setup", **args)
    assert first.status_code == 200 and not first.json()["result"].get("isError"), (
        first.text
    )
    setup = value(first)
    assert setup["state"] == "needs_provider_login"
    assert "token" not in first.text and "private_key" not in first.text
    second = mcp(api, token.access_token, "begin_provider_setup", **args)
    assert value(second)["id"] == setup["id"]
    read = mcp(api, token.access_token, "get_provider_setup", setup_id=setup["id"])
    assert value(read) == setup
    cancelled = mcp(
        api,
        token.access_token,
        "cancel_provider_setup",
        setup_id=setup["id"],
        expected_revision=setup["revision"],
    )
    assert value(cancelled)["state"] == "cancelled"


def test_legacy_editor_read_only_and_revoked_oauth_cannot_begin_setup(api):
    for raw in [
        "fixture-legacy-key",
        api["token"](api["editor"]).access_token,
        api["token"](scopes=(READ,)).access_token,
    ]:
        response = mcp(
            api,
            raw,
            "begin_provider_setup",
            product_id=api["product"],
            provider="app_store",
        )
        assert response.status_code == 200 and response.json()["result"]["isError"]
    token = api["token"]()
    access = api["grants"].load_access(token.access_token)
    api["grants"].revoke_grant(api["owner"], access.grant_id)
    assert (
        mcp(
            api,
            token.access_token,
            "begin_provider_setup",
            product_id=api["product"],
            provider="app_store",
        ).status_code
        == 401
    )
    with api["setups"].service.db() as db:
        assert db.execute("SELECT count(*) FROM provider_setups").fetchone()[0] == 0


def test_private_owner_upload_requires_acknowledgement_and_never_echoes_keys(api):
    client, headers = api["client"], api["headers"]
    base = f"/internal/app/products/{api['product']}/provider-setups"
    started = client.post(base, headers=headers, json={"provider": "app_store"})
    assert started.status_code == 200, started.text
    path = base + "/" + started.json()["id"]
    assert (
        client.post(
            path + "/handoff",
            headers=headers,
            json={"acknowledge_provider_access": False},
        ).status_code
        == 400
    )
    ticket = client.post(
        path + "/handoff", headers=headers, json={"acknowledge_provider_access": True}
    )
    assert ticket.status_code == 200 and ticket.headers["cache-control"] == "no-store"
    response = client.put(
        path + "/credentials",
        headers=headers,
        json={
            "handoff_token": ticket.json()["token"],
            "credentials": {"private_key": "PRIVATE_FIXTURE"},
        },
    )
    assert response.status_code == 200 and response.json()["credential_saved"]
    assert "PRIVATE_FIXTURE" not in response.text
    assert (
        client.put(
            path + "/credentials",
            headers=headers,
            json={
                "handoff_token": ticket.json()["token"],
                "credentials": {"private_key": "PRIVATE_FIXTURE"},
            },
        ).status_code
        == 400
    )
    assert (
        client.post(
            path + "/handoff",
            headers=headers | {"X-Fpmeasure-CSRF": "wrong"},
            json={"acknowledge_provider_access": True},
        ).status_code
        == 403
    )
    assert (
        client.get(
            path, headers=headers | {"Authorization": "Bearer fixture-legacy-key"}
        ).status_code
        == 401
    )


def test_revocation_between_mcp_dispatch_and_the_intent_write_is_denied(
    api, monkeypatch
):
    token = api["token"]()
    access = api["grants"].load_access(token.access_token)
    original = api["setups"].start

    def revoke_before_write(*args, **kwargs):
        api["grants"].revoke_grant(api["owner"], access.grant_id)
        return original(*args, **kwargs)

    monkeypatch.setattr(api["setups"], "start", revoke_before_write)
    response = mcp(
        api,
        token.access_token,
        "begin_provider_setup",
        product_id=api["product"],
        provider="app_store",
    )
    assert response.status_code == 200 and response.json()["result"].get("isError"), (
        response.text
    )
    with api["setups"].service.db() as db:
        assert db.execute("SELECT count(*) FROM provider_setups").fetchone()[0] == 0
