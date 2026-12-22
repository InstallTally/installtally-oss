"""Owner-managed RevenueCat connection per app: Android proceeds per campaign link.

Google Play does not say which campaign a purchase came from. An app that hands
the campaign of the install to RevenueCat lets RevenueCat split its proceeds by
that campaign. The owner saves a read-only secret key; InstallTally reads only
those daily proceeds for the app's own campaign links, every six hours. The key
is encrypted at rest, never returned, and sent only to RevenueCat.
"""

import io
import json
import sqlite3
import urllib.error
import urllib.parse
from datetime import UTC, date, datetime

import pytest
from test_meta_connections import ring

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.connectors.revenuecat import RevenueCatError, fetch_proceeds
from fpmeasure.overview import overview
from fpmeasure.revenuecat_connections import RevenueCatConnections, RevenueCatRuntime
from fpmeasure.service import Service, ServiceError

KEY = "sk_" + "A1b2C3d4" * 4
PROJECT = "projf463a77e"
NOW = int(datetime(2026, 12, 18, 8, 0, tzinfo=UTC).timestamp())


def cohort(day):
    return int(datetime.fromisoformat(day + "T00:00:00+00:00").timestamp())


# --- Reading from RevenueCat ------------------------------------------------


def chart(rows, *, currency="PLN", measures=("Proceeds", "Transactions")):
    """RevenueCat's chart answer: segment 0 is the total, values point at a segment and a measure."""
    names = ["Total"] + sorted({campaign for campaign, _, _ in rows}) + ["Other"]
    values = []
    for campaign, day, amount in rows:
        values.append({"cohort": cohort(day), "incomplete": False, "measure": 0, "segment": names.index(campaign), "value": amount})
        values.append({"cohort": cohort(day), "incomplete": False, "measure": 1, "segment": names.index(campaign), "value": 3})
        values.append({"cohort": cohort(day), "incomplete": False, "measure": 0, "segment": 0, "value": 999.0})
    values.append({"cohort": cohort(rows[0][1]) if rows else 0, "incomplete": False, "measure": 0, "segment": len(names) - 1, "value": 5.0})
    return {"object": "chart_data", "yaxis_currency": currency, "resolution": "day",
            "measures": [{"display_name": m} for m in measures],
            "segments": [{"display_name": n, "is_total": n == "Total", "is_other": n == "Other"} for n in names],
            "user_selectors": {"revenue_type": "proceeds"}, "values": values}


def revenuecat(answers, seen):
    def opener(request, timeout):
        seen.append((request.full_url, dict(request.header_items())))
        answer = answers.pop(0)
        if isinstance(answer, int):
            answer = (answer, {"message": "PRIVATE_CANARY"})
        if isinstance(answer, tuple):
            status, body = answer
            raise urllib.error.HTTPError(request.full_url, status, "error", {}, io.BytesIO(json.dumps(body).encode()))
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())
    return opener


def test_the_reader_asks_for_android_proceeds_per_campaign_and_sends_the_key_only_in_a_header():
    seen = []
    found = fetch_proceeds(PROJECT, KEY, date(2026, 12, 14), date(2026, 12, 17), "PLN",
                           opener=revenuecat([chart([("fp_a", "2026-12-15", 12.5), ("No campaign", "2026-12-15", 80.0)])], seen))
    # RevenueCat put smaller campaigns together under "Other": those days say nothing about campaigns it did not name.
    assert found == {"currency": "PLN", "rows": [
        {"campaign": "No campaign", "day": "2026-12-15", "proceeds": 80.0},
        {"campaign": "fp_a", "day": "2026-12-15", "proceeds": 12.5}],
        "partial": [{"since": "2026-12-14", "until": "2026-12-17", "campaigns": ["No campaign", "fp_a"]}]}
    url, headers = seen[0]
    parts = urllib.parse.urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "api.revenuecat.com", f"/v2/projects/{PROJECT}/charts/revenue")
    query = dict(urllib.parse.parse_qsl(parts.query))
    assert query == {"start_date": "2026-12-14", "end_date": "2026-12-17", "resolution": "0", "segment": "attribution_campaign",
                     "limit_num_segments": "1000", "currency": "PLN",
                     "filters": json.dumps([{"name": "store", "values": ["play_store"]}]),
                     "selectors": json.dumps({"revenue_type": "proceeds"})}
    assert KEY not in url and headers["Authorization"] == "Bearer " + KEY


