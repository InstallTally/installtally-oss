"""Owner-only HTTP Apple custody/discovery using real SQLite and fixture keys."""

import json

import pytest
from starlette.testclient import TestClient
from test_app_store_connections import connect
from test_app_store_connections import state as state

from fpmeasure.browser_api import BrowserAPI
from fpmeasure.connectors.app_store_download import AppleDownloadError
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.server import create_app

KEY = "fixture-app-key-at-least-32-characters"
ORIGIN = "https://app.example.test"


def browser(s, enabled=True):
    return BrowserAPI(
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
        apple_connections=s.vault if enabled else None,
    )


@pytest.fixture
def api(state):
    state.sessions = {
        role: state.accounts._start_session(getattr(state, role))
        for role in ("owner", "editor", "viewer", "outsider")
    }
    with TestClient(
        create_app(
            state.service, {"fixture-legacy-key": state.ws}, browser=browser(state)
        ),
        base_url=state.service.public_url,
    ) as client:
        state.client = client
        yield state


def headers(s, role="owner", **changes):
    session = s.sessions[role]
    return {
        "Authorization": "App " + KEY,
        "Origin": ORIGIN,
        "X-Fpmeasure-Session": session.token,
        "X-Fpmeasure-CSRF": session.csrf_token,
        "X-Fpmeasure-Workspace": s.ws,
    } | changes


def path(s, suffix="/apple", product=None):
    return f"/internal/app/products/{product or s.product}/apple-connections{suffix}"


def payload(s, **changes):
    return (
        dict(
            credentials=s.info,
            request_id="request-1",
            report_id="report-1",
            expected_revision=0,
            acknowledge_team_key_access=True,
        )
        | changes
    )


def preview(s, **changes):
    return dict(credentials=s.info, acknowledge_team_key_access=True) | changes


def test_owner_lifecycle_and_paused_rotation_require_current_revisions(api):
    s = api
    assert (
        s.client.get("/internal/app/me", headers=headers(s)).json()["capabilities"][
            "app_store_connections"
        ]
        is True
    )
    assert s.client.get(path(s), headers=headers(s)).status_code == 404
    saved = s.client.put(path(s), headers=headers(s), json=payload(s))
    assert saved.status_code == 201, saved.text
    assert saved.json()["credential_revision"] == 1
    assert saved.json()["access_verification"] == "not_asserted" and not s.calls
    assert saved.headers["cache-control"] == "no-store"
    assert s.client.get(path(s), headers=headers(s)).json() == saved.json()
    pause = s.client.put(
        path(s, "/apple/enabled"),
        headers=headers(s),
        json=dict(enabled=False, expected_revision=1, expected_binding_revision=1),
    )
    assert pause.status_code == 200 and pause.json()["source"]["enabled"] is False
    rotated = s.client.put(
        path(s), headers=headers(s), json=payload(s, expected_revision=1)
    )
    assert rotated.status_code == 200 and rotated.json()["source"]["enabled"] is False
    assert (
        s.client.put(
            path(s, "/apple/enabled"),
            headers=headers(s),
            json=dict(enabled=True, expected_revision=1, expected_binding_revision=1),
        ).status_code
        == 400
    )
    resumed = s.client.put(
        path(s, "/apple/enabled"),
        headers=headers(s),
        json=dict(
            enabled=True,
            expected_revision=2,
            expected_binding_revision=rotated.json()["source"]["binding_revision"],
        ),
    )
    assert resumed.status_code == 200 and resumed.json()["source"]["enabled"] is True
    assert (
        s.client.request(
            "DELETE", path(s), headers=headers(s), json=dict(expected_revision=1)
        ).status_code
        == 400
    )
    disconnected = s.client.request(
        "DELETE", path(s), headers=headers(s), json=dict(expected_revision=2)
    )
    assert disconnected.status_code == 200
    assert disconnected.json()["credential_state"] == "disconnected"
    assert disconnected.json()["source"]["enabled"] is False
    for value in (
        s.info["private_key"],
        s.info["issuer_id"],
        s.info["key_id"],
        "ciphertext",
        "nonce",
        "request-1",
        "report-1",
    ):
        assert value not in saved.text + rotated.text + disconnected.text


