"""SDK HTTP OAuth flow with trusted consent calls, not browser/client evidence."""

import base64
import hashlib
import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from starlette.testclient import TestClient

from fpmeasure.accounts import Accounts
from fpmeasure.oauth import ConsentError, OAuthServer
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants
from fpmeasure.server import create_app
from fpmeasure.service import Service

ORIGIN = "https://api.example.test"
APP = "https://app.example.test"
RESOURCE = ORIGIN + "/mcp"
CALLBACK = "http://127.0.0.1:4567/callback?from=agent"
VERIFIER = "v" * 43
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
    .rstrip(b"=")
    .decode()
)
CLIENTS = [
    dict(
        client_id=name,
        client_name=name,
        redirect_uris=[CALLBACK],
        scope=f"{READ} {WRITE}",
    )
    for name in ("codex-fixture", "claude-fixture")
]


@pytest.fixture
def flow(tmp_path):
    service = Service(tmp_path / "oauth.sqlite", ORIGIN)
    accounts = Accounts(service)
    store = OAuthGrants(accounts, RESOURCE)
    oauth = OAuthServer(store, APP, CLIENTS)
    owner = accounts._account_for_verified_identity("https://id.example.test", "owner")[
        "id"
    ]
    other = accounts._account_for_verified_identity("https://id.example.test", "other")[
        "id"
    ]
    workspace = accounts.create_workspace(owner, "Orbit")["id"]
    with TestClient(
        create_app(service, {"legacy-fixture-token": workspace}, oauth_server=oauth),
        base_url=ORIGIN,
    ) as client:
        yield dict(
            client=client,
            oauth=oauth,
            store=store,
            accounts=accounts,
            owner=owner,
            other=other,
            ws=workspace,
        )


def authorize(flow, **overrides):
    params = dict(
        client_id="codex-fixture",
        redirect_uri=CALLBACK,
        response_type="code",
        code_challenge=CHALLENGE,
        code_challenge_method="S256",
        resource=RESOURCE,
        state="agent-state",
        scope=READ,
    )
    return flow["client"].get(
        "/authorize", params=params | overrides, follow_redirects=False
    )


def pending(flow, **overrides):
    response = authorize(flow, **overrides)
    assert response.status_code == 302
    assert response.headers["location"].startswith(APP + "/oauth/authorize?request=")
    return parse_qs(urlsplit(response.headers["location"]).query)["request"][0]


def consent(flow, *, scopes=None):
    handle = pending(flow, scope=" ".join(scopes or [READ]))
    binding = secrets.token_urlsafe(32)
    flow["oauth"].bind_request(handle, binding, flow["owner"])
    result = flow["oauth"].approve(
        handle, binding, flow["owner"], flow["ws"], scopes or [READ]
    )
    query = parse_qs(urlsplit(result).query)
    assert query["state"] == ["agent-state"]
    assert query["from"] == ["agent"]
    assert query["iss"] == [ORIGIN + "/"]
    return query["code"][0]


def exchange(flow, code, **overrides):
    return flow["client"].post(
        "/token",
        data=dict(
            grant_type="authorization_code",
            client_id="codex-fixture",
            redirect_uri=CALLBACK,
            code=code,
            code_verifier=VERIFIER,
            resource=RESOURCE,
        )
        | overrides,
    )


def error_code(response):
    if response.status_code == 302:
        return parse_qs(urlsplit(response.headers["location"]).query)["error"][0]
    return response.json()["error"]


def test_discovery_matches_challenge_and_public_client_policy(flow):
    denied = flow["client"].post("/mcp", json={})
    assert denied.status_code == 401
    assert (
        denied.headers["www-authenticate"] == f'Bearer resource_metadata="{ORIGIN}'
        '/.well-known/oauth-protected-resource/mcp"'
    )
    metadata = flow["client"].get("/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource_name"] == "InstallTally"  # clients may show it on consent screens
    assert metadata["resource"] == RESOURCE
    assert metadata["authorization_servers"] == [ORIGIN + "/"]
    assert metadata["scopes_supported"] == [READ, WRITE]
    auth = flow["client"].get("/.well-known/oauth-authorization-server").json()
    assert auth["issuer"] == metadata["authorization_servers"][0]
    assert auth["token_endpoint"] == ORIGIN + "/token"
    assert auth["revocation_endpoint"] == ORIGIN + "/revoke"
    assert auth["token_endpoint_auth_methods_supported"] == ["none"]
    assert auth["code_challenge_methods_supported"] == ["S256"]
    assert auth["authorization_response_iss_parameter_supported"] is True
    assert "registration_endpoint" not in auth
    assert not auth.get("client_id_metadata_document_supported")
    assert flow["client"].post("/register", json={}).status_code == 404