@pytest.mark.parametrize("status, code", [
    (401, "auth"), (403, "auth"), (404, "not_found"), (429, "rate_limited"), (400, "invalid"), (500, "transport"), (503, "transport"),
])
def test_revenuecat_errors_become_codes_without_their_text(status, code):
    with pytest.raises(RevenueCatError) as error:
        fetch_proceeds(PROJECT, KEY, date(2026, 12, 17), date(2026, 12, 17), "PLN", opener=revenuecat([status], []))
    assert error.value.code == code and "CANARY" not in str(error.value) and KEY not in str(error.value)


@pytest.mark.parametrize("body", [
    chart([("fp_a", "2026-12-15", 1.0)], measures=("Revenue", "Transactions")),  # gross revenue is not proceeds
    chart([("fp_a", "2026-12-15", 1.0)], currency="dollars"),
    chart([("fp_a", "2026-12-15", "a lot")]),
    chart([("fp_a", "2026-12-15", 1.0)]) | {"values": "PRIVATE_CANARY"},
    chart([("fp_a", "2026-12-15", 1.0)]) | {"values": [{"cohort": cohort("2026-12-15"), "measure": 0, "segment": 9, "value": 1.0}]},
    chart([("fp_a", "2026-12-15", 1.0)]) | {"values": [{"cohort": 10**20, "measure": 0, "segment": 1, "value": 1.0}]},
    ["PRIVATE_CANARY"],
])
def test_an_unexpected_chart_is_refused_whole(body):
    with pytest.raises(RevenueCatError, match="invalid"):
        fetch_proceeds(PROJECT, KEY, date(2026, 12, 15), date(2026, 12, 15), "PLN", opener=revenuecat([body], []))


def test_a_currency_revenuecat_does_not_offer_has_its_own_code():
    refused = (400, {"type": "parameter_error", "param": "currency", "message": "PRIVATE_CANARY"})
    with pytest.raises(RevenueCatError) as error:
        fetch_proceeds(PROJECT, KEY, date(2026, 12, 17), date(2026, 12, 17), "ISK", opener=revenuecat([refused], []))
    assert error.value.code == "currency" and "CANARY" not in str(error.value)


def test_a_broken_connection_is_a_transport_failure():
    import http.client

    with pytest.raises(RevenueCatError, match="transport"):
        fetch_proceeds(PROJECT, KEY, date(2026, 12, 17), date(2026, 12, 17), "PLN",
                       opener=revenuecat([http.client.IncompleteRead(b"")], []))


def test_a_day_without_a_value_is_skipped_and_ignored_parameters_are_refused():
    body = chart([("fp_a", "2026-12-15", 12.5), ("fp_b", "2026-12-15", None)])
    found = fetch_proceeds(PROJECT, KEY, date(2026, 12, 15), date(2026, 12, 15), "PLN", opener=revenuecat([body], []))
    assert found["rows"] == [{"campaign": "fp_a", "day": "2026-12-15", "proceeds": 12.5}]
    ignored = chart([("fp_a", "2026-12-15", 12.5)]) | {"unsupported_params": {"filters": ["store"], "segment": None}}
    with pytest.raises(RevenueCatError, match="invalid"):
        fetch_proceeds(PROJECT, KEY, date(2026, 12, 15), date(2026, 12, 15), "PLN", opener=revenuecat([ignored], []))


def test_a_long_range_is_read_a_month_at_a_time_with_a_pause_between_requests():
    seen, pauses = [], []
    answers = [chart([("fp_a", "2026-10-02", 1.0)]), chart([("fp_a", "2026-11-03", 2.0)]),
               {"object": "chart_data", "yaxis_currency": "PLN", "measures": [{"display_name": "Proceeds"}],
                "segments": [{"display_name": "Total", "is_total": True}], "values": []}]
    found = fetch_proceeds(PROJECT, KEY, date(2026, 10, 1), date(2026, 12, 9), "PLN",
                           opener=revenuecat(answers, seen), pause=pauses.append)
    ranges = [tuple(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))[k] for k in ("start_date", "end_date"))
              for url, _ in seen]
    assert ranges == [("2026-10-01", "2026-10-31"), ("2026-11-01", "2026-12-01"), ("2026-12-02", "2026-12-09")]
    assert len(pauses) == 2 and min(pauses) >= 2.4  # RevenueCat allows 25 chart requests a minute
    assert [r["proceeds"] for r in found["rows"]] == [1.0, 2.0]
    assert [p["since"] for p in found["partial"]] == ["2026-10-01", "2026-11-01"]