def test_read_only_discovery_never_saves_credentials_or_creates_source(api):
    s = api
    requests = s.client.post(
        path(s, "/discover-requests"), headers=headers(s), json=preview(s)
    )
    assert requests.status_code == 200, requests.text
    assert requests.json() == {
        "requests": [
            {"request_id": "request-1", "access_type": "ONGOING", "stopped": False}
        ]
    }
    reports = s.client.post(
        path(s, "/discover-reports"),
        headers=headers(s),
        json=preview(s, request_id="request-1"),
    )
    assert reports.status_code == 200 and reports.json() == {
        "reports": [{"report_id": "report-1", "variant": "standard"}]
    }
    assert [c[0] for c in s.calls] == ["requests", "reports"]
    with s.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM app_store_credentials").fetchone()[0] == 0
        )
        assert db.execute("SELECT count(*) FROM app_store_sources").fetchone()[0] == 0
    assert s.client.get(path(s, ""), headers=headers(s)).json() == {
        "connections": [],
        "next_cursor": None,
    }


@pytest.mark.parametrize("role", ["editor", "viewer", "outsider"])
def test_all_apple_connection_operations_are_owner_only(api, role):
    s = api
    connect(s)
    for method, suffix, data in [
        ("GET", "", None),
        ("GET", "/apple", None),
        ("PUT", "/apple", payload(s, expected_revision=1)),
        ("DELETE", "/apple", dict(expected_revision=1)),
        (
            "PUT",
            "/apple/enabled",
            dict(enabled=False, expected_revision=1, expected_binding_revision=1),
        ),
        ("POST", "/discover-requests", preview(s)),
        ("POST", "/discover-reports", preview(s, request_id="request-1")),
    ]:
        response = s.client.request(
            method, path(s, suffix), headers=headers(s, role), json=data
        )
        assert response.status_code == 403, (method, suffix, response.text)
    assert not s.calls
    assert s.vault.get(s.owner, s.ws, s.product, "apple")["credential_revision"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"Authorization": "Bearer fixture-legacy-key"},
        {"X-Fpmeasure-Session": "bad"},
        {"X-Fpmeasure-CSRF": "bad"},
        {"Origin": "https://attacker.test"},
        {"X-Fpmeasure-Workspace": "other"},
    ],
)
def test_each_write_requires_app_session_workspace_origin_and_csrf(api, change):
    s = api
    for suffix, method, data in [
        ("/apple", "PUT", payload(s)),
        ("/discover-requests", "POST", preview(s)),
        ("/discover-reports", "POST", preview(s, request_id="request-1")),
        (
            "/apple/enabled",
            "PUT",
            dict(enabled=False, expected_revision=1, expected_binding_revision=1),
        ),
        ("/apple", "DELETE", dict(expected_revision=1)),
    ]:
        assert s.client.request(
            method, path(s, suffix), headers=headers(s, **change), json=data
        ).status_code in (401, 403)
    assert not s.calls


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_revision": True},
        {"credentials": {"private_key": "SECRET-MARKER"}},
        {"credentials_file": "/etc/passwd"},
        {"workspace": "foreign"},
        {"acknowledge_team_key_access": False},
        {"acknowledge_team_key_access": 1},
        {"variant": "detailed", "granularity": "YEARLY"},
        {"request_id": "https://attacker.test"},
    ],
)
def test_strict_body_never_echoes_keys_or_accepts_paths(api, changes):
    s = api
    response = s.client.put(path(s), headers=headers(s), json=payload(s, **changes))
    assert response.status_code == 400, response.text
    assert (
        "SECRET-MARKER" not in response.text
        and "BEGIN PRIVATE KEY" not in response.text
    )
    assert s.client.get(path(s), headers=headers(s)).status_code == 404


