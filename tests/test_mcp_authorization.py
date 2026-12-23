"""Real HTTP MCP calls using stored grants; not OAuth login/client evidence."""

import base64
import hashlib

import pytest
from starlette.testclient import TestClient
from test_app_store_reports import APP, payload, row

from fpmeasure.accounts import Accounts
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants
from fpmeasure.server import create_app
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs


@pytest.fixture(params=[True, False], ids=["legacy-and-oauth", "oauth-only"])
def boundary(tmp_path, request):
    service = Service(tmp_path / "mcp-grants.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    store = OAuthGrants(accounts, service.public_url + "/mcp")
    owner = accounts._account_for_verified_identity(
        "https://identity.example.test", "owner"
    )["id"]
    editor = accounts._account_for_verified_identity(
        "https://identity.example.test", "editor"
    )["id"]
    workspace = accounts.create_workspace(owner, "A")["id"]
    foreign = accounts.create_workspace(owner, "B")["id"]
    accounts.set_member(owner, workspace, editor, "editor")
    product = service.create_product(
        workspace, "alpha", "Alpha", android_package="com.example.alpha", ios_app_id=APP
    )
    foreign_product = service.create_product(
        foreign, "beta", "Beta", android_package="com.example.beta"
    )
    link = service.create_link(
        workspace, product["id"], "Launch", "google", "PL", "launch"
    )
    reports = StoreReports(service)
    reports.bind_google_play(
        workspace, product["id"], "play", "com.example.alpha", "pubsite_prod_rev_123"
    )
    reports.replace_google_play(
        workspace,
        product["id"],
        "play",
        "2026-10",
        "country",
        data=(
            b"Date,Package name,Country,Store listing acquisitions,"
            b"Store listing visitors,Store listing conversion rate\n"
            b"2026-10-01,com.example.alpha,PL,1,10,0.1\n"
        ),
        generation="1",
        object_updated_at="2026-11-01T00:00:00Z",
        retrieved_at=1793577600,
        expected_revision=0,
        expected_binding_revision=1,
    )
    SyncJobs(reports)
    apple = AppStoreReports(service)
    apple.bind(workspace, product["id"], "apple", APP, "request-1", "report-1")
    apple.replace_instance(
        workspace,
        product["id"],
        "apple",
        segments={"part-1": payload([row()])},
        expected_segment_ids=["part-1"],
        instance_id="instance-1",
        processing_date="2026-11-01",
        retrieved_at=1793577600,
        expected_binding_revision=1,
    )

    def token(account=owner, ws=workspace, scopes=(READ,)):
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(b"x" * 43).digest())
            .rstrip(b"=")
            .decode()
        )
        code = store.issue_code(
            account,
            ws,
            "fixture-client",
            "https://client.example.test/callback",
            challenge,
            list(scopes),
        )
        return store.exchange_code("fixture-client", code.code)

    with TestClient(
        create_app(
            service,
            {"legacy-owner-key": workspace, "legacy-other-key": foreign}
            if request.param
            else {},
            oauth_grants=store,
        ),
        base_url=service.public_url,
    ) as client:
        yield dict(
            client=client,
            store=store,
            accounts=accounts,
            owner=owner,
            editor=editor,
            ws=workspace,
            foreign=foreign,
            product=product,
            foreign_product=foreign_product,
            link=link,
            token=token,
            legacy=request.param,
        )


def call(boundary, token, name, arguments):
    return boundary["client"].post(
        "/mcp",
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )


WRITES = [
    "set_apple_provider_token",
    "create_product",
    "archive_product",
    "create_link",
    "archive_link",
    "import_spend",
    "import_outcomes",
    "sync_data_source",
    "request_store_sync",
    "set_store_source_enabled",
]
READS = [
    "list_workspaces",
    "list_products",
    "get_product",
    "get_integration",
    "get_flutter_sdk",
    "get_ios_quality_kit",
    "list_links",
    "list_data_sources",
    "get_report",
    "list_store_sources",
    "list_store_reports",
    "get_store_report",
    "list_store_sync_jobs",
    "list_app_store_sources",
    "get_app_store_source",
    "list_app_store_periods",
    "get_app_store_period",
    "list_app_store_sync_jobs",
]
SETUP_READS = ["get_provider_setup", "get_provider_setup_guide"]
SETUP_WRITES = ["select_provider_setup_method", "confirm_provider_setup_step", "begin_provider_setup", "cancel_provider_setup", "prepare_provider_handoff", "advance_provider_setup", "set_provider_setup_background"]