def test_the_default_client_never_follows_a_redirect_with_the_key():
    import http.server
    import threading

    from fpmeasure.connectors import revenuecat

    received = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.path)
            self.send_response(302 if self.path == "/start" else 200)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        request = revenuecat.urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/start", headers={"Authorization": "Bearer " + KEY})
        with pytest.raises(urllib.error.HTTPError):
            revenuecat._open(request, timeout=5)
    finally:
        server.shutdown()
        server.server_close()
    assert received == ["/start"]


# --- The connection ---------------------------------------------------------


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "revenuecat.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, viewer = [accounts._account_for_verified_identity("https://id.example.test", s)["id"] for s in ("owner", "viewer")]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    accounts.set_member(owner, ws, viewer, "viewer")
    pid = service.create_product(ws, "orbit", "Orbit", android_package="com.example.orbit", ios_app_id="123456789",
                                 apple_provider_token="12345")["id"]
    calls, answers, clock = [], {}, [NOW]

    def fetch(project_id, api_key, since, until, currency):
        calls.append((project_id, api_key, since.isoformat(), until.isoformat(), currency))
        if "during" in answers:
            answers.pop("during")()
        if "error" in answers or project_id == answers.get("refused_project"):
            raise answers.get("error", RevenueCatError("auth"))
        if "error" in answers:
            raise answers["error"]
        if currency in answers.get("refused", {}):
            raise RevenueCatError(answers["refused"][currency])
        return {"currency": answers.get("answers_in", {}).get(currency, currency), "rows": [
            r for r in answers.get("rows", []) if since.isoformat() <= r["day"] <= until.isoformat()],
            "partial": answers.get("partial", [])}

    connections = RevenueCatConnections(accounts, ring(), clock=lambda: clock[0], fetch=fetch)
    return dict(service=service, accounts=accounts, connections=connections, owner=owner, viewer=viewer, ws=ws, pid=pid,
                calls=calls, answers=answers, clock=clock)


def connect(s, **changes):
    args = dict(project_id=PROJECT, api_key=KEY, expected_revision=0) | changes
    return s["connections"].connect(s["owner"], s["ws"], s["pid"], **args)


def get(s):
    return s["connections"].get(s["owner"], s["ws"], s["pid"])


def campaign(s, name="pl_android", *, created="2026-12-15", **kwargs):
    link = s["service"].create_link(s["ws"], s["pid"], name, "meta", "PL", "a", **kwargs)
    with s["service"].db() as db:
        db.execute("UPDATE links SET created_at=? WHERE id=?", (created + "T08:00:00+00:00", link["id"]))
    return link


def sold(link, day, proceeds):
    return {"campaign": link["campaign_token"], "day": day, "proceeds": proceeds}


def spend(s, link, days, platform="android", currency="PLN"):
    s["service"].import_spend(s["ws"], s["pid"], [
        {"day": day, "channel": "meta", "campaign": link["campaign_token"], "ad": "1", "country": "PL", "currency": currency,
         "spend": amount, "clicks": 1, "platform": platform} for day, amount in days], "meta_ads")


def stored(s):
    with s["service"].db() as db:
        return [tuple(r) for r in db.execute(
            "SELECT campaign, day, currency, proceeds FROM revenuecat_proceeds WHERE product_id=? ORDER BY campaign, day", (s["pid"],))]


def economics(s, link, platform="android", **dates):
    results = s["service"].report(s["ws"], s["pid"], **dates)["link_results"]
    return next(r for r in results if r["link_id"] == link["id"])["economics"][platform]


def test_a_saved_key_is_checked_encrypted_and_never_returned(state):
    public = connect(state)
    assert public == {"connected": True, "project_id": PROJECT, "revision": 1, "last_sync_at": None, "last_status": None,
                      "through": None, "currency": None, "campaigns": 0}
    # The check reads one day, the way every import will.
    assert state["calls"] == [(PROJECT, KEY, "2026-12-17", "2026-12-17", "USD")]
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT * FROM revenuecat_connections").fetchone()
    assert KEY.encode() not in b"".join(v if isinstance(v, bytes) else str(v).encode() for v in raw)
    assert KEY not in json.dumps(get(state))


