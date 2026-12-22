"""Optional Google Play sales: the owner turns it on, and only daily sums of one app are kept.

The report covers the whole developer account and reading it needs a financial
permission, so nothing is requested until the owner of the app asks for it.
"""

import base64
import io
import json
import sqlite3
from datetime import UTC, date, datetime
from urllib.parse import unquote

import google_crc32c
import httpx
import pytest
from test_google_play_download import TOKEN_URI, response
from test_google_play_sales import order, packed, table
from test_managed_play_download import PROJECT, TARGET
from test_play_connections import BUCKET, keys, private_key  # noqa: F401
from test_store_results import play as play_rows

from fpmeasure import play_sales
from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.connectors import google_play_sales
from fpmeasure.connectors.google_play_download import DownloadError, GooglePlayDownloader
from fpmeasure.connectors.nbp import fetch_pln_rates
from fpmeasure.managed_play_readers import ManagedPlayReaders
from fpmeasure.play_connections import PlayConnections
from fpmeasure.play_sales import PlaySales, PlaySalesRuntime
from fpmeasure.service import Service, ServiceError

EMAIL = "reader@fixture-project.iam.gserviceaccount.com"
NOW = int(datetime(2026, 12, 16, 12, 0, tzinfo=UTC).timestamp())


def sales_file(month):
    return f"sales/salesreport_{month}.zip"


class Google:
    """The token endpoint and the account's report bucket, over a synthetic transport."""

    def __init__(self):
        self.files, self.status, self.read, self.bucket = {}, 200, [], BUCKET

    def put(self, month, *rows, generation="1", built="2026-12-16T03:00:00Z"):
        self.files[sales_file(month)] = packed(table(*rows), name=f"salesreport_{month}.csv"), generation, built

    def handle(self, request):
        if str(request.url) == TOKEN_URI:
            return response(200, json_body={"access_token": "fixture-token", "token_type": "Bearer", "expires_in": 3600})
        prefix = f"/storage/v1/b/{self.bucket}/o/"
        assert request.url.host == "storage.googleapis.com" and request.url.path.startswith(prefix)
        name = unquote(request.url.path[len(prefix):])
        media = request.url.params.get("alt") == "media"
        self.read.append((name, "data" if media else "details"))
        if self.status != 200:
            return response(self.status, content=b"private provider text")
        if name not in self.files:
            return response(404, content=b"private provider text")
        data, generation, built = self.files[name]
        if media:
            return response(200, content=data, headers={"x-goog-generation": generation})
        return response(200, json_body={
            "bucket": self.bucket, "name": name, "generation": generation, "size": str(len(data)),
            "updated": built,
            "crc32c": base64.b64encode(google_crc32c.value(data).to_bytes(4, "big")).decode()})

    def downloader(self, info):
        return GooglePlayDownloader(info, transport=httpx.MockTransport(self.handle))


@pytest.fixture
def info(private_key):  # noqa: F811
    return {"type": "service_account", "client_email": EMAIL, "private_key": private_key,
            "private_key_id": "key-1", "token_uri": TOKEN_URI}


def test_the_sales_archive_of_one_month_is_downloaded_and_verified(info):
    google = Google()
    google.put("202611", order())
    result = google.downloader(info).fetch_sales(bucket=BUCKET, month="2026-11")
    assert (result.data, result.generation, result.object_updated_at) == google.files[sales_file("202611")]
    assert google.read == [(sales_file("202611"), "details"), (sales_file("202611"), "data")]


def test_an_archive_that_did_not_change_is_not_downloaded_again(info):
    google = Google()
    google.put("202611", order(), generation="7")
    result = google.downloader(info).fetch_sales(bucket=BUCKET, month="2026-11", known_generation="7")
    assert (result.data, result.generation, result.object_updated_at) == (None, "7", "2026-12-16T03:00:00Z")
    assert google.read == [(sales_file("202611"), "details")]