def test_missing_report_selection_and_acknowledgement_never_start_network(api):
    s = api
    for data in [
        preview(s),
        preview(s, request_id=None),
        preview(s, request_id=""),
        preview(s, request_id="request-1", acknowledge_team_key_access=False),
    ]:
        assert (
            s.client.post(
                path(s, "/discover-reports"), headers=headers(s), json=data
            ).status_code
            == 400
        )
    assert not s.calls


def test_foreign_product_and_demoted_or_revoked_session_fail(api):
    s = api
    assert (
        s.client.put(
            path(s, product=s.foreign), headers=headers(s), json=payload(s)
        ).status_code
        == 400
    )
    assert (
        s.client.post(
            path(s, "/discover-requests", product=s.foreign),
            headers=headers(s),
            json=preview(s),
        ).status_code
        == 400
    )
    # Transfer ownership so the original session remains live but no longer owns.
    s.accounts.set_member(s.owner, s.ws, s.editor, "owner")
    s.accounts.set_member(s.editor, s.ws, s.owner, "editor")
    assert (
        s.client.post(
            path(s, "/discover-requests"), headers=headers(s), json=preview(s)
        ).status_code
        == 403
    )
    s.accounts.logout(s.sessions["owner"].token)
    assert s.client.get(path(s, ""), headers=headers(s)).status_code == 401
    assert not s.calls


def test_bounded_connection_cursor_includes_disconnected_sources_not_other_products(
    api,
):
    s = api
    for name in ["a", "b", "c"]:
        connect(s, source_id=name)
    s.vault.disconnect(s.owner, s.ws, s.product, "b", expected_revision=1)
    connect(
        s,
        account_id=s.outsider,
        workspace=s.other,
        product_id=s.foreign,
        source_id="foreign",
    )
    first = s.client.get(path(s, "?limit=2"), headers=headers(s))
    assert first.status_code == 200, first.text
    assert [c["source"]["source_id"] for c in first.json()["connections"]] == ["a", "b"]
    assert first.json()["connections"][1]["credential_state"] == "disconnected"
    assert first.json()["next_cursor"] == "b"
    following = s.client.get(path(s, "?limit=2&after=b"), headers=headers(s)).json()
    assert [c["source"]["source_id"] for c in following["connections"]] == [
        "c"
    ] and following["next_cursor"] is None
    for query in [
        "?limit=0",
        "?limit=101",
        "?limit=2&limit=3",
        "?workspace=foreign",
        "?after=%2Fbad",
    ]:
        assert s.client.get(path(s, query), headers=headers(s)).status_code == 400