def test_only_the_owner_manages_the_connection_and_stale_forms_are_rejected(state):
    with pytest.raises(PermissionDenied):
        state["connections"].connect(state["viewer"], state["ws"], state["pid"], project_id=PROJECT, api_key=KEY, expected_revision=0)
    connect(state)
    with pytest.raises(PermissionDenied):
        state["connections"].get(state["viewer"], state["ws"], state["pid"])
    with pytest.raises(ServiceError):
        connect(state)  # expected_revision 0 is stale now
    assert connect(state, expected_revision=1)["revision"] == 2


@pytest.mark.parametrize("change", [
    {"project_id": "proj"}, {"project_id": "1234567"}, {"project_id": "projf463a77e/../x"},
    {"api_key": "sk_short"}, {"api_key": KEY + " x"}, {"api_key": "appl_" + "x" * 30},
])
def test_an_invalid_project_or_key_stores_nothing_and_never_contacts_revenuecat(state, change):
    with pytest.raises(ServiceError) as error:
        connect(state, **change)
    assert KEY not in str(error.value) and state["calls"] == []
    assert get(state)["connected"] is False


def test_a_public_app_key_is_named_as_such(state):
    with pytest.raises(ServiceError, match="public"):
        connect(state, api_key="goog_" + "x" * 30)


@pytest.mark.parametrize("code, words", [
    ("auth", "did not accept"), ("not_found", "project"), ("rate_limited", "try again"), ("transport", "try again"),
    ("invalid", "proceeds by campaign"),
])
def test_a_key_revenuecat_refuses_stores_nothing(state, code, words):
    state["answers"]["error"] = RevenueCatError(code)
    with pytest.raises(ServiceError, match=words) as error:
        connect(state)
    assert KEY not in str(error.value) and get(state)["connected"] is False


def test_the_import_reads_android_proceeds_of_this_apps_links_in_the_spend_currency(state):
    a, b = campaign(state), campaign(state, "pl_android_b", created="2026-12-16")
    test = campaign(state, "pl_test", test_mode=True)
    spend(state, a, [("2026-12-15", 40.0), ("2026-12-16", 40.0), ("2026-12-17", 20.0)])
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5), sold(a, "2026-12-17", 20.0), sold(test, "2026-12-15", 9.0),
                                {"campaign": "No campaign", "day": "2026-12-15", "proceeds": 800.0}]
    assert state["connections"].sync_all() == {"connections": 1, "rows": 5, "errors": 0}
    # From the day before the oldest link, in UTC, through yesterday.
    assert state["calls"][-1] == (PROJECT, KEY, "2026-12-14", "2026-12-17", "PLN")
    # A day without a purchase is zero once RevenueCat was asked, so the return covers every day it read.
    token_a, token_b = a["campaign_token"], b["campaign_token"]
    assert stored(state) == sorted([
        (token_a, "2026-12-15", "PLN", 12.5), (token_a, "2026-12-16", "PLN", 0.0), (token_a, "2026-12-17", "PLN", 20.0),
        (token_b, "2026-12-16", "PLN", 0.0), (token_b, "2026-12-17", "PLN", 0.0)])
    public = get(state)
    assert (public["last_status"], public["through"], public["currency"], public["campaigns"]) == ("ok", "2026-12-17", "PLN", 1)
    assert public["last_sync_at"] == NOW

    android = economics(state, a)
    assert (android["revenue"], android["revenue_source"], android["roas_through"]) == (32.5, "revenuecat_connection", "2026-12-17")
    # Only buyers whose app passed the campaign on are counted, so it is a lower bound.
    assert (android["roas"], android["roas_spend"], android["roas_status"]) == (0.325, 100.0, "at_least")
    assert economics(state, a, until="2026-12-15")["revenue"] == 12.5


def test_ios_never_gets_revenuecat_proceeds(state):
    a = campaign(state)
    spend(state, a, [("2026-12-15", 40.0)], platform="ios")
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    ios = economics(state, a, "ios")
    assert (ios["revenue"], ios["revenue_source"], ios["roas_status"]) == (None, None, "revenue_unknown")


