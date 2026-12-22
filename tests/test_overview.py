"""One line per data source for accounts that already have apps."""

import pytest
from test_account_api import PREFIX, app_client, headers, new_workspace, signed_login  # noqa: F401

from fpmeasure.accounts import Accounts
from fpmeasure.overview import STALE_SECONDS, overview
from fpmeasure.service import Service

NOW = 1_800_000_000
TABLES = """
CREATE TABLE provider_sources (product_id, source_id, enabled, created_at);
CREATE TABLE provider_report_rows (product_id, source_id, day);
CREATE TABLE provider_sync_jobs (product_id, source_id, state, error_code, updated_at, last_success_at);
CREATE TABLE provider_workers (name, owner_hash, lease_until, heartbeat_at, state, next_run_at, error_code);
CREATE TABLE provider_worker_sources (product_id, source_id, worker_name, owner_hash);
CREATE TABLE app_store_sources (product_id, source_id, variant, granularity, enabled, created_at);
CREATE TABLE app_store_periods (product_id, source_id, period_start);
CREATE TABLE app_store_sync_jobs (product_id, source_id, state, error_code, updated_at);
CREATE TABLE app_store_worker (name, owner_hash, lease_until, heartbeat_at, state, next_run_at, error_code, sequence);
CREATE TABLE app_store_sync_state (product_id, source_id, state, error_code, last_success_at);
CREATE TABLE meta_ad_connections (product_id, created_at, updated_at, last_sync_at, last_status);
"""


