"""Same provider evidence through REST, private app API and real HTTP MCP."""

import base64
import hashlib
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from starlette.testclient import TestClient

from fpmeasure.accounts import Accounts
from fpmeasure.browser_api import BrowserAPI
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.public_contracts import build_openapi
from fpmeasure.server import create_app
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs

PACKAGE = "com.example.orbit"
BUCKET = "pubsite_prod_rev_1234567890"
KEY = "fixture-app-key-of-at-least-32-characters"
ORIGIN = "https://app.example.test"
DATA = (
    "Date,Package name,Country,Store listing acquisitions,"
    "Store listing visitors,Store listing conversion rate\n"
    f"2026-10-01,{PACKAGE},GB,12,120,0.1\n"
    f"2026-10-02,{PACKAGE},PL,,10,\n"
).encode()


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "reports.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner = accounts._account_for_verified_identity("https://id.example.test", "owner")[
        "id"
    ]
    editor = accounts._account_for_verified_identity(
        "https://id.example.test", "editor"
    )["id"]
    viewer = accounts._account_for_verified_identity(
        "https://id.example.test", "viewer"
    )["id"]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    other = accounts.create_workspace(owner, "Other")["id"]
    accounts.set_member(owner, ws, editor, "editor")
    accounts.set_member(owner, ws, viewer, "viewer")
    product = service.create_product(ws, "orbit", "Orbit", android_package=PACKAGE)[
        "id"
    ]
    foreign = service.create_product(other, "orbit", "Other", android_package=PACKAGE)[
        "id"
    ]
    browser = BrowserAPI(
        OidcLogin(
            accounts,
            OidcConfig(
                issuer="https://id.example.test",
                client_id="fixture",
                client_secret="fixture",
                app_origin=ORIGIN,
            ),
        ),
        KEY,
    )
    grants = OAuthGrants(accounts, service.public_url + "/mcp")
    sessions = {
        role: accounts._start_session(account)
        for role, account in (
            ("owner", owner),
            ("editor", editor),
            ("viewer", viewer),
        )
    }
    with TestClient(
        create_app(
            service, {"legacy-report-key": ws}, browser=browser, oauth_grants=grants
        ),
        base_url=service.public_url,
    ) as client:
        yield SimpleNamespace(
            service=service,
            accounts=accounts,
            owner=owner,
            editor=editor,
            viewer=viewer,
            ws=ws,
            other=other,
            product=product,
            foreign=foreign,
            grants=grants,
            sessions=sessions,
            client=client,
        )


def auth(s, role="owner", **changes):
    session = s.sessions[role]
    return {
        "Authorization": "App " + KEY,
        "Origin": ORIGIN,
        "X-Fpmeasure-Session": session.token,
        "X-Fpmeasure-CSRF": session.csrf_token,
        "X-Fpmeasure-Workspace": s.ws,
    } | changes


def url(s, suffix="", private=True, product=None):
    return (
        ("/internal/app" if private else "/v1")
        + f"/products/{product or s.product}/store-sources"
        + suffix
    )


def seed(s):
    reports = StoreReports(s.service)
    for ws, product in ((s.ws, s.product), (s.other, s.foreign)):
        reports.bind_google_play(ws, product, "play", PACKAGE, BUCKET)
        reports.replace_google_play(
            ws,
            product,
            "play",
            "2026-10",
            "country",
            data=DATA,
            generation="987",
            object_updated_at="2026-11-01T00:00:00Z",
            retrieved_at=1793577600,
            expected_revision=0,
            expected_binding_revision=1,
        )
    jobs = SyncJobs(reports)
    return reports, jobs


def token(s, role="owner", write=False):
    code = s.grants.issue_code(
        getattr(s, role),
        s.ws,
        "fixture",
        "https://client.example.test/callback",
        base64.urlsafe_b64encode(hashlib.sha256(b"x" * 43).digest())
        .rstrip(b"=")
        .decode(),
        [READ, WRITE] if write else [READ],
    )
    return s.grants.exchange_code("fixture", code.code).access_token


def mcp(s, access, name, **arguments):
    return s.client.post(
        "/mcp",
        headers={
            "Authorization": "Bearer " + access,
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": {"product_id": s.product} | arguments,
            },
        },
    )