@pytest.mark.parametrize("source", ["my-export", "revenuecat"])
def test_revenue_imported_by_hand_is_not_added_to_the_connection(state, source):
    a = campaign(state)
    spend(state, a, [("2026-12-15", 40.0)])
    state["service"].import_outcomes(state["ws"], state["pid"], [
        {"day": "2026-12-15", "channel": "meta", "campaign": a["campaign_token"], "country": "PL", "platform": "android",
         "installs": 3, "revenue": 10.0, "currency": "PLN"}], source)
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    android = economics(state, a)
    assert (android["revenue"], android["roas_status"]) == (None, "overlapping_revenue_sources")


def test_later_imports_read_the_last_month_again_and_replace_it(state):
    a = campaign(state, created="2026-10-01")
    spend(state, a, [("2026-12-15", 40.0)])
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-11-10", 30.0), sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    assert state["calls"][-1][2:4] == ("2026-09-30", "2026-12-17")
    state["clock"][0] = NOW + 2 * 86400
    # A refund lowers the 15th; the purchase of 10 November is older than the month that is read again.
    state["answers"]["rows"] = [sold(a, "2026-12-15", 2.5), sold(a, "2026-12-18", 7.0)]
    state["connections"].sync_all()
    assert state["calls"][-1][2:4] == ("2026-11-17", "2026-12-19")
    days = {day: amount for _, day, _, amount in stored(state)}
    assert (days["2026-11-10"], days["2026-12-15"], days["2026-12-18"], days["2026-12-19"]) == (30.0, 2.5, 7.0, 0.0)
    # One row per day from the first purchase RevenueCat tied to a link: 21 in November, 19 in December.
    assert len(stored(state)) == 40 and min(days) == "2026-11-10"


def test_a_new_spend_currency_reads_everything_again_in_that_currency(state):
    a = campaign(state)
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    assert state["calls"][-1][4] == "USD" and {r[2] for r in stored(state)} == {"USD"}
    spend(state, a, [("2026-12-15", 40.0)], currency="EUR")
    state["connections"].sync_all()
    assert state["calls"][-1][2:] == ("2026-12-14", "2026-12-17", "EUR") and {r[2] for r in stored(state)} == {"EUR"}


def test_a_currency_revenuecat_does_not_offer_falls_back_to_us_dollars(state):
    a = campaign(state, created="2026-10-01")
    spend(state, a, [("2026-12-15", 40.0)], currency="ISK")
    connect(state)
    state["answers"] |= {"rows": [sold(a, "2026-12-15", 12.5)], "refused": {"ISK": "currency"}}
    assert state["connections"].sync_all()["errors"] == 0
    assert [c[4] for c in state["calls"][-2:]] == ["ISK", "USD"] and get(state)["currency"] == "USD"
    assert economics(state, a)["roas_status"] == "currency_mismatch"
    # Each later run asks for ISK once more; while it is refused, only the last month is read again in US dollars.
    calls = len(state["calls"])
    state["connections"].sync_all()
    assert state["calls"][calls:] == [(PROJECT, KEY, "2026-09-30", "2026-12-17", "ISK"),
                                      (PROJECT, KEY, "2026-11-17", "2026-12-17", "USD")]
    # Once RevenueCat accepts ISK, everything is read again in it.
    del state["answers"]["refused"]
    state["connections"].sync_all()
    assert state["calls"][-1] == (PROJECT, KEY, "2026-09-30", "2026-12-17", "ISK")
    assert get(state)["currency"] == "ISK" and {r[2] for r in stored(state)} == {"ISK"}


def test_an_answer_in_another_currency_than_asked_is_read_again_in_us_dollars(state):
    a = campaign(state)
    spend(state, a, [("2026-12-15", 40.0)])
    connect(state)
    state["answers"] |= {"rows": [sold(a, "2026-12-15", 12.5)], "answers_in": {"PLN": "USD"}}
    assert state["connections"].sync_all()["errors"] == 0
    assert [c[4] for c in state["calls"][-2:]] == ["PLN", "USD"] and {r[2] for r in stored(state)} == {"USD"}