def arguments(b, name):
    values = {
        "get_ios_quality_kit": {"events": ["onboarding"]},
        "set_apple_provider_token": {"apple_provider_token": "123456"},
        "create_product": {
            "slug": "gamma",
            "name": "Gamma",
            "android_package": "com.example.gamma",
        },
        "create_link": {
            "name": "Denied",
            "channel": "google",
            "country": "PL",
            "ad": "denied",
        },
        "archive_link": {"link_id": b["link"]["id"]},
        "import_spend": {"rows": [], "source": "fixture"},
        "import_outcomes": {"rows": [], "source": "fixture"},
        "sync_data_source": {
            "source_id": "fixture",
            "since": "2026-11-01",
            "until": "2026-11-02",
        },
        "list_store_reports": {"source_id": "play"},
        "get_app_store_source": {"source_id": "apple"},
        "list_app_store_periods": {"source_id": "apple"},
        "get_app_store_period": {"source_id": "apple", "period_start": "2026-10-30"},
        "list_app_store_sync_jobs": {"source_id": "apple"},
        "list_store_sync_jobs": {"source_id": "play"},
        "get_store_report": {
            "source_id": "play",
            "month": "2026-10",
            "breakdown": "country",
        },
        "request_store_sync": {"source_id": "play", "months": ["2026-10"]},
        "set_store_source_enabled": {"source_id": "play", "enabled": False},
    }.get(name, {})
    if name not in ("list_workspaces", "list_products", "create_product"):
        values = values | {"product_id": b["product"]["id"]}
    return values