@pytest.fixture
def account(tmp_path):
    service = Service(tmp_path / "overview.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner = accounts._account_for_verified_identity("https://id.example.test", "owner")["id"]
    workspace = accounts.create_workspace(owner, "Orbit Studio")
    product = service.create_product(
        workspace["id"], "orbit", "Orbit", android_package="com.example.orbit", ios_app_id="1234567890"
    )
    with service.db() as db:
        db.executescript(TABLES)
    return accounts, owner, product["id"]


def run(accounts, *statements):
    with accounts.service.db() as db:
        for sql, *values in statements:
            db.execute(sql, values)


def worker(table, state="waiting", lease=NOW + 60):
    extra = ",1" if table == "app_store_worker" else ""
    name = "app_store" if table == "app_store_worker" else "google_play"
    return (f"INSERT INTO {table} VALUES ('{name}','owner',{lease},{NOW},'{state}',NULL,NULL{extra})",)


def play(pid, *, enabled=1, created=NOW - 10 * 86400, success=NOW - 3600, state="succeeded", error=None, day="2027-01-08"):
    rows = [
        ("INSERT INTO provider_sources VALUES (?,'play',?,?)", pid, enabled, created),
        ("INSERT INTO provider_worker_sources VALUES (?,'play','google_play','owner')", pid),
        ("INSERT INTO provider_sync_jobs VALUES (?,'play',?,?,?,?)", pid, state, error, NOW - 60, success),
    ]
    if day:
        rows.append(("INSERT INTO provider_report_rows VALUES (?,'play',?)", pid, day))
    return rows


def apple(pid, source="daily", *, granularity="DAILY", enabled=1, success=NOW - 3600, state="ready", error=None, day="2027-01-13"):
    rows = [
        ("INSERT INTO app_store_sources VALUES (?,?,'detailed',?,?,?)", pid, source, granularity, enabled, NOW - 10 * 86400),
        ("INSERT INTO app_store_sync_state VALUES (?,?,?,?,?)", pid, source, state, error, success),
    ]
    if day:
        rows.append(("INSERT INTO app_store_periods VALUES (?,?,?)", pid, source, day))
    return rows


def meta(pid, status="ok", *, synced=NOW - 3600, saved=NOW - 5 * 86400, day="2027-01-14"):
    rows = [("INSERT INTO meta_ad_connections VALUES (?,?,?,?,?)", pid, saved, saved, synced, status)]
    if day:
        rows.append(("INSERT INTO spend VALUES (?,?,'meta','c','a','PL','PLN',1.5,2,'meta_ads','x','android')", pid, day))
    return rows


def connections(account, **options):
    accounts, owner, _ = account
    result = overview(accounts, owner, now=NOW, **options)
    return {c["provider"]: c for c in result["workspaces"][0]["products"][0]["connections"]}


def test_a_new_app_shows_each_source_as_not_connected(account):
    accounts, owner, product = account
    result = overview(accounts, owner, meta_ads=True, now=NOW)
    (workspace,) = result["workspaces"]
    assert (workspace["name"], workspace["role"]) == ("Orbit Studio", "owner")
    (app,) = workspace["products"]
    assert (app["id"], app["name"], app["links"]) == (product, "Orbit", 0)
    assert [(c["provider"], c["state"], c["through"], c["reason"]) for c in app["connections"]] == [
        ("google_play", "not_connected", None, None),
        ("app_store", "not_connected", None, None),
        ("meta_ads", "not_connected", None, None),
    ]
    assert "meta_ads" not in connections(account, meta_ads=False)


def test_tables_of_unused_features_may_be_absent(tmp_path):
    accounts = Accounts(Service(tmp_path / "bare.sqlite", "https://api.example.test"))
    owner = accounts._account_for_verified_identity("https://id.example.test", "owner")["id"]
    workspace = accounts.create_workspace(owner, "Bare")
    accounts.service.create_product(workspace["id"], "bare", "Bare", android_package="com.example.bare")
    (app,) = overview(accounts, owner, meta_ads=True, now=NOW)["workspaces"][0]["products"]
    assert [c["state"] for c in app["connections"]] == ["not_connected", "not_connected"]


def test_working_sources_show_their_last_day(account):
    accounts, _, pid = account
    run(accounts, worker("provider_workers"), worker("app_store_worker"), *play(pid), *apple(pid), *meta(pid))
    found = connections(account, meta_ads=True)
    assert {k: (v["state"], v["through"]) for k, v in found.items()} == {
        "google_play": ("ok", "2027-01-08"),
        "app_store": ("ok", "2027-01-13"),
        "meta_ads": ("ok", "2027-01-14"),
    }


def test_the_app_store_day_matches_the_report_rule(account):
    accounts, _, pid = account
    run(accounts, worker("app_store_worker"), *apple(pid),
        *apple(pid, "weekly", granularity="WEEKLY", enabled=0, day="2027-01-20"))
    assert connections(account)["app_store"] == {
        "provider": "app_store", "state": "ok", "through": "2027-01-13", "reason": None}
    run(accounts, ("CREATE TABLE app_store_total_days (product_id, family, day)",),
        ("INSERT INTO app_store_total_days VALUES (?,'downloads_total','2027-01-14')", pid),
        ("INSERT INTO app_store_total_days VALUES (?,'purchases_total','2027-01-15')", pid))
    assert connections(account)["app_store"]["through"] == "2027-01-14"


def test_a_source_without_a_report_waits(account):
    accounts, _, pid = account
    run(accounts, worker("provider_workers"), worker("app_store_worker"),
        *play(pid, created=NOW - 60, success=None, state="retry", error="report_not_ready", day=None),
        *apple(pid, day=None), *meta(pid, None, synced=None, saved=NOW - 60, day=None))
    assert {c["state"] for c in connections(account, meta_ads=True).values()} == {"waiting"}


def test_paused_sources_keep_their_last_day(account):
    accounts, _, pid = account
    run(accounts, *play(pid, enabled=0, success=NOW - 9 * STALE_SECONDS))
    assert connections(account)["google_play"] == {
        "provider": "google_play", "state": "paused", "through": "2027-01-08", "reason": None}


@pytest.mark.parametrize("options,reason", [
    (dict(state="failed", error="permission_denied"), "access"),
    (dict(state="failed", error="authentication"), "key"),
    (dict(state="failed", error="transport"), "import"),
    (dict(success=NOW - STALE_SECONDS - 1), "stopped"),
    (dict(success=None, day=None), "stopped"),
])
def test_google_play_problems_need_attention(account, options, reason):
    accounts, _, pid = account
    run(accounts, worker("provider_workers"), *play(pid, **options))
    found = connections(account)["google_play"]
    assert (found["state"], found["reason"]) == ("attention", reason)


def test_one_retry_after_a_recent_import_is_not_an_alarm(account):
    accounts, _, pid = account
    run(accounts, worker("provider_workers"), *play(pid, state="retry", error="transport"))
    assert connections(account)["google_play"]["state"] == "ok"


def test_a_stopped_worker_needs_attention(account):
    accounts, _, pid = account
    run(accounts, worker("provider_workers", lease=NOW - 1), worker("app_store_worker", state="stopped"),
        *play(pid), *apple(pid))
    assert {(c["state"], c["reason"]) for c in connections(account).values()} == {("attention", "stopped")}


@pytest.mark.parametrize("error,reason", [("permission", "access"), ("credential_configuration", "key"), ("rate_limited", "import")])
def test_app_store_discovery_errors_need_attention(account, error, reason):
    accounts, _, pid = account
    run(accounts, worker("app_store_worker"), *apple(pid, state="error", error=error))
    found = connections(account)["app_store"]
    assert (found["state"], found["reason"], found["through"]) == ("attention", reason, "2027-01-13")


@pytest.mark.parametrize("status,synced,reason", [
    ("authentication", NOW - 60, "key"), ("permission", NOW - 60, "access"),
    ("internal", NOW - 60, "import"), ("ok", NOW - STALE_SECONDS - 1, "stopped"), (None, None, "stopped")])
def test_meta_problems_need_attention(account, status, synced, reason):
    accounts, _, pid = account
    run(accounts, *meta(pid, status, synced=synced))
    found = connections(account, meta_ads=True)["meta_ads"]
    assert (found["state"], found["reason"], found["through"]) == ("attention", reason, "2027-01-14")


def test_links_count_only_live_campaigns(account):
    accounts, owner, pid = account
    run(accounts, *[("INSERT INTO links VALUES (?,?,?,'n','meta','PL','a','t',?,?,'2027-01-01')", str(i), pid, str(i), test, archived)
                    for i, (test, archived) in enumerate([(0, 0), (0, 0), (1, 0), (0, 1)])])
    assert overview(accounts, owner, now=NOW)["workspaces"][0]["products"][0]["links"] == 2


def test_the_route_needs_a_session_and_shows_only_own_workspaces(app_client):  # noqa: F811
    client, _, provider = app_client
    assert client.get(PREFIX + "/overview", headers=headers()).status_code == 401
    first = signed_login(client, provider)
    workspace = new_workspace(client, first)
    auth = headers(first, **{"X-Fpmeasure-Workspace": workspace["id"]})
    product = client.post(PREFIX + "/products", headers=auth, json={
        "slug": "orbit-notes", "name": "Orbit Notes", "android_package": "com.example.orbit"}).json()
    body = client.get(PREFIX + "/overview", headers=headers(first)).json()
    assert [w["products"][0]["id"] for w in body["workspaces"]] == [product["id"]]
    second = signed_login(client, provider, "customer-456")
    assert client.get(PREFIX + "/overview", headers=headers(second)).json() == {"workspaces": []}