def test_listing_before_operator_setup_is_empty_and_never_initializes_schema(state):
    s = state
    for path, headers in (
        (url(s), auth(s)),
        (url(s, private=False), {"Authorization": "Bearer legacy-report-key"}),
    ):
        result = s.client.get(path, headers=headers)
        assert result.status_code == 200, result.text
        assert result.json() == {"sources": [], "next_offset": None}
        assert result.headers["cache-control"] == "no-store"
    with s.service.db() as db:
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'provider_%'"
        ).fetchall()
    assert s.client.get(url(s, private=False)).status_code == 401
    assert s.client.get(url(s, product=s.foreign), headers=auth(s)).status_code == 400


def test_source_listing_contains_only_public_identity_and_metric_contract(state):
    s = state
    seed(s)
    result = s.client.get(url(s), headers=auth(s, "viewer"))
    assert result.status_code == 200, result.text
    source = result.json()["sources"][0]
    assert source["source_id"] == "play" and source["enabled"] is True
    assert source["metric"] == "store_listing_acquisitions"
    assert source["date_basis"] == "store_listing_visit_date"
    assert source["sync_mode"] == "queued"
    assert source["worker"] == {
        "state": "not_configured",
        "last_heartbeat_at": None,
        "next_run_at": None,
        "error_code": None,
    }
    for secret in (BUCKET, "lease_hash", "credentials", "db_path", s.foreign):
        assert secret not in result.text


def test_runtime_observation_is_source_scoped_in_rest_private_api_and_mcp(state):
    from pathlib import Path

    from fpmeasure.sync_worker import Plan, Source
    from fpmeasure.worker_runtime import RuntimeWorker

    s = state
    _, jobs = seed(s)
    jobs.enqueue(s.ws, s.product, "play", ["2026-10"], ["country"])
    jobs.fail(jobs.claim(s.ws, s.product, "play"), "permission_denied")
    plan = Plan(
        Path(s.service.db_path),
        s.service.public_url,
        (
            Source(
                s.ws,
                s.product,
                "play",
                PACKAGE,
                BUCKET,
                ("2026-10",),
                ("country",),
                None,
                "existing",
                True,
            ),
        ),
        1,
        3,
        24,
    )
    w = RuntimeWorker.from_config(
        s.service, {"config_file": "/fixture/config.json"}, loader=lambda p: plan
    )
    try:
        assert (
            w.step()["attempted"] == 0
        )  # permanent failure still needs explicit retry
        listed = s.client.get(url(s), headers=auth(s, "viewer")).json()["sources"][0]
        observed = listed["worker"]
        assert (
            observed["state"] == "waiting"
            and observed["next_run_at"] > observed["last_heartbeat_at"]
        )
        for path, headers in [
            (url(s, "/play"), auth(s, "viewer")),
            (
                url(s, "/play", private=False),
                {"Authorization": "Bearer legacy-report-key"},
            ),
        ]:
            assert s.client.get(path, headers=headers).json()["worker"] == observed
        result = mcp(s, token(s, "viewer"), "list_store_sources").json()["result"]
        payload = json.loads(result["content"][0]["text"])
        assert payload["sources"][0]["worker"] == observed
        assert (
            not {
                "owner_hash",
                "bucket",
                "lease_until",
                "last_success_at",
                "data_through",
            }
            & observed.keys()
        )
        foreign = s.client.get(
            url(s, "/play", product=s.foreign),
            headers=auth(s, **{"X-Fpmeasure-Workspace": s.other}),
        ).json()
        assert foreign["worker"]["state"] == "not_configured"
    finally:
        w.stop()
    assert (
        s.client.get(url(s, "/play"), headers=auth(s)).json()["worker"]["state"]
        == "stopped"
    )


@pytest.mark.parametrize(
    "suffix",
    ["", "/play", "/play/reports", "/play/jobs", "/play/reports/2026-10/country"],
)
def test_each_read_is_workspace_and_product_bound_with_no_shared_source_id_bypass(
    state, suffix
):
    s = state
    seed(s)
    assert s.client.get(url(s, suffix), headers=auth(s, "viewer")).status_code == 200
    assert (
        s.client.get(
            url(s, suffix, product=s.foreign), headers=auth(s, "viewer")
        ).status_code
        == 400
    )
    assert (
        s.client.get(
            url(s, suffix),
            headers=auth(s, "viewer", **{"X-Fpmeasure-Workspace": s.other}),
        ).status_code
        == 403
    )