@pytest.mark.parametrize("name", WRITES)
def test_read_grant_cannot_invoke_any_mutating_tool(boundary, name):
    response = call(
        boundary, boundary["token"]().access_token, name, arguments(boundary, name)
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result.get("isError") is True
    assert "permission" in str(result).lower()
    assert not boundary["store"].accounts.service.get_product(
        boundary["ws"], boundary["product"]["id"]
    )["archived"]
    assert len(boundary["store"].accounts.service.list_products(boundary["ws"])) == 1


@pytest.mark.parametrize("name", READS)
def test_read_grant_supports_all_read_tools_without_bypassing_product_mode(
    boundary, name
):
    response = call(
        boundary, boundary["token"]().access_token, name, arguments(boundary, name)
    )
    assert response.status_code == 200
    result = response.json()["result"]
    if name == "get_flutter_sdk":
        assert result.get("isError") is True
        assert "Aggregate mode" in str(result)
    else:
        assert not result.get("isError"), result


def test_grant_write_permission_and_live_role_downgrade(boundary):
    tokens = boundary["token"](account=boundary["editor"], scopes=(READ, WRITE))
    response = call(
        boundary, tokens.access_token, "create_link", arguments(boundary, "create_link")
    )
    assert not response.json()["result"].get("isError"), response.text
    boundary["accounts"].set_member(
        boundary["owner"], boundary["ws"], boundary["editor"], "viewer"
    )
    response = call(
        boundary,
        tokens.access_token,
        "create_product",
        arguments(boundary, "create_product"),
    )
    assert response.json()["result"].get("isError") is True
    assert "permission" in str(response.json()).lower()
    response = call(boundary, tokens.access_token, "list_products", {})
    assert not response.json()["result"].get("isError")


def test_removal_revocation_and_expiry_are_http_401(boundary):
    tokens = boundary["token"](account=boundary["editor"])
    boundary["accounts"].remove_member(
        boundary["owner"], boundary["ws"], boundary["editor"]
    )
    assert call(boundary, tokens.access_token, "list_products", {}).status_code == 401
    tokens = boundary["token"]()
    grant_id = boundary["store"].load_access(tokens.access_token).grant_id
    boundary["store"].revoke_grant(boundary["owner"], grant_id)
    assert call(boundary, tokens.access_token, "list_products", {}).status_code == 401
    tokens = boundary["token"]()
    original_clock = boundary["store"].clock
    boundary["store"].clock = lambda: original_clock() + 601
    assert call(boundary, tokens.access_token, "list_products", {}).status_code == 401


def test_workspace_binding_legacy_compatibility_and_context_reset(boundary):
    tokens = boundary["token"](scopes=(READ, WRITE))
    for name in ("get_product", "get_report", "archive_product"):
        result = call(
            boundary,
            tokens.access_token,
            name,
            {"product_id": boundary["foreign_product"]["id"]},
        )
        assert result.json()["result"].get("isError"), result.text
    if not boundary["legacy"]:
        for old_key in ["legacy-other-key", "legacy-owner-key"]:
            assert call(boundary, old_key, "list_products", {}).status_code == 401
            assert (
                boundary["client"]
                .get("/v1/products", headers={"Authorization": "Bearer " + old_key})
                .status_code
                == 401
            )
        # A prior write-scoped request must not grant a new read-only request writes.
        response = call(
            boundary,
            boundary["token"]().access_token,
            "create_product",
            arguments(boundary, "create_product"),
        )
        assert response.json()["result"].get("isError") is True
        return
    # A different request must never inherit OAuth's workspace or scope.
    result = call(
        boundary,
        "legacy-other-key",
        "get_product",
        {"product_id": boundary["foreign_product"]["id"]},
    )
    assert not result.json()["result"].get("isError"), result.text
    result = call(
        boundary,
        "legacy-owner-key",
        "create_product",
        arguments(boundary, "create_product"),
    )
    assert not result.json()["result"].get("isError"), result.text
    assert (
        boundary["client"]
        .get("/v1/products", headers={"Authorization": "Bearer legacy-owner-key"})
        .status_code
        == 200
    )


def test_mcp_token_cannot_authorize_rest_or_accept_browser_session_or_refresh(boundary):
    tokens = boundary["token"](scopes=(READ, WRITE))
    assert (
        boundary["client"]
        .get("/v1/products", headers={"Authorization": "Bearer " + tokens.access_token})
        .status_code
        == 401
    )
    session = boundary["accounts"]._start_session(boundary["owner"])
    for invalid in (session.token, tokens.refresh_token, "invalid-token"):
        response = call(boundary, invalid, "list_products", {})
        assert response.status_code == 401
        assert response.headers["cache-control"] == "no-store"


def test_enabled_grants_must_use_same_service_and_exact_mcp_resource(tmp_path):
    service = Service(tmp_path / "first.sqlite", "https://api.example.test")
    other = Service(tmp_path / "second.sqlite", "https://api.example.test")
    for grants in [
        OAuthGrants(Accounts(other), service.public_url + "/mcp"),
        OAuthGrants(Accounts(service), "https://other.example.test/mcp"),
    ]:
        with pytest.raises(ValueError):
            create_app(service, {"legacy-owner-key": "legacy"}, oauth_grants=grants)


def test_revocation_after_http_authentication_is_checked_again_at_tool_invocation(
    boundary, monkeypatch
):
    tokens = boundary["token"](scopes=(READ, WRITE))
    store = boundary["store"]
    original = store.load_access
    first = True

    def revoke_after_boundary(token):
        nonlocal first
        access = original(token)
        if first and access:
            first = False
            store.revoke_grant(boundary["owner"], access.grant_id)
        return access

    monkeypatch.setattr(store, "load_access", revoke_after_boundary)
    response = call(
        boundary,
        tokens.access_token,
        "create_product",
        arguments(boundary, "create_product"),
    )
    assert response.status_code == 200
    assert response.json()["result"].get("isError") is True
    assert "permission" in str(response.json()).lower()
    assert len(store.accounts.service.list_products(boundary["ws"])) == 1


def test_authorization_matrix_covers_the_actual_mcp_catalog(boundary):
    response = boundary["client"].post(
        "/mcp",
        headers={
            "Authorization": "Bearer " + boundary["token"]().access_token,
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert response.status_code == 200
    tools = response.json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == set(WRITES + READS + SETUP_READS + SETUP_WRITES)
    assert {
        tool["name"] for tool in tools if tool["annotations"]["readOnlyHint"]
    } == set(READS + SETUP_READS)


@pytest.mark.parametrize("name", SETUP_READS + SETUP_WRITES)
def test_unconfigured_provider_setup_tools_do_not_provision_access(boundary, name):
    arguments = {
        "begin_provider_setup": {"product_id": boundary["product"]["id"], "provider": "app_store"},
        "get_provider_setup": {"setup_id": "missing"},
        "get_provider_setup_guide": {"setup_id": "missing"},
        "select_provider_setup_method": {"setup_id": "missing", "method": "guided", "expected_revision": 1},
        "confirm_provider_setup_step": {"setup_id": "missing", "step_id": "account", "expected_revision": 1},
        "cancel_provider_setup": {"setup_id": "missing", "expected_revision": 1},
        "prepare_provider_handoff": {"setup_id": "missing", "recipient_id": "r" * 43,
                                     "recipient_public_key": "public", "acknowledge_provider_access": True},
        "advance_provider_setup": {"setup_id": "missing"},
        "set_provider_setup_background": {"setup_id":"missing", "enabled":True, "expected_revision":1, "acknowledge_background_setup":True},
    }[name]
    response = call(boundary, boundary["token"](scopes=(READ, WRITE)).access_token, name, arguments)
    assert response.status_code == 200 and response.json()["result"].get("isError")
    assert "not enabled" in str(response.json()).lower()


def test_non_ascii_bearer_header_is_denied_without_internal_error(boundary):
    response = boundary["client"].post(
        "/mcp",
        headers=[
            (b"authorization", b"Bearer " + b"\xe9" * 43),
            (b"accept", b"application/json, text/event-stream"),
        ],
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_initial_apple_token_requires_write_and_current_role(boundary):
    token = boundary['token'](account=boundary['editor'], scopes=(READ, WRITE)).access_token
    result = call(boundary, token, 'set_apple_provider_token', arguments(boundary, 'set_apple_provider_token')).json()['result']
    assert not result.get('isError'), result
    boundary['accounts'].set_member(boundary['owner'], boundary['ws'], boundary['editor'], 'viewer')
    denied = call(boundary, token, 'set_apple_provider_token', arguments(boundary, 'set_apple_provider_token')).json()['result']
    assert denied.get('isError') and 'permission' in str(denied).lower()
    foreign = arguments(boundary, 'set_apple_provider_token') | {'product_id': boundary['foreign_product']['id']}
    denied = call(boundary, boundary['token'](scopes=(READ, WRITE)).access_token, 'set_apple_provider_token', foreign).json()['result']
    assert denied.get('isError')