def test_sdk_code_exchange_rotation_revocation_and_mcp(flow):
    code = consent(flow, scopes=[READ, WRITE])
    response = exchange(flow, code)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    tokens = response.json()
    assert tokens["scope"] == f"{READ} {WRITE}"
    call = flow["client"].post(
        "/mcp",
        headers={
            "Authorization": "Bearer " + tokens["access_token"],
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_products", "arguments": {}},
        },
    )
    assert call.status_code == 200 and not call.json()["result"].get("isError")
    rotated = flow["client"].post(
        "/token",
        data=dict(
            grant_type="refresh_token",
            client_id="codex-fixture",
            refresh_token=tokens["refresh_token"],
            resource=RESOURCE,
            scope=READ,
        ),
    )
    assert rotated.status_code == 200
    assert rotated.json()["scope"] == READ
    assert flow["store"].load_access(tokens["access_token"]) is None
    revoked = flow["client"].post(
        "/revoke",
        data=dict(client_id="codex-fixture", token=rotated.json()["access_token"]),
    )
    assert revoked.status_code == 200
    assert (
        flow["store"].load_refresh("codex-fixture", rotated.json()["refresh_token"])
        is None
    )


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"resource": "https://other.example.test/mcp"}, "invalid_target"),
        ({"resource": ""}, "invalid_target"),
        ({"code_verifier": "w" * 43}, "invalid_grant"),
        (
            {"redirect_uri": "http://127.0.0.1:4567/callback?from=other"},
            "invalid_request",
        ),
        ({"client_id": "claude-fixture"}, "invalid_grant"),
    ],
)
def test_sdk_exchange_rejects_binding_changes_without_consuming_code(
    flow, overrides, expected
):
    code = consent(flow)
    rejected = exchange(flow, code, **overrides)
    assert rejected.status_code == 400
    assert error_code(rejected) == expected
    assert exchange(flow, code).status_code == 200


@pytest.mark.parametrize(
    "parameter,value",
    [
        ("resource", "https://other.example.test/mcp"),
        ("resource", ""),
        ("code_challenge_method", "plain"),
        ("code_challenge_method", ""),
        ("code_challenge", "too-short"),
        ("redirect_uri", CALLBACK + "&extra=1"),
        ("redirect_uri", "HTTP://127.0.0.1:4567/callback?from=agent"),
        ("scope", WRITE),
        ("scope", "account:admin"),
        ("scope", READ + " " + READ),
    ],
)
def test_authorization_rejects_invalid_requests_before_creating_pending(
    flow, parameter, value
):
    response = authorize(flow, **{parameter: value})
    assert response.status_code in (302, 400)
    assert not response.headers.get("location", "").startswith(APP)
    if response.status_code == 302:
        query = parse_qs(urlsplit(response.headers["location"]).query)
        assert query["iss"] == [ORIGIN + "/"]
        assert query["state"] == ["agent-state"]
    with flow["store"].accounts.service.db() as db:
        assert db.execute("SELECT count(*) FROM oauth_requests").fetchone()[0] == 0


