"""Optional Google Analytics connection: Android first opens per campaign link, usually the next day.

Google Play reports arrive days late. An app that already uses Google Analytics
records the same link's campaign at the first open, so its owner may let
InstallTally read that one number. It stays an early count: Google Play's number
replaces it, the two are never added, and nothing but the app's own campaign
links is ever requested from Google.
"""

import asyncio
import json
import sqlite3
import time
from datetime import UTC, date, datetime

import httpx
import pytest
from test_google_play_download import TOKEN_URI, response
from test_managed_play_download import IAM, PROJECT, TARGET
from test_play_connections import BUCKET, keys, private_key  # noqa: F401
from test_store_results import play as play_rows

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.analytics_connections import AnalyticsConnections, AnalyticsRuntime
from fpmeasure.connectors.google_analytics import AnalyticsError, GoogleAnalyticsReader
from fpmeasure.managed_play_readers import ManagedPlayReaders
from fpmeasure.mcp_server import build_mcp
from fpmeasure.overview import overview
from fpmeasure.play_connections import PlayConnections
from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports

PROPERTY = "123456789"
REPORT = f"https://analyticsdata.googleapis.com/v1beta/properties/{PROPERTY}:runReport"
SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
EMAIL = "reader@fixture-project.iam.gserviceaccount.com"
NOW = int(datetime(2026, 12, 16, 12, 0, tzinfo=UTC).timestamp())


@pytest.fixture
def info(private_key):  # noqa: F811
    return {"type": "service_account", "client_email": EMAIL, "private_key": private_key,
            "private_key_id": "key-1", "token_uri": TOKEN_URI}


def report(rows=(), **changes):
    body = {
        "dimensionHeaders": [{"name": "date"}, {"name": "firstUserCampaignName"}],
        "metricHeaders": [{"name": "newUsers", "type": "TYPE_INTEGER"}],
        "metadata": {"currencyCode": "PLN", "timeZone": "Europe/Warsaw"},
        "kind": "analyticsData#runReport",
    }
    if rows:
        body |= {"rowCount": len(rows), "rows": [
            {"dimensionValues": [{"value": day}, {"value": campaign}], "metricValues": [{"value": users}]}
            for day, campaign, users in rows]}
    return body | changes