def test_an_unreadable_answer_in_the_spend_currency_keeps_that_currency(state):
    a = campaign(state)
    spend(state, a, [("2026-12-15", 40.0)])
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    state["answers"]["refused"] = {"PLN": "invalid"}
    assert state["connections"].sync_all()["errors"] == 1
    assert state["calls"][-1][4] == "PLN" and get(state)["last_status"] == "invalid"
    assert {r[2] for r in stored(state)} == {"PLN"} and economics(state, a)["revenue"] == 12.5


def test_the_spend_currency_is_the_same_on_every_run(state):
    a, b = campaign(state), campaign(state, "eur_android")
    spend(state, b, [("2026-12-17", 10.0)], currency="EUR")
    spend(state, a, [("2026-12-17", 100.0)])
    connect(state)
    state["connections"].sync_all()
    state["connections"].sync_all()
    # Both currencies were spent yesterday; the larger spend decides, every time.
    assert [c[4] for c in state["calls"][1:]] == ["PLN", "PLN"]
    assert economics(state, b)["roas_status"] == "revenue_unknown"


def test_no_campaign_from_the_app_is_unknown_not_zero(state):
    a = campaign(state)
    spend(state, a, [("2026-12-15", 80.0)])
    connect(state)
    state["answers"]["rows"] = [{"campaign": "No campaign", "day": "2026-12-15", "proceeds": 800.0}]
    state["connections"].sync_all()
    assert stored(state) == []
    android = economics(state, a)
    assert (android["revenue"], android["roas"], android["roas_status"]) == (None, None, "revenue_unknown")


def test_days_only_without_purchases_leave_revenue_imported_by_hand_in_place(state):
    a, b = campaign(state), campaign(state, "pl_android_b")
    spend(state, b, [("2026-12-15", 40.0)])
    state["service"].import_outcomes(state["ws"], state["pid"], [
        {"day": "2026-12-15", "channel": "meta", "campaign": b["campaign_token"], "country": "PL", "platform": "android",
         "installs": 3, "revenue": 10.0, "currency": "PLN"}], "my-export")
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    assert (b["campaign_token"], "2026-12-15", "PLN", 0.0) in stored(state)
    android = economics(state, b)
    assert (android["revenue"], android["revenue_source"], android["roas_status"]) == (10.0, "my-export", "ok")


def test_a_campaign_revenuecat_may_have_put_under_other_stays_unknown(state):
    a, b = campaign(state), campaign(state, "pl_android_b")
    spend(state, b, [("2026-12-15", 40.0)])
    connect(state)
    state["answers"] |= {"rows": [sold(a, "2026-12-15", 12.5)],
                         "partial": [{"since": "2026-12-14", "until": "2026-12-17", "campaigns": [a["campaign_token"]]}]}
    state["connections"].sync_all()
    assert {r[0] for r in stored(state)} == {a["campaign_token"]}
    assert economics(state, b)["roas_status"] == "revenue_unknown"


def test_a_refund_lowers_the_return(state):
    a = campaign(state)
    spend(state, a, [("2026-12-15", 50.0)])
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 20.0), sold(a, "2026-12-16", -5.0)]
    state["connections"].sync_all()
    android = economics(state, a)
    assert (android["revenue"], android["roas"], android["roas_status"]) == (15.0, 0.3, "at_least")


def test_a_key_for_another_project_deletes_the_proceeds_of_the_old_one(state):
    a = campaign(state)
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    connect(state, expected_revision=1)  # the same project keeps its proceeds
    assert stored(state)
    connect(state, project_id="projabcdef12", expected_revision=2)
    assert stored(state) == []


def test_a_failure_is_recorded_by_kind_and_does_not_stop_the_other_apps(state):
    other = state["service"].create_product(state["ws"], "other", "Other", android_package="com.example.other")["id"]
    campaign(state)
    connect(state)
    state["connections"].connect(state["owner"], state["ws"], other, project_id="projabcdef12", api_key=KEY, expected_revision=0)
    state["answers"]["refused_project"] = PROJECT
    result = state["connections"].sync_all()
    assert result == {"connections": 2, "rows": 0, "errors": 1}
    assert get(state)["last_status"] == "auth"
    assert state["connections"].get(state["owner"], state["ws"], other)["last_status"] == "ok"


def test_a_connection_saved_again_during_an_import_keeps_the_new_one(state):
    a = campaign(state)
    connect(state)
    state["answers"] |= {"rows": [sold(a, "2026-12-15", 12.5)], "during": lambda: connect(state, expected_revision=1)}
    state["connections"].sync_all()
    assert stored(state) == [] and get(state)["revision"] == 2 and get(state)["last_status"] is None