@pytest.mark.parametrize(
    "path,body",
    [
        ("/authorize", "client_id=codex-fixture&client_id=claude-fixture"),
        ("/token", "client_id=codex-fixture&resource=x&resource=y"),
        ("/revoke", "client_id=codex-fixture&token=x&token=y"),
    ],
)
def test_duplicate_parameters_are_not_collapsed(flow, path, body):
    response = flow["client"].post(
        path,
        content=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_request"


def test_missing_resource_and_method_are_rejected(flow):
    code = consent(flow)
    response = flow["client"].post(
        "/token",
        data=dict(
            grant_type="authorization_code",
            client_id="codex-fixture",
            redirect_uri=CALLBACK,
            code=code,
            code_verifier=VERIFIER,
        ),
    )
    assert response.status_code == 400 and response.json()["error"] == "invalid_target"
    response = flow["client"].get(
        "/authorize",
        params=dict(
            client_id="codex-fixture",
            redirect_uri=CALLBACK,
            response_type="code",
            code_challenge=CHALLENGE,
            resource=RESOURCE,
        ),
        follow_redirects=False,
    )
    assert error_code(response) == "invalid_request"


def test_refresh_rejects_wrong_resource_and_replay_revokes_winner(flow):
    tokens = exchange(flow, consent(flow)).json()
    data = dict(
        grant_type="refresh_token",
        client_id="codex-fixture",
        refresh_token=tokens["refresh_token"],
        resource=RESOURCE,
    )
    wrong = flow["client"].post("/token", data=data | {"resource": RESOURCE + "/"})
    assert wrong.status_code == 400 and error_code(wrong) == "invalid_target"
    response = flow["client"].post("/token", data=data)
    assert response.status_code == 200
    assert flow["client"].post("/token", data=data).status_code == 400
    assert flow["store"].load_access(response.json()["access_token"]) is None


def test_bound_consent_is_single_use_account_and_browser_specific(flow):
    handle = pending(flow)
    binding = secrets.token_urlsafe(32)
    meta = flow["oauth"].bind_request(handle, binding, flow["owner"])
    assert meta["client_name"] == "codex-fixture" and meta["scopes"] == [READ]
    assert meta["redirect_uri"] == CALLBACK
    for account, cookie in [
        (flow["other"], binding),
        (flow["owner"], secrets.token_urlsafe(32)),
    ]:
        with pytest.raises(ConsentError):
            flow["oauth"].bind_request(handle, cookie, account)
        with pytest.raises(ConsentError):
            flow["oauth"].approve(handle, cookie, account, flow["ws"], [READ])
    with ThreadPoolExecutor(max_workers=2) as pool:

        def approve(_):
            try:
                return flow["oauth"].approve(
                    handle, binding, flow["owner"], flow["ws"], [READ]
                )
            except ConsentError:
                return None

        results = list(pool.map(approve, range(2)))
    assert len([r for r in results if r]) == 1
    with flow["store"].accounts.service.db() as db:
        assert db.execute("SELECT count(*) FROM oauth_grants").fetchone()[0] == 1
        dump = "\n".join(db.iterdump())
    assert handle not in dump and binding not in dump


def test_denial_has_state_and_issuer_without_grant(flow):
    handle, binding = pending(flow), secrets.token_urlsafe(32)
    flow["oauth"].bind_request(handle, binding, flow["owner"])
    denied = flow["oauth"].deny(handle, binding, flow["owner"])
    query = parse_qs(urlsplit(denied).query)
    assert query == {
        "from": ["agent"],
        "error": ["access_denied"],
        "state": ["agent-state"],
        "iss": [ORIGIN + "/"],
    }
    with pytest.raises(ConsentError):
        flow["oauth"].approve(handle, binding, flow["owner"], flow["ws"], [READ])
    with flow["store"].accounts.service.db() as db:
        assert db.execute("SELECT count(*) FROM oauth_grants").fetchone()[0] == 0


def test_expired_or_unbound_consent_and_scope_escalation_fail(flow):
    handle, binding = pending(flow), secrets.token_urlsafe(32)
    with pytest.raises(ConsentError):
        flow["oauth"].approve(handle, binding, flow["owner"], flow["ws"], [READ])
    flow["oauth"].bind_request(handle, binding, flow["owner"])
    with pytest.raises(ConsentError):
        flow["oauth"].approve(handle, binding, flow["owner"], flow["ws"], [READ, WRITE])
    flow["oauth"].clock = lambda: 9_000_000_000
    with pytest.raises(ConsentError):
        flow["oauth"].approve(handle, binding, flow["owner"], flow["ws"], [READ])


def test_member_change_and_failed_insert_do_not_consume_consent(flow):
    flow["accounts"].set_member(flow["owner"], flow["ws"], flow["other"], "editor")
    handle, binding = pending(flow, scope=f"{READ} {WRITE}"), secrets.token_urlsafe(32)
    flow["oauth"].bind_request(handle, binding, flow["other"])
    flow["accounts"].set_member(flow["owner"], flow["ws"], flow["other"], "viewer")
    with pytest.raises(ConsentError):
        flow["oauth"].approve(handle, binding, flow["other"], flow["ws"], [READ, WRITE])
    with flow["store"].accounts.service.db() as db:
        db.execute(
            "CREATE TRIGGER fail_code BEFORE INSERT ON oauth_codes "
            "BEGIN SELECT RAISE(ABORT, 'fixture'); END"
        )

    with pytest.raises(sqlite3.IntegrityError):
        flow["oauth"].approve(handle, binding, flow["other"], flow["ws"], [READ])
    with flow["store"].accounts.service.db() as db:
        assert db.execute("SELECT count(*) FROM oauth_grants").fetchone()[0] == 0
        db.execute("DROP TRIGGER fail_code")
    result = flow["oauth"].approve(handle, binding, flow["other"], flow["ws"], [READ])
    assert (
        exchange(flow, parse_qs(urlsplit(result).query)["code"][0]).json()["scope"]
        == READ
    )


def test_anonymous_protocol_input_bounds_and_cors(flow):
    response = flow["client"].post(
        "/token",
        content="x=" + "a" * 9000,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 413
    assert "no-store" in response.headers["cache-control"]
    response = flow["client"].post("/token", json={"client_id": "codex-fixture"})
    assert response.status_code == 415
    response = flow["client"].options(
        "/token",
        headers={
            "Origin": "https://inspector.example.test",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    responses = [flow["client"].get("/authorize") for _ in range(62)]
    assert responses[-1].status_code == 429
    assert responses[-1].headers["retry-after"] == "60"


def test_oauth_routes_are_disabled_by_default(flow):
    service = flow["accounts"].service
    with TestClient(
        create_app(service, {"legacy-fixture-token": flow["ws"]}), base_url=ORIGIN
    ) as client:
        assert client.get("/.well-known/oauth-authorization-server").status_code == 404
        assert client.post("/token", data={}).status_code == 404
        assert "www-authenticate" not in client.post("/mcp", json={}).headers


def test_duplicate_parameters_cannot_redeem_valid_code_or_revoke_grant(flow):
    code = consent(flow)
    data = dict(
        grant_type="authorization_code",
        client_id="codex-fixture",
        redirect_uri=CALLBACK,
        code=code,
        code_verifier=VERIFIER,
        resource=RESOURCE,
    )
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    duplicate = flow["client"].post(
        "/token", content=urlencode(data) + "&resource=" + RESOURCE, headers=headers
    )
    assert (
        duplicate.status_code == 400 and duplicate.json()["error"] == "invalid_request"
    )
    tokens = exchange(flow, code).json()
    revoke = flow["client"].post(
        "/revoke",
        content=urlencode(dict(client_id="codex-fixture", token=tokens["access_token"]))
        + "&token=bogus",
        headers=headers,
    )
    assert revoke.status_code == 400
    assert flow["store"].load_access(tokens["access_token"]) is not None


def test_code_replay_revokes_family_and_wrong_client_cannot_revoke(flow):
    code = consent(flow)
    tokens = exchange(flow, code).json()
    response = flow["client"].post(
        "/revoke", data=dict(client_id="claude-fixture", token=tokens["access_token"])
    )
    assert response.status_code == 200
    assert flow["store"].load_access(tokens["access_token"]) is not None
    assert exchange(flow, code).status_code == 400
    assert flow["store"].load_access(tokens["access_token"]) is None
    assert flow["store"].load_refresh("codex-fixture", tokens["refresh_token"]) is None


def test_default_scope_is_read_and_post_authorization_preserves_unicode_state(flow):
    response = flow["client"].post(
        "/authorize",
        data=dict(
            client_id="codex-fixture",
            redirect_uri=CALLBACK,
            response_type="code",
            code_challenge=CHALLENGE,
            code_challenge_method="S256",
            resource=RESOURCE,
            state="state / zażółć + &",
        ),
        follow_redirects=False,
    )
    assert response.status_code == 302
    handle = parse_qs(urlsplit(response.headers["location"]).query)["request"][0]
    binding = secrets.token_urlsafe(32)
    assert flow["oauth"].bind_request(handle, binding, flow["owner"])["scopes"] == [
        READ
    ]
    result = flow["oauth"].deny(handle, binding, flow["owner"])
    assert parse_qs(urlsplit(result).query)["state"] == ["state / zażółć + &"]


def test_sdk_unsupported_response_and_scope_errors_include_issuer(flow):
    for overrides, expected in [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"scope": "admin"}, "invalid_scope"),
    ]:
        result = authorize(flow, **overrides)
        assert result.status_code == 302
        query = parse_qs(urlsplit(result.headers["location"]).query)
        assert query["error"] == [expected]
        assert query["iss"] == [ORIGIN + "/"]
    unknown = authorize(
        flow, client_id="unknown", redirect_uri="https://evil.example/callback"
    )
    assert unknown.status_code == 400 and "location" not in unknown.headers


def test_pending_requests_survive_restart_and_reject_changed_client_or_origin(flow):
    handle, binding = pending(flow), secrets.token_urlsafe(32)
    flow["oauth"].bind_request(handle, binding, flow["owner"])
    restarted = OAuthServer(flow["store"], APP, CLIENTS)
    assert (
        restarted.bind_request(handle, binding, flow["owner"])["client_name"]
        == "codex-fixture"
    )
    changed = OAuthServer(
        flow["store"], APP, [CLIENTS[0] | {"client_name": "Changed"}, CLIENTS[1]]
    )
    with pytest.raises(ConsentError):
        changed.approve(handle, binding, flow["owner"], flow["ws"], [READ])
    other_origin = OAuthServer(flow["store"], "https://other.example.test", CLIENTS)
    with pytest.raises(ConsentError):
        other_origin.approve(handle, binding, flow["owner"], flow["ws"], [READ])
    assert "code=" in restarted.approve(
        handle, binding, flow["owner"], flow["ws"], [READ]
    )


def test_pending_capacity_and_expired_cleanup(flow):
    flow["oauth"].MAX_PENDING = 1
    handle = pending(flow)
    result = authorize(flow)
    assert error_code(result) == "temporarily_unavailable"
    now = flow["oauth"].clock()
    flow["oauth"].clock = lambda: now + 601
    new = pending(flow)
    assert handle != new
    with flow["store"].accounts.service.db() as db:
        assert db.execute("SELECT count(*) FROM oauth_requests").fetchone()[0] == 1
    with pytest.raises(ConsentError):
        flow["oauth"].bind_request(handle, secrets.token_urlsafe(32), flow["owner"])


@pytest.mark.parametrize(
    "body", ["x=%XX", "x=%FF", "x=a&x=b", "&".join(f"p{i}=x" for i in range(33))]
)
def test_malformed_forms_fail_without_sdk_traceback(flow, body):
    response = flow["client"].post(
        "/token",
        content=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 400 and response.json()["error"] == "invalid_request"


def test_refresh_cannot_escalate_or_resurrect_removed_membership(flow):
    tokens = exchange(flow, consent(flow)).json()
    data = dict(
        grant_type="refresh_token",
        client_id="codex-fixture",
        refresh_token=tokens["refresh_token"],
        resource=RESOURCE,
    )
    denied = flow["client"].post("/token", data=data | {"scope": f"{READ} {WRITE}"})
    assert denied.status_code == 400 and denied.json()["error"] == "invalid_scope"
    # Make a second owner before removing the original owner.
    flow["accounts"].set_member(flow["owner"], flow["ws"], flow["other"], "owner")
    flow["accounts"].remove_member(flow["other"], flow["ws"], flow["owner"])
    assert flow["client"].post("/token", data=data).status_code == 400


def test_invalid_configuration_does_not_create_request_schema(tmp_path):
    service = Service(tmp_path / "invalid.sqlite", ORIGIN)
    store = OAuthGrants(Accounts(service), RESOURCE)
    for app, clients in [
        (APP + "/", CLIENTS),
        (APP, []),
        (APP, [CLIENTS[0] | {"redirect_uris": ["https://client.example/cb#fragment"]}]),
        (APP, [CLIENTS[0] | {"client_secret": "not-supported"}]),
    ]:
        with pytest.raises(ValueError):
            OAuthServer(store, app, clients)
        with service.db() as db:
            assert not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='oauth_requests'"
            ).fetchone()


def test_oauth_throttling_does_not_exhaust_campaign_redirect_bucket(flow):
    service = flow["accounts"].service
    product = service.create_product(
        flow["ws"], "orbit", "Orbit", android_package="com.example.orbit"
    )
    link = service.create_link(
        flow["ws"], product["id"], "Launch", "google", "PL", "launch"
    )
    for _ in range(61):
        response = flow["client"].get("/authorize", follow_redirects=False)
    assert response.status_code == 429
    response = flow["client"].get(
        "/r/" + link["slug"], params={"platform": "android"}, follow_redirects=False
    )
    assert response.status_code == 302
    assert response.headers["location"].startswith(
        "https://play.google.com/store/apps/details?id=com.example.orbit"
    )