@pytest.mark.parametrize("status, code", [(403, "permission_denied"), (404, "report_not_ready"), (500, "provider_unavailable")])
def test_a_refused_sales_download_becomes_a_code_without_googles_text(info, status, code):
    google = Google()
    google.status = status
    with pytest.raises(DownloadError) as error:
        google.downloader(info).fetch_sales(bucket=BUCKET, month="2026-11")
    assert error.value.code == code and "private" not in str(error.value)


@pytest.mark.parametrize("bucket, month", [("someone-elses-bucket", "2026-11"), (BUCKET, "2026-13"), (BUCKET, "../x")])
def test_only_a_play_bucket_and_a_real_month_can_be_asked_for(info, bucket, month):
    google = Google()
    with pytest.raises(DownloadError) as error:
        google.downloader(info).fetch_sales(bucket=bucket, month=month)
    assert error.value.code == "configuration" and google.read == []


class Bank:
    def __init__(self, rates):
        self.rates, self.asked = rates, []

    def __call__(self, url, timeout):
        self.asked.append(url)
        table = url.split("/tables/")[1][0]
        return io.BytesIO(json.dumps([{"effectiveDate": "2026-12-09", "rates": self.rates[table]}]).encode())


def test_rates_to_the_zloty_come_from_the_daily_and_the_weekly_table():
    bank = Bank({"a": [{"code": "EUR", "mid": 4.25}], "b": [{"code": "VND", "mid": 0.000158}]})
    assert fetch_pln_rates(date(2026, 12, 1), date(2026, 12, 16), opener=bank) == [
        {"day": "2026-12-09", "base": "EUR", "quote": "PLN", "rate": 4.25},
        {"day": "2026-12-09", "base": "VND", "quote": "PLN", "rate": 0.000158},
    ]
    assert [url.split("nbp.pl")[1] for url in bank.asked] == [
        f"/api/exchangerates/tables/{table}/2026-12-01/2026-12-16/?format=json" for table in "ab"]


@pytest.mark.parametrize("rate", [{"code": "EUR", "mid": 0}, {"code": "EUR", "mid": 4000}, {"code": "euro", "mid": 4.2}, {"code": "EUR", "mid": "x"}])
def test_implausible_rates_are_refused(rate):
    with pytest.raises(ValueError):
        fetch_pln_rates(date(2026, 12, 1), date(2026, 12, 16), opener=Bank({"a": [rate], "b": []}))


def test_the_bank_is_never_asked_for_more_than_it_allows():
    with pytest.raises(ValueError):
        fetch_pln_rates(date(2026, 1, 1), date(2026, 12, 16), opener=Bank({"a": [], "b": []}))


# --- The owner's connection ------------------------------------------------


