"""Apple report parity through authenticated REST, app routes and HTTP MCP.

Providers, accounts and reports are synthetic; storage and authorization are real.
"""

import json

import pytest
from jsonschema import Draft202012Validator
from test_app_store_reports import APP, payload, row
from test_store_report_api import auth, mcp, token
from test_store_report_api import state as state

from fpmeasure.app_store_jobs import AppleJobs
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.public_contracts import build_openapi


@pytest.fixture
def apple(state):
    with state.service.db() as db:
        for product in (state.product, state.foreign):
            db.execute(
                "UPDATE products SET config=json_set(config,'$.ios_app_id',?) "
                "WHERE id=?",
                (APP, product),
            )
    return state


def url(s, suffix="", *, private=True, product=None):
    prefix = "/internal/app" if private else "/v1"
    return f"{prefix}/products/{product or s.product}/app-store-sources{suffix}"


def freeze_auth_session_clock(s):
    # Authentication intentionally refreshes idle time. Keep that clock fixed
    # when asserting that a report read cannot mutate the complete database.
    with s.service.db() as db:
        timestamp = db.execute(
            "SELECT last_seen_at FROM account_sessions WHERE account_id=?", (s.owner,)
        ).fetchone()[0]
    s.accounts.clock = lambda: timestamp


def seed(s, *, jobs=True):
    reports = AppStoreReports(s.service)
    for workspace, product in ((s.ws, s.product), (s.other, s.foreign)):
        reports.bind(
            workspace,
            product,
            "apple",
            APP,
            "private-request",
            "private-report",
            variant="detailed",
            granularity="DAILY",
        )
        reports.replace_instance(
            workspace,
            product,
            "apple",
            segments={
                "part-1": payload(
                    [
                        row(**{"Campaign": "launch", "Counts": "8"}),
                        row(
                            **{
                                "Download Type": "Redownload",
                                "Campaign": "other",
                                "Counts": "",
                            }
                        ),
                    ],
                    detailed=True,
                )
            },
            expected_segment_ids=["part-1"],
            instance_id="instance-1",
            processing_date="2026-11-01",
            retrieved_at=1793577600,
            expected_binding_revision=1,
        )
    if jobs:
        queue = AppleJobs(reports)
        queue.enqueue(
            s.ws,
            s.product,
            "apple",
            [
                dict(
                    instance_id="instance-2",
                    processing_date="2026-11-02",
                    granularity="DAILY",
                ),
                dict(
                    instance_id="instance-3",
                    processing_date="2026-11-02",
                    granularity="DAILY",
                ),
            ],
            expected_binding_revision=1,
        )
    return reports


def test_read_before_configuration_never_initializes_apple_tables(apple):
    s = apple
    assert s.client.get(url(s), headers=auth(s, "viewer")).json() == {
        "sources": [],
        "next_after": None,
    }
    assert s.client.get(url(s, private=False)).status_code == 401
    with s.service.db() as db:
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE 'app_store_%'"
        ).fetchall()
    assert (
        s.client.get(url(s, product=s.foreign), headers=auth(s, "viewer")).status_code
        == 400
    )


CASES = [
    ("list_app_store_sources", {}, ""),
    ("get_app_store_source", {"source_id": "apple"}, "/apple"),
    ("list_app_store_periods", {"source_id": "apple"}, "/apple/periods"),
    (
        "get_app_store_period",
        {"source_id": "apple", "period_start": "2026-10-30"},
        "/apple/periods/2026-10-30",
    ),
    ("list_app_store_sync_jobs", {"source_id": "apple"}, "/apple/jobs"),
]


@pytest.mark.parametrize("name,args,suffix", CASES)
def test_all_reads_match_across_rest_private_and_mcp_and_preserve_isolation(
    apple, name, args, suffix
):
    s = apple
    seed(s)
    access = token(s, "viewer")
    private = s.client.get(url(s, suffix), headers=auth(s, "viewer"))
    rest = s.client.get(
        url(s, suffix, private=False),
        headers={"Authorization": "Bearer legacy-report-key"},
    )
    result = mcp(s, access, name, **args).json()["result"]
    assert private.status_code == rest.status_code == 200, private.text
    assert not result.get("isError"), result
    assert json.loads(result["content"][0]["text"]) == private.json() == rest.json()
    assert (
        private.headers["cache-control"] == rest.headers["cache-control"] == "no-store"
    )
    for secret in (
        "private-request",
        "private-report",
        "ciphertext",
        "credential_revision",
        "lease_hash",
        "owner_hash",
        "private_key",
        s.foreign,
    ):
        assert secret not in private.text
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
    assert mcp(s, access, name, **(args | {"product_id": s.foreign})).json()["result"][
        "isError"
    ]
    s.accounts.remove_member(s.owner, s.ws, s.viewer)
    assert s.client.get(url(s, suffix), headers=auth(s, "viewer")).status_code == 403
    assert mcp(s, access, name, **args).status_code == 401