class Google:
    """The token endpoint and the Analytics Data API, over a synthetic transport."""

    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def handle(self, request):
        self.requests.append(request)
        if str(request.url) == TOKEN_URI:
            return response(200, json_body={"access_token": "fixture-token", "expires_in": 3600, "token_type": "Bearer"})
        if str(request.url) == IAM:
            assert json.loads(request.content)["scope"] == [SCOPE]
            return response(200, json_body={"accessToken": "fixture-token", "expireTime": datetime.fromtimestamp(
                time.time() + 3000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")})
        assert str(request.url) == REPORT and request.method == "POST"
        assert request.headers["authorization"] == "Bearer fixture-token"
        status, body = self.answers.pop(0)
        return response(status, json_body=body)

    def reader(self, info):  # noqa: F811
        return GoogleAnalyticsReader(info, transport=httpx.MockTransport(self.handle))


# --- Reading from Google ---------------------------------------------------


def test_only_android_first_opens_of_the_named_campaigns_are_requested(info):
    google = Google((200, report([("20261214", "fp_a", "3"), ("20261215", "fp_a", "31")])))
    result = google.reader(info).first_opens(PROPERTY, ["fp_a", "fp_b"], date(2026, 12, 12), date(2026, 12, 15))
    assert result == {"time_zone": "Europe/Warsaw", "rows": [
        {"day": "2026-12-14", "campaign": "fp_a", "users": 3}, {"day": "2026-12-15", "campaign": "fp_a", "users": 31}]}
    body = json.loads(google.requests[-1].content)
    assert body["dateRanges"] == [{"startDate": "2026-12-12", "endDate": "2026-12-15"}]
    assert [d["name"] for d in body["dimensions"]] == ["date", "firstUserCampaignName"]
    assert [m["name"] for m in body["metrics"]] == ["newUsers"]
    assert body["dimensionFilter"] == {"andGroup": {"expressions": [
        {"filter": {"fieldName": "platform", "stringFilter": {"matchType": "EXACT", "value": "Android"}}},
        {"filter": {"fieldName": "firstUserCampaignName", "inListFilter": {"values": ["fp_a", "fp_b"], "caseSensitive": True}}}]}}


def test_a_report_without_rows_is_empty_not_an_error(info):
    result = Google((200, report())).reader(info).first_opens(PROPERTY, ["fp_a"], date(2026, 12, 15), date(2026, 12, 15))
    assert result == {"time_zone": "Europe/Warsaw", "rows": []}


def disabled(reason):
    return {"error": {"code": 403, "message": "PRIVATE_CANARY", "status": "PERMISSION_DENIED", "details": [
        {"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason, "domain": "googleapis.com"}]}}


@pytest.mark.parametrize("status, body, code", [
    (403, disabled("SERVICE_DISABLED"), "api_disabled"),
    (403, {"error": {"code": 403, "message": "PRIVATE_CANARY", "status": "PERMISSION_DENIED"}}, "permission_denied"),
    (403, ["PRIVATE_CANARY"], "permission_denied"),
    (401, {}, "authentication"),
    (429, {}, "provider_unavailable"),
    (500, {}, "provider_unavailable"),
    (302, {}, "invalid_response"),
])
def test_google_errors_become_codes_without_their_text(info, status, body, code):
    with pytest.raises(AnalyticsError) as error:
        Google((status, body)).reader(info).first_opens(PROPERTY, ["fp_a"], date(2026, 12, 15), date(2026, 12, 15))
    assert error.value.code == code and "CANARY" not in str(error.value)


@pytest.mark.parametrize("body", [
    report([("2026-12-15", "fp_a", "3")]),  # not Google's day format
    report([("20261215", "fp_a", "-3")]),
    report([("20261215", "someone_else", "3")]),  # never asked for
    report([("20261215", "fp_a", "3"), ("20261215", "fp_a", "4")]),
    report([("20261220", "fp_a", "3")]),  # outside the requested days
    report([("20261215", "fp_a", "3")], rowCount=2),  # more rows than were sent
    report(metadata={}),
    report(dimensionHeaders=[{"name": "firstUserCampaignName"}, {"name": "date"}]),
])
def test_an_unexpected_report_is_refused_whole(info, body):
    with pytest.raises(AnalyticsError, match="invalid_response"):
        Google((200, body)).reader(info).first_opens(PROPERTY, ["fp_a"], date(2026, 12, 15), date(2026, 12, 15))


# --- The connection --------------------------------------------------------


@pytest.fixture
def state(tmp_path, info):
    service = Service(tmp_path / "analytics.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, viewer = [accounts._account_for_verified_identity("https://id.example.test", s)["id"] for s in ("owner", "viewer")]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    accounts.set_member(owner, ws, viewer, "viewer")
    pid = service.create_product(ws, "orbit", "Orbit", android_package="com.example.orbit", ios_app_id="123456789",
                                 apple_provider_token="12345")["id"]
    calls, answers = [], {"time_zone": "Europe/Warsaw"}

    class Reader:
        def __init__(self, credential):
            GoogleAnalyticsReader(credential)  # the real key check
            self.email = credential["client_email"]

        def first_opens(self, property_id, campaigns, since, until):
            calls.append((self.email, property_id, campaigns, since.isoformat(), until.isoformat()))
            if "error" in answers:
                raise AnalyticsError(answers["error"])
            return {"time_zone": answers["time_zone"], "rows": [
                r for r in answers.get("rows", []) if r["campaign"] in campaigns and since.isoformat() <= r["day"] <= until.isoformat()]}

    clock = [NOW]
    play = PlayConnections(accounts, keys(), clock=lambda: clock[0])
    connections = AnalyticsConnections(accounts, play.keys, play=play, clock=lambda: clock[0], reader_factory=Reader)
    return dict(service=service, accounts=accounts, play=play, connections=connections, owner=owner, viewer=viewer, ws=ws,
                pid=pid, info=info, calls=calls, answers=answers, clock=clock)


def connect(s, **changes):
    args = dict(property_id=PROPERTY, credentials=s["info"], expected_revision=0) | changes
    return s["connections"].connect(s["owner"], s["ws"], s["pid"], **args)


def get(s):
    return s["connections"].get(s["owner"], s["ws"], s["pid"])


def campaign(s, name="pl_android", *, created="2026-12-12", **kwargs):
    link = s["service"].create_link(s["ws"], s["pid"], name, "meta", "PL", "a", **kwargs)
    with s["service"].db() as db:
        db.execute("UPDATE links SET created_at=? WHERE id=?", (created + "T08:00:00+00:00", link["id"]))
    return link


def opens(day, link, users):
    return {"day": day, "campaign": link["campaign_token"], "users": users}


def spend(s, link, days, platform="android"):
    s["service"].import_spend(s["ws"], s["pid"], [
        {"day": day, "channel": "meta", "campaign": link["campaign_token"], "ad": "1", "country": "PL", "currency": "PLN",
         "spend": amount, "clicks": 1, "platform": platform} for day, amount in days], "meta_ads")


def economics(s, link, platform="android", **dates):
    results = s["service"].report(s["ws"], s["pid"], **dates)["link_results"]
    return next(r for r in results if r["link_id"] == link["id"])["economics"][platform]


def test_an_uploaded_key_is_checked_encrypted_and_never_returned(state):
    public = connect(state)
    assert public == {"connected": True, "property_id": PROPERTY, "reader": "own_key", "reader_email": EMAIL, "revision": 1,
                      "last_sync_at": None, "last_status": None, "through": None, "first_opens": 0, "campaigns": 0,
                      "google_play_reader": None}
    assert state["calls"] == [(EMAIL, PROPERTY, ["fp_"], "2026-12-15", "2026-12-15")]  # a check that reads no campaign
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT * FROM analytics_connections").fetchone()
    stored = b"".join(v if isinstance(v, bytes) else str(v).encode() for v in raw)
    assert b"PRIVATE KEY" not in stored and "PRIVATE KEY" not in json.dumps(get(state))


def test_the_google_play_reader_can_be_used_again_without_a_second_key(state):
    with pytest.raises(ServiceError, match="service account"):
        connect(state, credentials=None)  # nothing is saved for Google Play yet
    state["play"].connect(state["owner"], state["ws"], state["pid"], "play", BUCKET, state["info"])
    assert get(state)["google_play_reader"] == {"email": EMAIL, "managed": False}
    public = connect(state, credentials=None)
    assert (public["reader"], public["reader_email"]) == ("google_play", EMAIL)
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT ciphertext FROM analytics_connections").fetchone()
    assert raw == (None,)  # no copy of the key


def test_a_managed_google_play_reader_reads_analytics_with_its_own_identity(state, info):
    google = Google((200, report()), (200, report()))

    class Reader(GoogleAnalyticsReader):
        def __init__(self, credential, **kwargs):
            super().__init__(credential, transport=httpx.MockTransport(google.handle), **kwargs)

    operator = info | {"client_email": f"operator@{PROJECT}.iam.gserviceaccount.com"}
    binding = dict(workspace=state["ws"], product_id=state["pid"], source_id="play", bucket=BUCKET, target_email=TARGET)
    play = PlayConnections(state["accounts"], keys(), clock=lambda: NOW, managed_readers=ManagedPlayReaders(operator, PROJECT, [binding]))
    play.connect_managed(state["owner"], state["ws"], state["pid"], "play", BUCKET)
    state["connections"] = AnalyticsConnections(state["accounts"], play.keys, play=play, clock=lambda: NOW, reader_factory=Reader)
    public = connect(state, credentials=None)
    assert (public["reader"], public["reader_email"], public["google_play_reader"]) == (
        "google_play", TARGET, {"email": TARGET, "managed": True})
    assert [str(r.url) for r in google.requests] == [TOKEN_URI, IAM, REPORT]


def test_only_the_owner_manages_the_connection_and_stale_forms_are_rejected(state):
    for call in (lambda: state["connections"].get(state["viewer"], state["ws"], state["pid"]),
                 lambda: state["connections"].connect(state["viewer"], state["ws"], state["pid"], property_id=PROPERTY,
                                                      credentials=state["info"], expected_revision=0)):
        with pytest.raises(PermissionDenied):
            call()
    connect(state)
    with pytest.raises(ServiceError, match="reload"):
        connect(state)
    assert connect(state, expected_revision=1)["revision"] == 2


@pytest.mark.parametrize("change", [
    {"property_id": "G-ABC1234567"}, {"property_id": "properties/123"}, {"property_id": ""}, {"property_id": 123456789},
    {"credentials": {"type": "service_account"}}, {"credentials": {"type": "installtally_managed", "target_email": TARGET}},
    {"expected_revision": True},
])
def test_wrong_input_stores_nothing_and_asks_google_nothing(state, change):
    with pytest.raises(ServiceError):
        connect(state, **change)
    assert get(state)["connected"] is False and state["calls"] == []


@pytest.mark.parametrize("code, message", [
    ("api_disabled", "Google Analytics Data API"), ("permission_denied", "Viewer"), ("authentication", "key"),
    ("network", "try again"),
])
def test_a_refusal_by_google_says_what_to_fix_and_stores_nothing(state, code, message):
    state["answers"]["error"] = code
    with pytest.raises(ServiceError, match=message):
        connect(state)
    assert get(state)["connected"] is False


# --- The daily import ------------------------------------------------------


def test_the_first_import_starts_with_the_oldest_link_and_later_ones_refresh_recent_days(state):
    first, second = campaign(state, created="2026-12-01"), campaign(state, "pl_second", created="2026-12-14")
    test = campaign(state, "test", created="2026-11-01", test_mode=True)
    connect(state)
    state["calls"].clear()
    state["answers"]["rows"] = [opens("2026-12-05", first, 9), opens("2026-12-15", first, 20), opens("2026-12-15", second, 4)]
    assert state["connections"].sync_all() == {"connections": 1, "rows": 3, "errors": 0}
    (call,) = state["calls"]
    assert call[2] == sorted([first["campaign_token"], second["campaign_token"]]) and test["campaign_token"] not in call[2]
    # From the day before the oldest link, which west of Greenwich can be its first day, through
    # yesterday: today is still counting.
    assert call[3:] == ("2026-11-30", "2026-12-15")
    public = get(state)
    assert (public["last_status"], public["through"], public["first_opens"], public["campaigns"]) == ("ok", "2026-12-15", 33, 2)

    state["clock"][0] += 86400
    state["answers"]["rows"] = [opens("2026-12-15", first, 24), opens("2026-12-16", first, 7)]
    state["connections"].sync_all()
    # Google corrects recent days, so they are replaced. Older days stay.
    assert state["calls"][-1][3:] == ("2026-12-12", "2026-12-16")
    assert get(state)["first_opens"] == 9 + 24 + 7


def test_yesterday_follows_the_time_zone_of_the_property(state):
    link = campaign(state)
    state["answers"]["time_zone"] = "Pacific/Auckland"
    connect(state)
    state["connections"].sync_all()
    assert state["calls"][-1][4] == "2026-12-16"  # it is already 17 December there
    state["answers"]["time_zone"] = "Not/AZone"
    state["clock"][0] += 86400
    state["connections"].sync_all()
    assert get(state)["last_status"] == "ok" and link


def test_a_failed_import_is_recorded_and_keeps_the_numbers(state):
    link = campaign(state)
    connect(state)
    state["answers"]["rows"] = [opens("2026-12-15", link, 20)]
    state["connections"].sync_all()
    state["answers"]["error"] = "permission_denied"
    assert state["connections"].sync_all() == {"connections": 1, "rows": 0, "errors": 1}
    public = get(state)
    assert (public["last_status"], public["through"], public["first_opens"]) == ("permission_denied", "2026-12-15", 20)


def test_a_removed_google_play_key_stops_the_shared_reader(state):
    campaign(state)
    state["play"].connect(state["owner"], state["ws"], state["pid"], "play", BUCKET, state["info"])
    connect(state, credentials=None)
    state["play"].disconnect(state["owner"], state["ws"], state["pid"], "play", expected_revision=1)
    assert state["connections"].sync_all()["errors"] == 1
    assert get(state)["last_status"] == "credential_configuration"


def other(info, name="other"):
    return info | {"client_email": f"{name}@fixture-project.iam.gserviceaccount.com"}


def test_the_shown_reader_is_the_one_that_reads_after_the_google_play_key_is_replaced(state):
    campaign(state)
    args = (state["owner"], state["ws"], state["pid"], "play", BUCKET)
    state["play"].connect(*args, state["info"])
    connect(state, credentials=None)
    state["play"].connect(*args, other(state["info"]), expected_revision=1)
    state["connections"].sync_all()
    assert get(state)["reader_email"] == state["calls"][-1][0] == other(state["info"])["client_email"]


def test_saving_without_a_file_keeps_an_uploaded_key(state):
    link = campaign(state)
    connect(state)
    state["play"].connect(state["owner"], state["ws"], state["pid"], "play", BUCKET, other(state["info"]))
    moved = connect(state, credentials=None, property_id="987654321", expected_revision=1)
    assert (moved["reader"], moved["reader_email"], moved["property_id"]) == ("own_key", EMAIL, "987654321")
    assert state["connections"].sync_all()["errors"] == 0
    assert state["calls"][-1][:3] == (EMAIL, "987654321", [link["campaign_token"]])
    with pytest.raises(ServiceError, match="reload"):
        connect(state, credentials=None, expected_revision=1)
    # Once disconnected, the uploaded key is gone and the Google Play account is the one at hand.
    state["connections"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=2)
    assert connect(state, credentials=None, expected_revision=3)["reader"] == "google_play"


def test_a_failure_that_cannot_be_recorded_does_not_stop_the_other_apps(state, monkeypatch):
    connect(state)
    campaign(state)
    second = state | {"pid": state["service"].create_product(state["ws"], "two", "Two", android_package="com.example.two")["id"]}
    connect(second)
    campaign(second)
    real, locked, read = state["service"].db, [], state["connections"]._reader

    def broken_once(row):
        if not locked:
            locked.append(True)
            raise AnalyticsError("permission_denied")
        return read(row)

    def db():
        if locked == [True]:
            locked.append(False)
            raise sqlite3.OperationalError("database is locked")
        return real()

    monkeypatch.setattr(state["connections"], "_reader", broken_once)
    monkeypatch.setattr(state["service"], "db", db)
    assert state["connections"].sync_all() == {"connections": 2, "rows": 0, "errors": 1}
    assert sorted(str(get(s)["last_status"]) for s in (state, second)) == ["None", "ok"]


def test_another_property_starts_over_and_disconnecting_keeps_the_numbers(state):
    link = campaign(state)
    connect(state)
    state["answers"]["rows"] = [opens("2026-12-15", link, 20)]
    state["connections"].sync_all()
    public = state["connections"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
    assert (public["connected"], public["revision"], public["first_opens"]) == (False, 2, 20)
    assert sqlite3.connect(state["service"].db_path).execute("SELECT ciphertext, nonce FROM analytics_connections").fetchone() == (None, None)
    assert state["connections"].sync_all() == {"connections": 0, "rows": 0, "errors": 0}
    assert connect(state, expected_revision=2)["first_opens"] == 20
    moved = connect(state, property_id="987654321", expected_revision=3)
    assert (moved["first_opens"], moved["through"]) == (0, None)


def test_a_change_during_an_import_wins(state):
    link = campaign(state)
    connect(state)
    state["answers"]["rows"] = [opens("2026-12-15", link, 20)]
    real = state["connections"].service.list_links

    def disconnect_meanwhile(*args):
        state["connections"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
        return real(*args)

    state["service"].list_links = disconnect_meanwhile
    state["connections"].sync_all()
    assert get(state)["first_opens"] == 0


def test_the_runtime_reports_itself_by_name(state):
    lines = []
    assert AnalyticsRuntime(state["connections"], 3600, log=lines.append).step() == {
        "event": "google_analytics", "status": "ok", "connections": 0, "rows": 0, "errors": 0}


# --- What the report shows -------------------------------------------------


def test_first_opens_fill_the_gap_until_google_play_reports_the_link(state):
    link = campaign(state)
    spend(state, link, [("2026-12-14", 40.0), ("2026-12-15", 60.0), ("2026-12-16", 50.0)])
    assert economics(state, link)["cpi_status"] == "installs_unknown"
    connect(state)
    state["answers"]["rows"] = [opens("2026-12-14", link, 8), opens("2026-12-15", link, 12)]
    state["connections"].sync_all()
    android = economics(state, link)
    assert (android["installs"], android["installs_source"], android["installs_lower_bound"]) == (20, "google_analytics", False)
    # Today's spend has no first opens yet, so it is left out.
    assert (android["cpi"], android["cpi_spend"], android["cpi_through"], android["cpi_status"]) == (5.0, 100.0, "2026-12-15", "early")
    assert (android["first_opens"], android["first_opens_through"]) == (20, "2026-12-15")
    assert android["spend"] == 150.0 and android["roas_status"] == "revenue_unknown"
    assert android["first_opens_after_play"] is None
    earlier = economics(state, link, until="2026-12-14")
    assert (earlier["installs"], earlier["cpi"], earlier["cpi_through"]) == (8, 5.0, "2026-12-14")


def test_mcp_keeps_ga4_separate_from_store_revenue_and_archived_links(state):
    from fpmeasure.app_store_reports import AppStoreReports
    from test_overall_economics import downloads, purchases

    service, pid = state["service"], state["pid"]
    AppStoreReports(service)
    link = campaign(state)
    StoreReports(service)
    play_rows(service, pid, "traffic_source",
              [("2026-12-11", "Ads and referrals", "meta", link["campaign_token"], 6)], month="2026-12")
    connect(state)
    state["answers"]["rows"] = [opens("2026-12-11", link, 3), opens("2026-12-14", link, 8)]
    state["connections"].sync_all()
    downloads(service, pid, [("2026-12-13", 7)], processing_date="2026-12-15")
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "7.25")], processing_date="2026-12-14")
    mcp = build_mcp(service, workspace=state["ws"])

    def summary(test_mode=False):
        result = asyncio.run(mcp.call_tool("get_report", {"product_id": pid, "test_mode": test_mode}))
        return json.loads(result[0].text)["source_summary"]

    sources = summary()
    assert sources["ga4_android"] == {"through": "2026-12-15", "first_opens": 11, "first_opens_after_play": 8}
    assert sources["google_play_through"] is None
    assert sources["play_campaigns_through"] == "2026-12-11"
    assert sources["app_store_through"] == "2026-12-13"
    assert sources["app_store_revenue"]["proceeds_usd"] == 7.25
    assert sources["app_store_revenue"]["report_through"] == "2026-12-12"
    assert sources["google_play_sales"] is None
    assert summary(True) is None
    service.archive_link(state["ws"], pid, link["id"])
    archived = summary()
    assert archived["ga4_android"] is None
    assert archived["ga4_android_archived"] == sources["ga4_android"]


def test_google_play_replaces_the_early_count_and_the_two_are_never_added(state):
    link = campaign(state)
    StoreReports(state["service"])
    spend(state, link, [("2026-12-12", 30.0), ("2026-12-15", 60.0)])
    connect(state)
    state["answers"]["rows"] = [opens("2026-12-12", link, 9), opens("2026-12-15", link, 12)]
    state["connections"].sync_all()
    play_rows(state["service"], state["pid"], "traffic_source",
              [("2026-12-12", "Ads and referrals", "meta", link["campaign_token"], 10)], month="2026-12")
    android = economics(state, link)
    assert (android["installs"], android["installs_source"], android["cpi"], android["cpi_status"]) == (10, "store_report", 3.0, "ok")
    assert (android["first_opens"], android["first_opens_through"]) == (21, "2026-12-15")
    assert android["first_opens_after_play"] == 12
    assert economics(state, link, until="2026-12-12")["first_opens_after_play"] is None
    assert economics(state, link, "ios")["first_opens_after_play"] is None


def test_no_first_opens_is_unknown_and_ios_is_never_filled(state):
    link = campaign(state)
    spend(state, link, [("2026-12-15", 60.0)])
    spend(state, link, [("2026-12-15", 60.0)], platform="ios")
    connect(state)
    state["connections"].sync_all()
    android = economics(state, link)
    assert (android["installs"], android["installs_source"], android["cpi_status"]) == (None, None, "installs_unknown")
    assert (android["first_opens"], android["first_opens_through"]) == (None, None)
    state["answers"]["rows"] = [opens("2026-12-15", link, 12)]
    state["connections"].sync_all()
    ios = economics(state, link, "ios")
    assert (ios["installs"], ios["first_opens"]) == (None, None)


def test_reading_a_report_without_the_feature_creates_no_table(tmp_path):
    service = Service(tmp_path / "plain.sqlite", "https://api.example.test")
    pid = service.create_product("ws", "orbit", "Orbit", android_package="com.example.orbit")["id"]
    service.create_link("ws", pid, "pl", "meta", "PL", "a")
    assert service.report("ws", pid)["link_results"][0]["economics"]["android"]["first_opens"] is None
    with service.db() as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'analytics_%'").fetchone()


def test_the_overview_shows_the_optional_source_only_once_it_is_connected(state):
    def line():
        products = overview(state["accounts"], state["owner"], meta_ads=True, now=state["clock"][0])["workspaces"][0]["products"]
        return next((c for c in products[0]["connections"] if c["provider"] == "google_analytics"), None)

    assert line() is None
    link = campaign(state)
    connect(state)
    assert line() == {"provider": "google_analytics", "state": "waiting", "through": None, "reason": None}
    state["connections"].sync_all()
    assert line()["state"] == "waiting"  # the import works, but no link has a first open yet
    state["answers"]["rows"] = [opens("2026-12-15", link, 12)]
    state["connections"].sync_all()
    assert line() == {"provider": "google_analytics", "state": "ok", "through": "2026-12-15", "reason": None}
    for code, reason in (("permission_denied", "access"), ("api_disabled", "access"), ("authentication", "key"),
                         ("credential_configuration", "key"), ("provider_unavailable", "import")):
        state["answers"]["error"] = code
        state["connections"].sync_all()
        assert (line()["state"], line()["reason"], line()["through"]) == ("attention", reason, "2026-12-15")
    state["connections"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
    assert line() is None


# --- The private browser API -----------------------------------------------


def test_http_routes_are_owner_only_and_never_return_the_key(state):
    from starlette.testclient import TestClient

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.oidc import OidcConfig, OidcLogin
    from fpmeasure.server import create_app

    accounts, key, origin = state["accounts"], "fixture-app-key-at-least-32-characters", "https://app.example.test"
    browser = BrowserAPI(
        OidcLogin(accounts, OidcConfig(issuer="https://id.example.test", client_id="fixture", client_secret="fixture", app_origin=origin)),
        key, analytics_connections=state["connections"])
    sessions = {role: accounts._start_session(state[role]) for role in ("owner", "viewer")}

    def headers(role="owner"):
        return {"Authorization": "App " + key, "Origin": origin, "X-Fpmeasure-Session": sessions[role].token,
                "X-Fpmeasure-CSRF": sessions[role].csrf_token, "X-Fpmeasure-Workspace": state["ws"]}

    path = f"/internal/app/products/{state['pid']}/analytics-connection"
    body = {"property_id": PROPERTY, "credentials": state["info"], "expected_revision": 0}
    with TestClient(create_app(state["service"], {"fixture-legacy-key": state["ws"]}, browser=browser), base_url=state["service"].public_url) as client:
        assert client.get("/internal/app/me", headers=headers()).json()["capabilities"]["google_analytics_connections"] is True
        assert client.get(path, headers=headers()).json()["connected"] is False
        assert client.get(path, headers=headers("viewer")).status_code == 403
        assert client.put(path, headers=headers("viewer"), json=body).status_code == 403
        assert client.put(path, headers=headers(), json=body | {"extra": 1}).status_code == 400
        assert client.put(path, headers=headers(), json=body | {"credentials": {"a": "x" * 70000}}).status_code == 400
        saved = client.put(path, headers=headers(), json=body)
        assert saved.status_code == 201 and saved.json()["connected"] is True and "PRIVATE KEY" not in saved.text
        state["answers"]["error"] = "permission_denied"
        refused = client.put(path, headers=headers(), json=body | {"expected_revision": 1})
        assert refused.status_code == 400 and "PRIVATE KEY" not in refused.text
        gone = client.request("DELETE", path, headers=headers(), json={"expected_revision": 1})
        assert gone.status_code == 200 and gone.json()["connected"] is False