def test_snapshot_pages_preserve_nulls_and_require_revision_after_correction(state):
    s = state
    reports, _ = seed(s)
    path = url(s, "/play/reports/2026-10/country")
    first = s.client.get(path + "?limit=1", headers=auth(s)).json()
    assert first["rows"][0]["acquisitions"] == 12 and first["next_offset"] == 1
    assert first["snapshot"]["completeness"] == "not_asserted"
    assert s.client.get(path + "?offset=1", headers=auth(s)).status_code == 400
    second = s.client.get(path + "?offset=1&revision=1", headers=auth(s)).json()
    assert second["rows"][0]["acquisitions"] is None and second["next_offset"] is None
    reports.replace_google_play(
        s.ws,
        s.product,
        "play",
        "2026-10",
        "country",
        data=DATA,
        generation="988",
        object_updated_at="2026-11-02T00:00:00Z",
        retrieved_at=1793577600,
        expected_revision=1,
        expected_binding_revision=1,
    )
    assert (
        s.client.get(path + "?offset=1&revision=1", headers=auth(s)).status_code == 400
    )
    generic = s.service.report(s.ws, s.product)
    assert generic["aggregate_outcomes"] == [] and generic["totals"]["installs"] is None


def test_enqueue_is_only_a_persisted_request_and_disabled_source_blocks_writes(state):
    s = state
    reports, jobs = seed(s)
    response = s.client.post(
        url(s, "/play/sync"),
        headers=auth(s, "editor"),
        json={"months": ["2026-10"], "breakdowns": ["country"]},
    )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    assert response.json()["jobs"][0]["attempts"] == 0
    assert jobs.list_jobs(s.ws, s.product, "play")[0]["state"] == "queued"
    result = s.client.put(
        url(s, "/play"), headers=auth(s, "editor"), json={"enabled": False}
    )
    assert result.status_code == 200 and result.json()["enabled"] is False
    listed = s.client.get(url(s, "/play/jobs"), headers=auth(s, "viewer")).json()
    assert listed["jobs"][0]["state"] == "cancelled"
    assert (
        s.client.post(
            url(s, "/play/sync"), headers=auth(s), json={"months": ["2026-10"]}
        ).status_code
        == 400
    )
    assert (
        reports.read_snapshot(s.ws, s.product, "play", "2026-10", "country")["rows"][0][
            "acquisitions"
        ]
        == 12
    )


@pytest.mark.parametrize(
    "method,suffix,body",
    [
        ("PUT", "/play", {"enabled": False}),
        ("POST", "/play/sync", {"months": ["2026-10"]}),
    ],
)
def test_writes_require_live_role_csrf_origin_and_never_accept_head(
    state, method, suffix, body
):
    s = state
    seed(s)
    for headers in (
        auth(s, "viewer"),
        auth(s, "editor", Origin="https://evil.test"),
        auth(s, "editor", **{"X-Fpmeasure-CSRF": "bad"}),
    ):
        assert (
            s.client.request(
                method, url(s, suffix), headers=headers, json=body
            ).status_code
            == 403
        )
    s.accounts.set_member(s.owner, s.ws, s.editor, "viewer")
    assert (
        s.client.request(
            method, url(s, suffix), headers=auth(s, "editor"), json=body
        ).status_code
        == 403
    )
    head = s.client.request(
        "HEAD", url(s, suffix), headers=auth(s, "viewer"), json=body
    )
    assert head.status_code in ((200,) if suffix == "/play" else (404, 405))
    assert s.client.get(url(s), headers=auth(s)).json()["sources"][0]["enabled"] is True


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=true",
        "limit=1001",
        "limit=1&limit=2",
        "offset=-1",
        "bucket=private",
        "revision=1&revision=2",
    ],
)
def test_read_query_validation_is_bounded_and_rejects_ignored_or_duplicate_options(
    state, query
):
    s = state
    seed(s)
    assert (
        s.client.get(
            url(s, "/play/reports/2026-10/country") + "?" + query, headers=auth(s)
        ).status_code
        == 400
    )


@pytest.mark.parametrize(
    "body", [{"enabled": "false"}, {"enabled": False, "bucket": BUCKET}, {"enabled": 0}]
)
def test_enabled_input_is_strict_and_cannot_rebind_source(state, body):
    s = state
    seed(s)
    assert s.client.put(url(s, "/play"), headers=auth(s), json=body).status_code == 400