@pytest.fixture
def state(tmp_path, info):
    service = Service(tmp_path / "sales.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, viewer = [accounts._account_for_verified_identity("https://id.example.test", s)["id"] for s in ("owner", "viewer")]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    accounts.set_member(owner, ws, viewer, "viewer")
    pid = service.create_product(ws, "orbit", "Orbit", android_package="com.example.app")["id"]
    clock, google = [NOW], Google()
    play = PlayConnections(accounts, keys(), clock=lambda: clock[0])
    play.connect(owner, ws, pid, "play", BUCKET, info)
    sales = PlaySales(accounts, play, clock=lambda: clock[0], downloader_factory=google.downloader)
    return dict(service=service, accounts=accounts, play=play, sales=sales, google=google, clock=clock,
                owner=owner, viewer=viewer, ws=ws, pid=pid, info=info)


def turn_on(s, revision=0, account="owner"):
    return s["sales"].connect(s[account], s["ws"], s["pid"], expected_revision=revision)


def get(s):
    return s["sales"].get(s["owner"], s["ws"], s["pid"])


def rates(s, days=("2026-12-01",), **values):
    s["service"].import_exchange_rates([
        {"day": day, "base": base, "quote": "PLN", "rate": rate} for day in days for base, rate in values.items()], "nbp")


def shown(s, start="2026-12-01", end="2026-12-16"):
    """The sales a report shows next to Google Play's installs."""
    with s["service"].db() as db:
        installs = db.execute("SELECT 1 FROM provider_report_rows").fetchone()
    if installs is None:
        play_rows(s["service"], s["pid"], "country", [("2026-12-01", "PL", 5, 9), ("2026-12-09", "PL", 5, 9)], month="2026-12", source="play")
    return s["service"].report(s["ws"], s["pid"], since=start, until=end)["store_results"]["google_play"]["sales"]


def december(day, **changes):
    return order(**{"Order Charged Date": f"2026-12-{day:02d}"} | changes)


def test_nothing_is_read_before_the_owner_turns_it_on(state):
    state["google"].put("202612", december(2))
    assert state["sales"].sync_all() == {"connections": 0, "rows": 0, "errors": 0}
    assert state["google"].read == [] and shown(state) is None
    assert get(state) == {"connected": False, "revision": 0, "reader_email": EMAIL, "last_sync_at": None,
                          "last_status": None, "from": None, "through": None, "unknown_orders": 0}


def test_turning_it_on_checks_the_financial_permission_first(state):
    state["google"].status = 403
    with pytest.raises(ServiceError, match="View financial data, orders, and cancellation data survey responses") as refused:
        turn_on(state)
    assert EMAIL in str(refused.value) and "private" not in str(refused.value)
    assert get(state)["connected"] is False
    state["google"].status = 200
    state["google"].put("202612", december(2))
    assert turn_on(state)["connected"] is True


def test_an_account_without_any_file_is_unknown_not_zero(state):
    assert turn_on(state)["connected"] is True
    assert state["sales"].sync_all() == {"connections": 1, "rows": 0, "errors": 1}
    assert get(state)["last_status"] == "report_not_ready" and shown(state) is None
    state["google"].put("202612", december(2))
    state["sales"].sync_all()
    assert get(state)["last_status"] == "ok" and shown(state)["orders"] == 1


def test_it_needs_google_play_reports_first(state):
    state["play"].disconnect(state["owner"], state["ws"], state["pid"], "play", expected_revision=1)
    assert get(state)["reader_email"] is None
    with pytest.raises(ServiceError, match="Connect Google Play reports first"):
        turn_on(state)


def test_only_the_owner_manages_it_and_stale_forms_are_rejected(state):
    with pytest.raises(PermissionDenied):
        state["sales"].get(state["viewer"], state["ws"], state["pid"])
    with pytest.raises(PermissionDenied):
        turn_on(state, account="viewer")
    assert state["google"].read == []
    turn_on(state)
    with pytest.raises(ServiceError, match="reload"):
        turn_on(state)
    with pytest.raises(ServiceError, match="reload"):
        state["sales"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=5)


def test_only_sums_of_this_app_are_stored(state):
    state["google"].put("202612", december(2), december(2), december(3, **{"Package ID": "com.example.other"}))
    turn_on(state)
    state["sales"].sync_all()
    path = state["service"].db_path
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT * FROM google_play_sales").fetchall()
    assert rows == [(state["pid"], "2026-12", "2026-12-02", "PLN", 2, 0, 0, "40.00", "0")]
    stored = path.read_bytes() if hasattr(path, "read_bytes") else open(path, "rb").read()
    for private in (b"GPA.1111", b"Secretville", b"00-999", b"com.example.other"):
        assert private not in stored


def test_the_first_import_reads_three_months_and_later_ones_only_what_changed(state):
    for month in ("202609", "202610", "202611", "202612"):
        state["google"].put(month, order(**{"Order Charged Date": f"{month[:4]}-{month[4:]}-02"}))
    turn_on(state)
    state["google"].read.clear()
    assert state["sales"].sync_all()["rows"] == 3
    assert [name for name, kind in state["google"].read if kind == "data"] == [sales_file(m) for m in ("202610", "202611", "202612")]
    state["google"].read.clear()
    state["google"].put("202612", december(2), december(3), generation="2")
    state["sales"].sync_all()
    assert state["google"].read == [
        (sales_file("202611"), "details"), (sales_file("202612"), "details"), (sales_file("202612"), "data")]
    assert get(state)["from"] == "2026-10-01"


def test_a_long_pause_is_caught_up(state):
    state["google"].put("202612", december(2))
    state["google"].put("202611", order())
    turn_on(state)
    state["sales"].sync_all()
    state["clock"][0] = int(datetime(2027, 3, 5, tzinfo=UTC).timestamp())
    state["google"].read.clear()
    state["sales"].sync_all()
    assert [name for name, _ in state["google"].read] == [sales_file(m) for m in ("202611", "202612", "202701", "202702", "202703")]


@pytest.mark.parametrize("gone", [["202612"], ["202611", "202612"]])
def test_a_file_that_disappears_is_a_failure_not_a_month_without_sales(state, gone):
    state["google"].put("202611", order())
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    for month in gone:
        del state["google"].files[sales_file(month)]
    state["clock"][0] += 5 * 86400
    assert state["sales"].sync_all()["errors"] == 1
    assert (get(state)["last_status"], get(state)["through"], shown(state)["orders"]) == ("report_not_ready", "2026-12-08", 1)


def test_a_file_read_with_older_rules_is_read_again(state, monkeypatch):
    for month in ("202610", "202611", "202612"):
        state["google"].put(month, order(**{"Order Charged Date": f"{month[:4]}-{month[4:]}-02", "Financial Status": "New status"}))
    turn_on(state)
    state["sales"].sync_all()
    assert get(state)["unknown_orders"] == 3
    monkeypatch.setattr(google_play_sales, "REFUNDS", {"new status"})
    monkeypatch.setattr(play_sales, "RULES", play_sales.RULES + 1)
    state["sales"].sync_all()
    assert get(state)["unknown_orders"] == 0
    state["google"].read.clear()
    state["sales"].sync_all()
    assert not [name for name, kind in state["google"].read if kind == "data"]


# --- What the report shows -------------------------------------------------


def test_sales_are_converted_and_refunds_subtracted(state):
    rates(state, USD=4.0, EUR=4.4)
    state["google"].put(
        "202612", december(2), december(3, **{"Currency of Sale": "EUR", "Item Price": "10.00"}),
        december(4, **{"Currency of Sale": "USD", "Item Price": "3.00"}), december(5, **{"Financial Status": "Refund", "Item Price": "-8.00"}))
    turn_on(state)
    state["sales"].sync_all()
    assert shown(state) == {"sales_usd": 5.0 + 11.0 + 3.0 - 2.0, "orders": 3, "refunds": 1, "first_day": "2026-12-01",
                            "report_through": "2026-12-08", "incomplete": False, "currencies_without_rate": [], "unknown_orders": 0}


def test_days_google_may_still_add_to_are_left_out(state):
    rates(state, ("2026-12-01", "2026-12-08", "2026-12-09"), USD=4.0)
    state["google"].put("202612", december(8), december(9))
    turn_on(state)
    state["sales"].sync_all()
    assert (shown(state)["orders"], shown(state)["report_through"]) == (1, "2026-12-08")
    assert shown(state, start="2026-12-09") is None  # nothing final yet, which is not zero
    state["google"].put("202612", december(8), december(9), generation="2", built="2026-12-17T03:00:00Z")
    state["clock"][0] += 86400
    state["sales"].sync_all()
    assert (shown(state)["orders"], shown(state)["report_through"]) == (2, "2026-12-09")


def test_days_are_final_by_the_age_of_googles_file_not_by_our_check(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    state["clock"][0] += 14 * 86400  # Google added nothing for two weeks
    state["sales"].sync_all()
    assert (get(state)["last_status"], get(state)["through"]) == ("ok", "2026-12-08")
    assert shown(state, start="2026-12-09", end="2026-12-30") is None


def test_a_new_months_file_also_settles_the_month_before(state):
    state["clock"][0] = int(datetime(2027, 1, 10, 12, tzinfo=UTC).timestamp())
    state["google"].put("202612", december(30), built="2027-01-01T03:00:00Z")
    state["google"].put("202701", built="2027-01-10T03:00:00Z")
    turn_on(state)
    state["sales"].sync_all()
    assert (get(state)["through"], shown(state, end="2027-01-10")["orders"]) == ("2027-01-02", 1)


def test_a_failed_check_does_not_make_later_days_final(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    state["clock"][0] += 5 * 86400
    state["google"].status = 403
    assert state["sales"].sync_all() == {"connections": 1, "rows": 0, "errors": 1}
    assert (get(state)["last_status"], get(state)["through"]) == ("permission_denied", "2026-12-08")
    assert shown(state, end="2026-12-21")["orders"] == 1


def test_a_currency_without_a_rate_makes_the_total_incomplete(state):
    rates(state, USD=4.0)
    state["google"].put("202612", december(2), december(2, **{"Currency of Sale": "XXA", "Item Price": "900"}))
    turn_on(state)
    state["sales"].sync_all()
    result = shown(state)
    assert (result["sales_usd"], result["orders"], result["incomplete"], result["currencies_without_rate"]) == (5.0, 2, True, ["XXA"])


def test_an_order_with_an_unknown_status_makes_the_total_incomplete(state):
    rates(state, USD=4.0)
    state["google"].put("202612", december(2), december(2, **{"Financial Status": "Chargeback pending"}))
    turn_on(state)
    state["sales"].sync_all()
    assert (shown(state)["sales_usd"], shown(state)["incomplete"], shown(state)["unknown_orders"], get(state)["unknown_orders"]) == (5.0, True, 1, 1)


def test_only_the_days_with_such_an_order_are_incomplete(state):
    rates(state, USD=4.0)
    state["google"].put("202612", december(2), december(5, **{"Financial Status": "Chargeback pending"}))
    turn_on(state)
    state["sales"].sync_all()
    periods = ("2026-11-01", "2026-12-04"), ("2026-12-04", "2026-12-06"), ("2026-12-06", "2026-12-08")
    assert [shown(state, start=first, end=last)["incomplete"] for first, last in periods] == [False, True, False]


def test_an_unreadable_file_keeps_the_earlier_sums(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    state["google"].put("202612", december(2, **{"Item Price": "Secretville"}), generation="2")
    state["sales"].sync_all()
    assert get(state)["last_status"] == "invalid_report" and shown(state)["orders"] == 1


# --- Turning it off, changes meanwhile, the worker ---------------------------


def test_turning_it_off_deletes_the_sales(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    public = state["sales"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
    assert (public["connected"], public["revision"], public["through"]) == (False, 2, None)
    with sqlite3.connect(state["service"].db_path) as db:
        assert db.execute("SELECT (SELECT COUNT(*) FROM google_play_sales) + (SELECT COUNT(*) FROM google_play_sales_months)").fetchone() == (0,)
    assert shown(state) is None
    turn_on(state, revision=2)
    state["sales"].sync_all()
    assert shown(state)["orders"] == 1


def test_turning_it_off_during_an_import_wins(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    real = state["google"].handle

    def turn_off_meanwhile(request):
        if get(state)["connected"]:
            state["sales"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
        return real(request)

    state["google"].handle = turn_off_meanwhile
    state["sales"].sync_all()
    with sqlite3.connect(state["service"].db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM google_play_sales").fetchone() == (0,)


OTHER_BUCKET = "pubsite_prod_rev_0987654321"


def replace_reader(s, bucket, source="second"):
    s["play"].disconnect(s["owner"], s["ws"], s["pid"], "play", expected_revision=1)
    s["play"].connect(s["owner"], s["ws"], s["pid"], source, bucket, s["info"])


def test_another_developer_account_starts_over(state):
    for month in ("202610", "202611", "202612"):
        state["google"].put(month, order(**{"Order Charged Date": f"{month[:4]}-{month[4:]}-02"}))
    turn_on(state)
    state["sales"].sync_all()
    replace_reader(state, OTHER_BUCKET)
    state["google"].bucket = OTHER_BUCKET
    state["google"].files.clear()
    state["google"].put("202612", december(3), december(3))
    state["sales"].sync_all()
    with sqlite3.connect(state["service"].db_path) as db:
        assert db.execute("SELECT day, orders FROM google_play_sales").fetchall() == [("2026-12-03", 2)]


def test_a_new_key_for_the_same_account_keeps_the_sums(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    replace_reader(state, BUCKET)
    state["google"].read.clear()
    assert state["sales"].sync_all()["errors"] == 0
    assert shown(state)["orders"] == 1 and not [name for name, kind in state["google"].read if kind == "data"]


@pytest.mark.parametrize("change", [
    lambda s: s["play"].disconnect(s["owner"], s["ws"], s["pid"], "play", expected_revision=1),
    lambda s: replace_reader(s, OTHER_BUCKET),
    lambda s: s["play"].reports.set_enabled(s["ws"], s["pid"], "play", False),
])
def test_a_reader_changed_during_an_import_stores_nothing(state, change):
    state["google"].put("202612", december(2))
    turn_on(state)
    real, changed = state["google"].handle, []

    def change_meanwhile(request):
        if not changed:
            changed.append(change(state) or True)
        return real(request)

    state["google"].handle = change_meanwhile
    state["sales"].sync_all()
    with sqlite3.connect(state["service"].db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM google_play_sales").fetchone() == (0,)
    assert get(state)["through"] is None


def test_turned_off_google_play_imports_also_stop_sales(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    state["play"].reports.set_enabled(state["ws"], state["pid"], "play", False)
    state["google"].read.clear()
    assert state["sales"].sync_all()["errors"] == 1
    assert (get(state)["last_status"], state["google"].read, shown(state)["orders"]) == ("source_disabled", [], 1)
    with pytest.raises(ServiceError, match="Turn on Google Play imports first"):
        turn_on(state, revision=1)


def test_the_owner_can_delete_the_sales_of_an_archived_app(state):
    state["google"].put("202612", december(2))
    turn_on(state)
    state["sales"].sync_all()
    state["service"].archive_product(state["ws"], state["pid"])
    assert state["sales"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)["connected"] is False
    with sqlite3.connect(state["service"].db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM google_play_sales").fetchone() == (0,)
    other = state["accounts"].create_workspace(state["owner"], "Other")["id"]
    with pytest.raises(ServiceError, match="not found"):
        state["sales"].get(state["owner"], other, state["pid"])


def test_a_removed_google_play_key_stops_the_import(state):
    turn_on(state)
    state["play"].disconnect(state["owner"], state["ws"], state["pid"], "play", expected_revision=1)
    assert state["sales"].sync_all()["errors"] == 1
    assert get(state)["last_status"] == "credential_configuration"


def test_a_managed_reader_downloads_with_its_own_identity(state, info):
    made = []

    class Downloader(GooglePlayDownloader):
        @classmethod
        def for_managed_reader(cls, operator_info, **kwargs):
            made.append(kwargs)
            return state["google"].downloader(info)

    operator = info | {"client_email": f"operator@{PROJECT}.iam.gserviceaccount.com"}
    binding = dict(workspace=state["ws"], product_id=state["pid"], source_id="managed", bucket=BUCKET, target_email=TARGET)
    play = PlayConnections(state["accounts"], keys(), clock=lambda: NOW + 1, managed_readers=ManagedPlayReaders(operator, PROJECT, [binding]))
    state["play"].disconnect(state["owner"], state["ws"], state["pid"], "play", expected_revision=1)
    play.connect_managed(state["owner"], state["ws"], state["pid"], "managed", BUCKET)
    state["sales"] = PlaySales(state["accounts"], play, clock=lambda: NOW, downloader_factory=Downloader)
    assert turn_on(state)["reader_email"] == TARGET
    assert made[0]["target_email"] == TARGET


def test_one_failure_never_stops_the_other_apps(state):
    second = state["service"].create_product(state["ws"], "second", "Second", android_package="com.example.second")["id"]
    state["play"].connect(state["owner"], state["ws"], second, "play", BUCKET, state["info"])
    state["google"].put("202612", december(2), december(2, **{"Package ID": "com.example.second", "Item Price": "?"}))
    turn_on(state)
    state["sales"].connect(state["owner"], state["ws"], second, expected_revision=0)
    assert state["sales"].sync_all() == {"connections": 2, "rows": 1, "errors": 1}


def test_the_worker_imports_rates_only_when_someone_uses_sales(state):
    asked, lines = [], []

    def bank(since, until):
        asked.append((until - since).days)
        return [{"day": "2026-12-01", "base": "USD", "quote": "PLN", "rate": 4.0}]

    runtime = PlaySalesRuntime(state["sales"], 3600, log=lines.append, rates=bank)
    assert runtime.step() == {"event": "google_play_sales", "status": "ok", "connections": 0, "rows": 0, "errors": 0, "rates": 0}
    assert asked == []
    state["google"].put("202612", december(2))
    turn_on(state)
    assert runtime.step()["rates"] == 2 and shown(state)["sales_usd"] == 5.0
    assert sum(asked) >= 102 and max(asked) <= 93  # three months and a week before them, within the bank's limit

    def closed(since, until):
        raise OSError("no network")

    assert PlaySalesRuntime(state["sales"], 3600, log=lines.append, rates=closed).step()["rates"] is None


def test_a_report_without_the_feature_creates_no_table(tmp_path):
    service = Service(tmp_path / "plain.sqlite", "https://api.example.test")
    pid = service.create_product("acme", "orbit", "Orbit", android_package="com.example.app")["id"]
    service.report("acme", pid)
    with service.db() as db:
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'google_play_sales%'").fetchone() is None


# --- The private browser API -----------------------------------------------


def test_http_routes_are_owner_only(state):
    from starlette.testclient import TestClient

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.oidc import OidcConfig, OidcLogin
    from fpmeasure.server import create_app

    accounts, key, origin = state["accounts"], "fixture-app-key-at-least-32-characters", "https://app.example.test"
    browser = BrowserAPI(
        OidcLogin(accounts, OidcConfig(issuer="https://id.example.test", client_id="fixture", client_secret="fixture", app_origin=origin)),
        key, play_sales=state["sales"])
    sessions = {role: accounts._start_session(state[role]) for role in ("owner", "viewer")}

    def headers(role="owner"):
        return {"Authorization": "App " + key, "Origin": origin, "X-Fpmeasure-Session": sessions[role].token,
                "X-Fpmeasure-CSRF": sessions[role].csrf_token, "X-Fpmeasure-Workspace": state["ws"]}

    path = f"/internal/app/products/{state['pid']}/google-play-sales"
    with TestClient(create_app(state["service"], {"fixture-legacy-key": state["ws"]}, browser=browser), base_url=state["service"].public_url) as client:
        assert client.get("/internal/app/me", headers=headers()).json()["capabilities"]["google_play_sales"] is True
        assert client.get(path, headers=headers()).json()["connected"] is False
        assert client.get(path, headers=headers("viewer")).status_code == 403
        assert client.put(path, headers=headers("viewer"), json={"expected_revision": 0}).status_code == 403
        assert client.put(path, headers=headers(), json={"expected_revision": 0, "bucket": "x"}).status_code == 400
        assert client.put(path, headers=headers(), json={"expected_revision": 0}).status_code == 201
        assert client.request("DELETE", path, headers=headers("viewer"), json={"expected_revision": 1}).status_code == 403
        assert client.request("DELETE", path, headers=headers(), json={"expected_revision": 1}).json()["connected"] is False