def test_disconnect_erases_the_key_keeps_imported_proceeds_and_stops_imports(state):
    a = campaign(state)
    connect(state)
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    public = state["connections"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
    assert public["connected"] is False and public["revision"] == 2
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT ciphertext, nonce FROM revenuecat_connections").fetchone()
    assert raw == (None, None)
    assert state["connections"].sync_all() == {"connections": 0, "rows": 0, "errors": 0}
    assert (a["campaign_token"], "2026-12-15", "USD", 12.5) in stored(state)


def test_an_archived_app_loses_its_key(state):
    connect(state)
    state["service"].archive_product(state["ws"], state["pid"])
    state["connections"].sync_all()
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT ciphertext FROM revenuecat_connections").fetchone()
    assert raw == (None,)


def test_saving_a_connection_wakes_the_import(state):
    lines = []
    runtime = RevenueCatRuntime(state["connections"], 3600, log=lines.append)
    assert runtime.step() == {"event": "revenuecat", "status": "ok", "connections": 0, "rows": 0, "errors": 0}
    state["connections"].changed.clear()
    connect(state)
    assert state["connections"].changed.is_set()


def test_the_overview_lists_revenuecat_only_once_it_is_connected(state):
    def line():
        products = overview(state["accounts"], state["owner"], now=NOW)["workspaces"][0]["products"]
        return next((c for c in products[0]["connections"] if c["provider"] == "revenuecat"), None)
    assert line() is None
    a = campaign(state)
    connect(state)
    state["connections"].sync_all()
    assert line()["state"] == "waiting"  # no proceeds for the links yet
    state["answers"]["rows"] = [sold(a, "2026-12-15", 12.5)]
    state["connections"].sync_all()
    assert (line()["state"], line()["through"]) == ("ok", "2026-12-17")
    state["answers"]["error"] = RevenueCatError("auth")
    state["connections"].sync_all()
    assert (line()["state"], line()["reason"]) == ("attention", "key")


def test_http_routes_are_owner_only_and_never_return_the_key(state):
    from starlette.testclient import TestClient

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.oidc import OidcConfig, OidcLogin
    from fpmeasure.server import create_app

    accounts, key, origin = state["accounts"], "fixture-app-key-at-least-32-characters", "https://app.example.test"
    browser = BrowserAPI(
        OidcLogin(accounts, OidcConfig(issuer="https://id.example.test", client_id="fixture",
                                       client_secret="fixture", app_origin=origin)),
        key, revenuecat_connections=state["connections"])
    sessions = {role: accounts._start_session(state[role]) for role in ("owner", "viewer")}

    def headers(role="owner"):
        return {"Authorization": "App " + key, "Origin": origin, "X-Fpmeasure-Session": sessions[role].token,
                "X-Fpmeasure-CSRF": sessions[role].csrf_token, "X-Fpmeasure-Workspace": state["ws"]}

    path = f"/internal/app/products/{state['pid']}/revenuecat-connection"
    body = {"project_id": PROJECT, "api_key": KEY, "expected_revision": 0, "acknowledge_read_access": True}
    with TestClient(create_app(state["service"], {"fixture-legacy-key": state["ws"]}, browser=browser),
                    base_url=state["service"].public_url) as client:
        assert client.get("/internal/app/me", headers=headers()).json()["capabilities"]["revenuecat_connections"] is True
        assert client.get(path, headers=headers()).json()["connected"] is False
        assert client.get(path, headers=headers("viewer")).status_code == 403
        assert client.put(path, headers=headers("viewer"), json=body).status_code == 403
        assert client.put(path, headers=headers(), json=body | {"acknowledge_read_access": False}).status_code == 400
        saved = client.put(path, headers=headers(), json=body)
        assert saved.status_code == 201 and saved.json()["connected"] is True and KEY not in saved.text
        assert KEY not in client.get(path, headers=headers()).text
        state["answers"]["error"] = RevenueCatError("auth")
        rejected = client.put(path, headers=headers(), json=body | {"expected_revision": 1})
        assert rejected.status_code == 400 and KEY not in rejected.text
        gone = client.request("DELETE", path, headers=headers(), json={"expected_revision": 1})
        assert gone.status_code == 200 and gone.json()["connected"] is False


def test_reader_requests_app_store_explicitly():
    seen = []
    fetch_proceeds(PROJECT, KEY, date(2026, 12, 14), date(2026, 12, 17), "PLN", store="app_store",
                   opener=revenuecat([chart([("fp_a", "2026-12-15", 10.0)])], seen))
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(seen[0][0]).query)
    assert json.loads(query["filters"][0]) == [{"name": "store", "values": ["app_store"]}]