def test_http_mcp_reads_match_rest_and_scope_revocation_controls_all_new_tools(state):
    s = state
    seed(s)
    access = token(s, "editor")
    cases = [
        ("list_store_sources", {}, ""),
        ("list_store_reports", {"source_id": "play"}, "/play/reports"),
        ("list_store_sync_jobs", {"source_id": "play"}, "/play/jobs"),
        (
            "get_store_report",
            {"source_id": "play", "month": "2026-10", "breakdown": "country"},
            "/play/reports/2026-10/country",
        ),
    ]
    for name, args, suffix in cases:
        result = mcp(s, access, name, **args)
        assert result.status_code == 200 and not result.json()["result"].get(
            "isError"
        ), result.text
        payload = json.loads(result.json()["result"]["content"][0]["text"])
        assert payload == s.client.get(url(s, suffix), headers=auth(s)).json()
        assert mcp(s, access, name, **(args | {"product_id": s.foreign})).json()[
            "result"
        ]["isError"]
    for name, args in (
        ("request_store_sync", {"source_id": "play", "months": ["2026-10"]}),
        ("set_store_source_enabled", {"source_id": "play", "enabled": False}),
    ):
        result = mcp(s, access, name, **args).json()["result"]
        assert result["isError"] and "permission" in str(result).lower()
    writable = token(s, "editor", write=True)
    assert (
        not mcp(s, writable, "request_store_sync", source_id="play", months=["2026-10"])
        .json()["result"]
        .get("isError")
    )
    s.accounts.set_member(s.owner, s.ws, s.editor, "viewer")
    assert mcp(
        s, writable, "set_store_source_enabled", source_id="play", enabled=False
    ).json()["result"]["isError"]
    grant = s.grants.load_access(access).grant_id
    s.grants.revoke_grant(s.editor, grant)
    assert mcp(s, access, "list_store_sources").status_code == 401


def test_terminal_job_is_not_claimed_as_newly_queued_without_explicit_force(state):
    s = state
    _, jobs = seed(s)
    jobs.enqueue(s.ws, s.product, "play", ["2026-10"], ["country"])
    lease = jobs.claim(s.ws, s.product, "play")
    jobs.fail(lease, "permission_denied")
    response = s.client.post(
        url(s, "/play/sync"),
        headers=auth(s),
        json={"months": ["2026-10"], "breakdowns": ["country"]},
    )
    assert response.status_code == 202
    assert response.json()["status"] == "unchanged"
    assert response.json()["jobs"][0]["state"] == "failed"


def test_published_response_schemas_validate_real_provider_operations(state):
    s = state
    seed(s)
    schema = build_openapi()
    for method, suffix, body in [
        ("GET", "", None),
        ("GET", "/play", None),
        ("GET", "/play/reports", None),
        ("GET", "/play/reports/2026-10/country", None),
        ("POST", "/play/sync", {"months": ["2026-10"]}),
        ("GET", "/play/jobs", None),
        ("PUT", "/play", {"enabled": False}),
    ]:
        response = s.client.request(
            method,
            url(s, suffix, private=False),
            headers={"Authorization": "Bearer legacy-report-key"},
            json=body,
        )
        assert response.status_code in (200, 202), response.text
        path = url(s, suffix, private=False).replace(s.product, "{product_id}")
        path = path.replace("/play", "/{source_id}").replace(
            "/2026-10/country", "/{month}/{breakdown}"
        )
        model = schema["paths"][path][method.lower()]["responses"][
            str(response.status_code)
        ]["content"]["application/json"]["schema"]
        Draft202012Validator(model | {"components": schema["components"]}).validate(
            response.json()
        )


def test_missing_snapshot_distinguishes_invalid_and_foreign_requests(
    state,
):
    s = state
    seed(s)
    assert (
        s.client.get(
            url(s, "/play/reports/2026-09/country"), headers=auth(s)
        ).status_code
        == 404
    )
    assert (
        s.client.get(
            url(s, "/play/reports/bad-month/country"), headers=auth(s)
        ).status_code
        == 400
    )
    assert (
        s.client.get(
            url(s, "/play/reports/2026-09/country", product=s.foreign), headers=auth(s)
        ).status_code
        == 400
    )


def test_permission_delay_guidance_reaches_http_mcp_and_private_app(state):
    s = state
    _, jobs = seed(s)
    jobs.enqueue(s.ws, s.product, 'play', ['2026-10'], ['country'])
    jobs.fail(jobs.claim(s.ws, s.product, 'play'), 'permission_denied')
    private = s.client.get(url(s, '/play/jobs'), headers=auth(s)).json()['jobs'][0]
    response = mcp(s, token(s, 'viewer'), 'list_store_sync_jobs', source_id='play')
    payload = json.loads(response.json()['result']['content'][0]['text'])
    assert payload['jobs'][0]['guidance'] == private['guidance']
    assert 'may take time' in private['guidance']
    assert private['state'] == 'failed'
