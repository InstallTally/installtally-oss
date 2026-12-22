"""Current owner consent controls a separate durable background workflow."""

from types import SimpleNamespace

import pytest
from test_provider_setup_api import mcp, value

from fpmeasure.oauth_grants import READ
from fpmeasure.setup_automation import SetupAutomation, SetupRuntime

pytest_plugins = ["test_provider_setup_api"]


def test_oauth_owner_configures_background_once_then_access_token_can_expire(api):
    store = SetupAutomation(api["setups"])
    token = api["token"]()
    intent = value(
        mcp(
            api,
            token.access_token,
            "begin_provider_setup",
            product_id=api["product"],
            provider="app_store",
        )
    )
    args = {
        "setup_id": intent["id"],
        "enabled": True,
        "expected_revision": intent["revision"],
        "acknowledge_background_setup": True,
    }
    denied = mcp(
        api,
        token.access_token,
        "set_provider_setup_background",
        **(args | {"acknowledge_background_setup": False}),
    )
    assert denied.json()["result"]["isError"]
    for raw in [
        "fixture-legacy-key",
        api["token"](api["editor"]).access_token,
        api["token"](scopes=(READ,)).access_token,
    ]:
        assert mcp(api, raw, "set_provider_setup_background", **args).json()["result"][
            "isError"
        ]
    enabled = value(
        mcp(api, token.access_token, "set_provider_setup_background", **args)
    )
    assert enabled["state"] == "waiting_for_credentials"
    ticket = api["setups"].handoff(api["owner"], api["ws"], intent["id"])
    api["setups"].accept_handoff(
        ticket["token"], {"private_key": "PRIVATE_TEST_SERVER_READER"}
    )
    now = api["grants"].clock()
    api["grants"].clock = lambda: now + api["grants"].ACCESS_LIFETIME + 1
    assert api["grants"].load_access(token.access_token) is None

    async def advance(actor, workspace, setup_id, *, authorization, bucket):
        with api["setups"].service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            authorization(db, actor, workspace)
        return {"state": "waiting_for_report_definition"}

    runtime = SetupRuntime(
        store, SimpleNamespace(setups=api["setups"], advance=advance)
    )
    assert runtime.step()["state"] == "waiting_for_report_definition"
    with api["setups"].service.db() as db:
        data = str(
            [dict(r) for r in db.execute("SELECT * FROM provider_setup_automation")]
        )
    assert token.access_token not in data and token.refresh_token not in data


def test_private_owner_api_observes_and_disables_same_background_consent(api):
    SetupAutomation(api["setups"])
    base = f"/internal/app/products/{api['product']}/provider-setups"
    started = (
        api["client"]
        .post(base, headers=api["headers"], json={"provider": "app_store"})
        .json()
    )
    path = base + "/" + started["id"]
    data = {
        "enabled": True,
        "expected_revision": started["revision"],
        "acknowledge_background_setup": True,
    }
    response = api["client"].post(
        path + "/background", headers=api["headers"], json=data
    )
    assert response.status_code == 200, response.text
    assert (
        api["client"]
        .get(path, headers=api["headers"])
        .json()["background_setup"]["enabled"]
        is True
    )
    bad = dict(api["headers"])
    bad["X-Fpmeasure-CSRF"] = "wrong"
    assert (
        api["client"].post(path + "/background", headers=bad, json=data).status_code
        == 403
    )
    paused = api["client"].post(
        path + "/background",
        headers=api["headers"],
        json=data | {"enabled": False, "acknowledge_background_setup": False},
    )
    assert paused.status_code == 200 and paused.json()["state"] == "paused"


def test_private_status_list_is_owner_scoped_read_only_and_never_returns_readers(api):
    store = SetupAutomation(api["setups"])
    base = f"/internal/app/products/{api['product']}/provider-setups"
    before = api["client"].get(base, headers=api["headers"])
    assert before.status_code == 200 and before.json()["setups"] == []
    intent = api["setups"].start(api["owner"], api["ws"], api["product"], "app_store")
    store.configure(
        api["owner"],
        api["ws"],
        intent["id"],
        enabled=True,
        expected_revision=intent["revision"],
        acknowledge_background_setup=True,
    )
    listed = api["client"].get(base, headers=api["headers"])
    assert listed.status_code == 200
    assert (
        listed.json()["setups"][0]["background_setup"]["state"]
        == "waiting_for_credentials"
    )
    assert "ciphertext" not in listed.text and "actor_id" not in listed.text


def test_opt_in_worker_is_owned_by_server_lifespan_and_reuses_existing_encryption(
    world, monkeypatch
):
    import base64

    from starlette.testclient import TestClient

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.play_connections import PlayConnectionConfig
    from fpmeasure.server import create_app

    setups = world[0]
    config = {
        "issuer": "https://id.example.test",
        "client_id": "fixture",
        "client_secret": "fixture-secret",
        "app_origin": "https://app.example.test",
        "application_key": "fixture-application-key-at-least-32-characters",
        "private_mcp_setup": True,
        "background_provider_setup": True,
        "oauth": {
            "clients": [
                {
                    "client_id": "fixture",
                    "client_name": "Fixture",
                    "redirect_uris": ["https://client.example.test/callback"],
                }
            ],
            "cimd": False,
        },
    }
    play = PlayConnectionConfig.from_config(
        {
            "encryption": {
                "active_key": "active",
                "keys": {"active": base64.urlsafe_b64encode(b"x" * 32).decode()},
            }
        }
    )
    browser = BrowserAPI.from_config(setups.service, config, play_config=play)
    calls = []
    monkeypatch.setattr(
        SetupRuntime, "start", lambda item: calls.append(("start", item))
    )
    monkeypatch.setattr(
        SetupRuntime, "stop", lambda item: calls.append(("stop", item)) or True
    )
    with TestClient(
        create_app(setups.service, {}, browser=browser),
        base_url=setups.service.public_url,
    ) as client:
        assert client.get("/health").status_code == 200
        assert calls[0][0] == "start"
        assert calls[0][1].automation.setups is browser.provider_setups
        assert browser.provider_setups.keys is play.keys
    assert calls[-1][0] == "stop"
    assert calls[0][1] is calls[-1][1]
    with pytest.raises(ValueError):
        BrowserAPI.from_config(
            setups.service, config | {"private_mcp_setup": False}, play_config=play
        )