def test_opt_in_ios_has_separate_currency_and_no_inferred_zero(state, monkeypatch):
    a, b = campaign(state, "both"), campaign(state, "missing")
    spend(state, a, [("2026-12-15", 40.0)])
    for link in (a, b):
        spend(state, link, [("2026-12-15", 20.0)], platform="ios", currency="USD")
    def fetch(project, key, since, until, currency, *, store="play_store"):
        amount = 5 if store == "app_store" else 7
        return {"currency": currency, "rows": [sold(a, "2026-12-15", amount)]}
    state["connections"].fetch = fetch
    connect(state, include_ios=True)
    assert state["connections"].sync_all()["errors"] == 0
    assert economics(state, a)["revenue"] == 7
    ios = economics(state, a, "ios")
    assert (ios["revenue"], ios["roas"], ios["roas_status"]) == (5, 0.25, "at_least")
    assert economics(state, b, "ios")["revenue"] is None
    assert get(state)["ios"]["campaigns"] == 1
    monkeypatch.setattr(state["service"], "_commerce", lambda *args: ("2026-12-15", [{"proceeds_usd": 13}])
                        if args[2] == "purchases" else (None, []))
    assert economics(state, a, "ios")["revenue"] == 13


def test_ios_refusal_does_not_break_android(state):
    a = campaign(state)
    spend(state, a, [("2026-12-15", 40.0)])
    def fetch(project, key, since, until, currency, *, store="play_store"):
        if store == "app_store":
            raise RevenueCatError("auth")
        return {"currency": currency, "rows": [sold(a, "2026-12-15", 7)]}
    state["connections"].fetch = fetch
    connect(state, include_ios=True)
    assert state["connections"].sync_all()["errors"] == 1
    assert get(state)["last_status"] == "ok"
    assert get(state)["ios"]["last_status"] == "auth"
    assert economics(state, a)["revenue"] == 7
    app = overview(state["accounts"], state["owner"], now=NOW)["workspaces"][0]["products"][0]
    assert next(c for c in app["connections"] if c["provider"] == "revenuecat")["state"] == "attention"


def test_ios_only_product_never_reads_play(state):
    state["pid"] = state["service"].create_product(
        state["ws"], "orbit-ios", "Orbit iOS", ios_app_id="123456780", apple_provider_token="12345")["id"]
    link = campaign(state, "ios")
    spend(state, link, [("2026-12-15", 10)], platform="ios")
    stores = []
    def fetch(project, key, since, until, currency, *, store="play_store"):
        stores.append(store)
        return {"currency": currency, "rows": [sold(link, "2026-12-15", 3)]}
    state["connections"].fetch = fetch
    connect(state, include_ios=True)
    state["connections"].sync_all()
    assert stores == ["app_store", "app_store"]
    assert economics(state, link, "ios")["roas"] == 0.3
    products = overview(state["accounts"], state["owner"], now=NOW)["workspaces"][0]["products"]
    assert any(line["state"] == "ok" for app in products for line in app["connections"] if line["provider"] == "revenuecat")


def test_ios_reconnect_without_opt_in_stops_reads_and_project_switch_clears_history(state):
    link = campaign(state, "ios")
    spend(state, link, [("2026-12-15", 10)], platform="ios")
    def fetch(project, key, since, until, currency, *, store="play_store"):
        return {"currency": currency, "rows": [sold(link, "2026-12-15", 3)] if store == "app_store" else []}
    state["connections"].fetch = fetch
    connect(state, include_ios=True)
    state["connections"].sync_all()
    connect(state, expected_revision=1)
    assert 'ios' not in get(state)
    assert economics(state, link, "ios")["revenue"] == 3
    connect(state, expected_revision=2, project_id="proj23456789")
    assert economics(state, link, "ios")["revenue"] is None