def test_period_pages_keep_null_counts_types_privacy_and_processing_revision(apple):
    s = apple
    reports = seed(s)
    path = url(s, "/apple/periods/2026-10-30")
    first = s.client.get(path + "?limit=1", headers=auth(s)).json()
    assert first["source"]["privacy"] == "thresholded_and_noised"
    assert first["source"]["granularity"] == "DAILY"
    assert first["snapshot"]["metric"] == "app_store_download_events"
    assert first["snapshot"]["processing_date"] == "2026-11-01"
    assert first["snapshot"]["completeness"] == "not_asserted"
    second = s.client.get(path + "?offset=1&revision=1", headers=auth(s)).json()
    rows = first["rows"] + second["rows"]
    assert {r["count"] for r in rows} == {8, None}
    assert {r["download_type"] for r in rows} == {"first_time_download", "redownload"}
    assert first["next_offset"] == 1 and second["next_offset"] is None
    assert s.client.get(path + "?offset=1", headers=auth(s)).status_code == 400
    reports.replace_instance(
        s.ws,
        s.product,
        "apple",
        segments={"part-1": payload([row()], detailed=True)},
        expected_segment_ids=["part-1"],
        instance_id="correction-1",
        processing_date="2026-11-02",
        retrieved_at=1793664000,
        expected_binding_revision=1,
    )
    assert (
        s.client.get(path + "?offset=1&revision=1", headers=auth(s)).status_code == 400
    )
    assert s.service.report(s.ws, s.product)["totals"]["installs"] is None


def test_source_and_job_cursors_and_unconfigured_queue_are_explicit(apple):
    s = apple
    reports = seed(s, jobs=False)
    assert s.client.get(url(s, "/apple/jobs"), headers=auth(s)).json() == {
        "jobs": [],
        "next_before": None,
        "queue_state": "not_configured",
    }
    reports.bind(s.ws, s.product, "z-apple", APP, "req", "report")
    page = s.client.get(url(s) + "?limit=1", headers=auth(s)).json()
    assert [r["source_id"] for r in page["sources"]] == ["apple"]
    assert page["next_after"] == "apple"
    following = s.client.get(url(s) + "?after=apple&limit=1", headers=auth(s)).json()
    assert [r["source_id"] for r in following["sources"]] == ["z-apple"] and following[
        "next_after"
    ] is None
    queue = AppleJobs(reports)
    queue.enqueue(
        s.ws,
        s.product,
        "apple",
        [
            dict(instance_id=i, processing_date="2026-11-02", granularity="DAILY")
            for i in ("a", "b")
        ],
        expected_binding_revision=1,
    )
    page = s.client.get(url(s, "/apple/jobs") + "?limit=1", headers=auth(s)).json()
    assert page["queue_state"] == "ready" and page["jobs"][0]["instance_id"] == "b"
    cursor = page["next_before"]
    following = s.client.get(
        url(s, "/apple/jobs"),
        headers=auth(s),
        params={
            "limit": 1,
            "before_processing_date": cursor["processing_date"],
            "before_instance_id": cursor["instance_id"],
        },
    ).json()
    assert (
        following["jobs"][0]["instance_id"] == "a" and following["next_before"] is None
    )


@pytest.mark.parametrize(
    "suffix,query",
    [
        ("", "limit=0"),
        ("", "limit=1001"),
        ("", "limit=true"),
        ("", "limit=1&limit=2"),
        ("", "after=../other"),
        ("/apple", "credential=true"),
        ("/apple/periods", "before=2026-02-30"),
        ("/apple/periods", "before=x&before=y"),
        ("/apple/periods/2026-10-30", "offset=-1"),
        ("/apple/periods/2026-10-30", "revision=0"),
        ("/apple/jobs", "before_instance_id=a"),
        ("/apple/jobs", "before_processing_date=2026-11-02"),
        ("/apple/jobs", "before_processing_date=x&before_instance_id=a"),
    ],
)
def test_queries_are_bounded_strict_and_never_ignore_unknown_fields(
    apple, suffix, query
):
    seed(apple)
    assert (
        apple.client.get(
            url(apple, suffix) + "?" + query, headers=auth(apple)
        ).status_code
        == 400
    )


def test_missing_period_archival_and_paused_history(apple):
    s = apple
    reports = seed(s)
    assert (
        s.client.get(url(s, "/apple/periods/2026-10-29"), headers=auth(s)).status_code
        == 404
    )
    assert (
        s.client.get(url(s, "/apple/periods/bad-date"), headers=auth(s)).status_code
        == 400
    )
    reports.set_enabled(s.ws, s.product, "apple", False)
    saved = s.client.get(url(s, "/apple/periods/2026-10-30"), headers=auth(s, "viewer"))
    assert saved.status_code == 200 and saved.json()["source"]["enabled"] is False
    s.service.archive_product(s.ws, s.product)
    for _, _, suffix in CASES:
        assert s.client.get(url(s, suffix), headers=auth(s)).status_code == 400