@pytest.mark.parametrize(
    "code,retryable",
    [("permission", False), ("transport", True), ("SECRET-MARKER", False)],
)
def test_provider_failures_have_safe_codes_and_never_echo_provider_messages(
    api, code, retryable
):
    s = api
    original = s.factory

    def factory(**kwargs):
        provider = original(**kwargs)

        async def fail(app_id):
            raise AppleDownloadError(code, retryable=retryable)

        provider.list_requests = fail
        return provider

    s.vault.downloader_factory = factory
    response = s.client.post(
        path(s, "/discover-requests"), headers=headers(s), json=preview(s)
    )
    assert response.status_code in (400, 502, 503)
    assert response.json()["error_code"] == (
        "internal" if code == "SECRET-MARKER" else code
    )
    assert "SECRET-MARKER" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_no_public_rest_mcp_credential_surface_and_head_never_mutates(api):
    s = api
    assert (
        s.client.request(
            "HEAD", path(s), headers=headers(s), json=payload(s)
        ).status_code
        == 404
    )
    public = path(s).replace("/internal/app", "/v1")
    assert s.client.put(
        public, headers={"Authorization": "Bearer fixture-legacy-key"}, json=payload(s)
    ).status_code in (404, 405)
    response = s.client.post(
        "/mcp",
        headers={
            "Authorization": "Bearer fixture-legacy-key",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    tools = response.json()["result"]["tools"]
    assert len(tools) == 36
    assert all("credentials" not in json.dumps(tool["inputSchema"]) for tool in tools)
    assert not s.calls


def test_default_browser_has_no_apple_capability_or_routes(state):
    state.sessions = {"owner": state.accounts._start_session(state.owner)}
    with TestClient(
        create_app(
            state.service,
            {"fixture-legacy-key": state.ws},
            browser=browser(state, False),
        )
    ) as client:
        assert (
            client.get("/internal/app/me", headers=headers(state)).json()[
                "capabilities"
            ]["app_store_connections"]
            is False
        )
        assert (
            client.put(
                path(state), headers=headers(state), json=payload(state)
            ).status_code
            == 404
        )


def test_four_discoveries_wait_without_blocking_panel_and_fifth_fails_fast(api):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import anyio

    s = api
    original = s.factory
    release, entered = threading.Event(), threading.Event()
    count = [0]
    lock = threading.Lock()

    def factory(**kwargs):
        provider = original(**kwargs)
        listing = provider.list_requests

        async def blocked(app_id):
            with lock:
                count[0] += 1
                if count[0] == 4:
                    entered.set()
            assert await anyio.to_thread.run_sync(lambda: release.wait(5))
            return await listing(app_id)

        provider.list_requests = blocked
        return provider

    s.vault.downloader_factory = factory

    def discover():
        return s.client.post(
            path(s, "/discover-requests"), headers=headers(s), json=preview(s)
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(discover) for _ in range(4)]
        try:
            assert entered.wait(3)
            busy = discover()
            assert busy.status_code == 429 and busy.json()["error_code"] == "busy"
            assert busy.headers["retry-after"] == "5"
            assert (
                s.client.get("/internal/app/me", headers=headers(s)).status_code == 200
            )
        finally:
            release.set()
        assert all(f.result(timeout=3).status_code == 200 for f in futures)
    assert discover().status_code == 200
    assert count[0] == 5


@pytest.mark.parametrize("reports", [False, True])
def test_owner_demotion_during_discovery_discards_result(api, reports):
    s = api
    s.accounts.set_member(s.owner, s.ws, s.editor, "owner")
    original = s.factory

    def factory(**kwargs):
        provider = original(**kwargs)

        async def demoted(*args):
            s.accounts.set_member(s.editor, s.ws, s.owner, "editor")
            return [{"request_id": "PRIVATE-RESULT"}]

        provider.list_requests = demoted
        provider.list_reports = demoted
        return provider

    s.vault.downloader_factory = factory
    response = s.client.post(
        path(s, "/discover-reports" if reports else "/discover-requests"),
        headers=headers(s),
        json=preview(s, **({"request_id": "request-1"} if reports else {})),
    )
    assert response.status_code == 403 and "PRIVATE-RESULT" not in response.text


def test_unexpected_provider_error_is_redacted_and_releases_capacity(api, caplog):
    s = api
    original = s.factory

    def factory(**kwargs):
        provider = original(**kwargs)

        async def broken(app_id):
            raise RuntimeError("SECRET-MARKER " + s.info["private_key"])

        provider.list_requests = broken
        return provider

    s.vault.downloader_factory = factory
    for _ in range(5):
        response = s.client.post(
            path(s, "/discover-requests"), headers=headers(s), json=preview(s)
        )
        assert (
            response.status_code == 502 and response.json()["error_code"] == "internal"
        )
        assert "SECRET-MARKER" not in response.text
    assert "SECRET-MARKER" not in caplog.text and "BEGIN PRIVATE KEY" not in caplog.text
    s.vault.downloader_factory = original
    assert (
        s.client.post(
            path(s, "/discover-requests"), headers=headers(s), json=preview(s)
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    "raw",
    [
        '{"credentials":' + "[" * 1500 + '"SECRET-MARKER"' + "]" * 1500 + "}",
        '{"credentials":"' + "SECRET-MARKER" * 3000 + '"}',
        "not json SECRET-MARKER",
    ],
)
def test_deep_oversized_malformed_bodies_are_bounded_and_redacted(api, raw):
    s = api
    for method, suffix in [("PUT", "/apple"), ("POST", "/discover-requests")]:
        response = s.client.request(
            method,
            path(s, suffix),
            headers=headers(s) | {"Content-Type": "application/json"},
            content=raw,
        )
        assert response.status_code == 400
        assert "SECRET-MARKER" not in response.text
    assert not s.calls


def test_unreadable_key_cannot_resume_and_does_not_become_server_error(api):
    s = api
    connect(s)
    s.vault.set_enabled(
        s.owner,
        s.ws,
        s.product,
        "apple",
        False,
        expected_revision=1,
        expected_binding_revision=1,
    )
    with s.service.db() as db:
        db.execute(
            "UPDATE app_store_credentials SET ciphertext=?", (b"corrupt-fixture",)
        )
    response = s.client.put(
        path(s, "/apple/enabled"),
        headers=headers(s),
        json=dict(enabled=True, expected_revision=1, expected_binding_revision=2),
    )
    assert response.status_code == 400
    assert s.vault.get(s.owner, s.ws, s.product, "apple")["source"]["enabled"] is False
    assert not s.calls


def test_real_signed_http_discovery_then_encrypted_connect(api):
    from test_app_store_download import Network, conversation

    from fpmeasure.connectors.app_store_download import AppleDownloader

    s = api
    network = Network(conversation()[:1] + conversation()[:2])
    s.vault.downloader_factory = lambda **kwargs: AppleDownloader(
        **kwargs, network_backend=network
    )
    assert (
        s.client.post(
            path(s, "/discover-requests"), headers=headers(s), json=preview(s)
        ).status_code
        == 200
    )
    reports = s.client.post(
        path(s, "/discover-reports"),
        headers=headers(s),
        json=preview(s, request_id="request-1"),
    )
    assert reports.json() == {
        "reports": [{"report_id": "report-1", "variant": "standard"}]
    }
    saved = s.client.put(path(s), headers=headers(s), json=payload(s))
    assert (
        saved.status_code == 201
        and saved.json()["access_verification"] == "not_asserted"
    )
    assert len(network.streams) == 3 and not network.bodies
    assert all(
        b"Authorization: Bearer " in b"".join(stream.sent) for stream in network.streams
    )
    with s.service.db() as db:
        dump = "\n".join(db.iterdump())
        assert "BEGIN PRIVATE KEY" not in dump and s.info["issuer_id"] not in dump


def test_cancelled_discovery_releases_its_slot_without_saving_credentials(state):
    import asyncio

    import httpx2

    s = state
    s.sessions = {"owner": s.accounts._start_session(s.owner)}
    original = s.factory

    async def run():
        entered = asyncio.Event()
        count = [0]

        def factory(**kwargs):
            provider = original(**kwargs)

            async def blocked(app_id):
                count[0] += 1
                if count[0] == 4:
                    entered.set()
                await asyncio.Future()

            provider.list_requests = blocked
            return provider

        s.vault.downloader_factory = factory
        app = create_app(s.service, {"fixture-legacy-key": s.ws}, browser=browser(s))
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=s.service.public_url
        ) as client:
            requests = [
                asyncio.create_task(
                    client.post(
                        path(s, "/discover-requests"),
                        headers=headers(s),
                        json=preview(s),
                    )
                )
                for _ in range(4)
            ]
            try:
                await asyncio.wait_for(entered.wait(), timeout=3)
                requests[0].cancel()
                with pytest.raises(asyncio.CancelledError):
                    await requests[0]
                s.vault.downloader_factory = original
                response = await client.post(
                    path(s, "/discover-requests"), headers=headers(s), json=preview(s)
                )
                assert response.status_code == 200
            finally:
                for task in requests:
                    task.cancel()
                await asyncio.gather(*requests, return_exceptions=True)
        with s.service.db() as db:
            assert (
                db.execute("SELECT count(*) FROM app_store_credentials").fetchone()[0]
                == 0
            )

    asyncio.run(run())