def test_public_schemas_describe_actual_apple_responses(apple):
    s = apple
    seed(s)
    schema = build_openapi()
    for _, _, suffix in CASES:
        response = s.client.get(
            url(s, suffix, private=False),
            headers={"Authorization": "Bearer legacy-report-key"},
        )
        assert response.status_code == 200, response.text
        path = (
            url(s, suffix, private=False)
            .replace(s.product, "{product_id}")
            .replace("/apple/", "/{source_id}/")
        )
        if suffix == "/apple":
            path = path.removesuffix("/apple") + "/{source_id}"
        path = path.replace("/2026-10-30", "/{period_start}")
        model = schema["paths"][path]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        Draft202012Validator(model | {"components": schema["components"]}).validate(
            response.json()
        )


def test_period_cursor_and_negative_noise_are_retained_without_synthetic_totals(apple):
    s = apple
    reports = seed(s)
    reports.replace_instance(
        s.ws,
        s.product,
        "apple",
        segments={
            "part-1": payload(
                [row(**{"Date": "2026-10-31", "Counts": "-2"})], detailed=True
            )
        },
        expected_segment_ids=["part-1"],
        instance_id="later",
        processing_date="2026-11-02",
        retrieved_at=1793664000,
        expected_binding_revision=1,
    )
    first = s.client.get(url(s, "/apple/periods") + "?limit=1", headers=auth(s)).json()
    assert (
        first["periods"][0]["period_start"] == "2026-10-31"
        and first["next_before"] == "2026-10-31"
    )
    second = s.client.get(
        url(s, "/apple/periods") + "?limit=1&before=2026-10-31", headers=auth(s)
    ).json()
    assert (
        second["periods"][0]["period_start"] == "2026-10-30"
        and second["next_before"] is None
    )
    value = s.client.get(url(s, "/apple/periods/2026-10-31"), headers=auth(s)).json()
    assert value["rows"][0]["count"] == -2
    assert not {"installs", "revenue", "roas"} & value.keys()


def test_all_reads_are_side_effect_free_and_no_control_methods_are_exposed(apple):
    s = apple
    seed(s)
    freeze_auth_session_clock(s)
    with s.service.db() as db:
        before = list(db.iterdump())
    for _, _, suffix in CASES:
        assert s.client.get(url(s, suffix), headers=auth(s)).status_code == 200
        assert s.client.head(url(s, suffix), headers=auth(s)).status_code == 200
        for method in ("POST", "PUT", "DELETE"):
            assert s.client.request(
                method, url(s, suffix), headers=auth(s)
            ).status_code in (404, 405)
    with s.service.db() as db:
        assert list(db.iterdump()) == before


def test_identity_change_and_explicit_grant_revocation_fail_closed(apple):
    s = apple
    seed(s)
    access = token(s, "viewer")
    grant = s.grants.load_access(access).grant_id
    s.grants.revoke_grant(s.viewer, grant)
    for name, args, _ in CASES:
        assert mcp(s, access, name, **args).status_code == 401
    with s.service.db() as db:
        db.execute(
            "UPDATE products SET config=json_set(config,'$.ios_app_id','99999999') "
            "WHERE id=?",
            (s.product,),
        )
    for _, _, suffix in CASES:
        assert s.client.get(url(s, suffix), headers=auth(s)).status_code == 400


@pytest.mark.parametrize(
    "name,args",
    [
        ("list_app_store_sources", {"limit": True}),
        (
            "get_app_store_period",
            {"source_id": "apple", "period_start": "2026-10-30", "revision": True},
        ),
        (
            "list_app_store_sync_jobs",
            {
                "source_id": "apple",
                "before_processing_date": "2026-11-02",
                "before_instance_id": "../other",
            },
        ),
    ],
)
def test_mcp_argument_types_and_job_cursor_are_strict(apple, name, args):
    seed(apple)
    result = mcp(apple, token(apple, "viewer"), name, **args).json()["result"]
    assert result["isError"]


def test_partial_storage_is_error_without_silent_repair(apple):
    s = apple
    freeze_auth_session_clock(s)
    with s.service.db() as db:
        db.execute(
            "CREATE VIEW app_store_sources AS SELECT 'not-a-source' AS source_id"
        )
        before = list(db.iterdump())
    response = s.client.get(url(s), headers=auth(s))
    assert response.status_code == 400 and response.json() == {
        "error": "Apple report storage is not configured"
    }
    with s.service.db() as db:
        assert list(db.iterdump()) == before
