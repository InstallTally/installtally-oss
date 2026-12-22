"""Whole-app App Store numbers from Apple's Standard reports.

Detailed reports carry campaigns, so Apple leaves small groups out and adds
noise. Their sum is far below the real total. Standard reports have no campaign
but describe the whole app, so product totals must come from them.
"""

import asyncio
import sqlite3

import pytest

from fpmeasure.app_store_commerce import AppStoreCommerce
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.connectors.app_store import ReportError
from fpmeasure.connectors.app_store_commerce import parse_totals
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from test_app_store_commerce import APP, FakeProvider
from test_store_results import WS, apple, product

DOWNLOADS = (
    "Date\tApp Name\tApp Apple Identifier\tDownload Type\tApp Version\tDevice\tPlatform Version\tSource Type\t"
    "Page Type\tPre-Order\tTerritory\tCounts\n"
)
PURCHASES = (
    "Date\tApp Name\tApp Apple Identifier\tPurchase Type\tContent Name\tContent Apple Identifier\tItem Identifier\t"
    "Item Name\tPartner Identifier\tPartner Name\tDisplay Name\tPayment Method\tDevice\tPlatform Version\tSource Type\t"
    "Page Type\tApp Download Date\tPre-Order\tTerritory\tPurchases\tProceeds in USD\tSales in USD\tPaying Users\n"
)


def download(day, kind, count, source="App Store search", app=APP):
    return f"{day}\tApp\t{app}\t{kind}\t1.0\tiPhone\tiOS 18\t{source}\tNo page\t\tPL\t{count}\n"


def purchase(day, downloaded, purchases, proceeds, source="App Store search"):
    return (f"{day}\tApp\t{APP}\tIn-app purchase\tYearly\t1\t\t\t\t\t\tVisa\tiPhone\tiOS 18\t{source}\tNo page\t"
            f"{downloaded}\t\tPL\t{purchases}\t{proceeds}\t9.99\t1\n")


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://links.example.com")
    StoreReports(service)
    AppStoreReports(service)
    return service


def totals(data, family="downloads_total", processing_date="2026-12-14"):
    return parse_totals([data.encode()], family=family, app_id=APP, processing_date=processing_date)


def stored(commerce, pid, data, *, family="downloads_total", instance="i1", processing_date="2026-12-14"):
    commerce.store_totals(pid, family, instance, processing_date, totals(data, family, processing_date))


def test_downloads_are_summed_per_day_kind_and_source():
    rows = totals(DOWNLOADS + download("2026-12-12", "First-time download", 60)
                  + download("2026-12-12", "First-time download", 31)
                  + download("2026-12-12", "Auto-update", 353)
                  + download("2026-12-12", "Redownload", 35, source="Web referrer"))
    assert rows == [
        {"day": "2026-12-12", "item": "auto_update", "source_type": "App Store search", "count": 353, "proceeds_usd": None},
        {"day": "2026-12-12", "item": "first_time_download", "source_type": "App Store search", "count": 91, "proceeds_usd": None},
        {"day": "2026-12-12", "item": "redownload", "source_type": "Web referrer", "count": 35, "proceeds_usd": None},
    ]


def test_purchases_keep_the_day_the_app_was_downloaded():
    rows = totals(PURCHASES + purchase("2026-12-12", "2026-12-10", 2, "12.40")
                  + purchase("2026-12-12", "2026-12-10", -1, "-6.20") + purchase("2026-12-12", "", 5, "40.00"),
                  family="purchases_total")
    assert [(r["item"], r["count"], r["proceeds_usd"]) for r in rows] == [("", 5, 40.0), ("2026-12-10", 1, 6.2)]


def test_a_download_date_after_the_purchase_is_unknown_and_does_not_lose_the_day():
    rows = totals(PURCHASES + purchase("2026-12-12", "2026-12-13", 1, "5.00") + purchase("2026-12-12", "2026-12-10", 2, "12.40"),
                  family="purchases_total")
    assert [(r["item"], r["proceeds_usd"]) for r in rows] == [("", 5.0), ("2026-12-10", 12.4)]


@pytest.mark.parametrize("data, family", [
    (DOWNLOADS.replace("Counts", "Campaign\tCounts") + "", "downloads_total"),           # a Detailed report
    (DOWNLOADS + download("2026-12-12", "First-time download", 5, app="999999999"), "downloads_total"),
    (DOWNLOADS + download("2026-12-12", "Teleport", 5), "downloads_total"),
    (PURCHASES + purchase("2026-12-12", "yesterday", 5, "1.00"), "purchases_total"),
    (PURCHASES, "purchases"),                                                            # not a totals family
])
def test_unexpected_reports_are_rejected_without_echoing_cells(data, family):
    with pytest.raises(ReportError) as error:
        totals(data, family)
    assert not any(cell in str(error.value) for cell in ("999999999", "Teleport", "yesterday"))


def test_product_totals_come_from_the_standard_report(service):
    pid = product(service)
    # What Apple leaves in the Detailed report after hiding small groups.
    apple(service, pid, "2026-12-12", [("first_time_download", "App Store search", 40)])
    commerce = AppStoreCommerce(service)
    stored(commerce, pid, DOWNLOADS + download("2026-12-12", "First-time download", 91)
           + download("2026-12-12", "Redownload", 35, source="Web referrer")
           + download("2026-12-12", "Auto-update", 353))
    store = service.report(WS, pid)["store_results"]["app_store"]
    assert store["totals"] == {"first_time_download": 91, "redownload": 35}
    assert store["days"] == [{"day": "2026-12-12", "report": "standard", "first_time_download": 91, "redownload": 35,
                              "lower_bound": False, "complete": True}]
    assert store["source_id"] == "ios"
    assert store["excluded"]["auto_update"] == 353
    assert store["top_sources"] == [{"source_type": "App Store search", "downloads": 91},
                                    {"source_type": "Web referrer", "downloads": 35}]
    assert (store["lower_bound"], store["report_through"]) == (False, "2026-12-12")


def test_days_without_a_standard_report_keep_the_detailed_count_as_a_lower_bound(service):
    pid = product(service)
    apple(service, pid, "2026-12-11", [("first_time_download", "App Store search", 40)])
    apple(service, pid, "2026-12-12", [("first_time_download", "App Store search", 41)])
    commerce = AppStoreCommerce(service)
    stored(commerce, pid, DOWNLOADS + download("2026-12-12", "First-time download", 91))
    store = service.report(WS, pid)["store_results"]["app_store"]
    assert store["days"] == [
        {"day": "2026-12-11", "report": "detailed", "first_time_download": 40, "redownload": 0, "lower_bound": True, "complete": True},
        {"day": "2026-12-12", "report": "standard", "first_time_download": 91, "redownload": 0, "lower_bound": False, "complete": True},
    ]
    assert (store["lower_bound"], store["first_period"], store["report_through"]) == (True, "2026-12-11", "2026-12-12")
    only = service.report(WS, pid, since="2026-12-12", until="2026-12-12")["store_results"]["app_store"]
    assert (only["totals"]["first_time_download"], only["lower_bound"]) == (91, False)


def test_a_standard_source_chosen_by_the_customer_is_not_marked_as_a_lower_bound(service):
    pid = product(service)
    apple(service, pid, "2026-12-12", [("first_time_download", "App Store search", 91)], variant="standard")
    store = service.report(WS, pid)["store_results"]["app_store"]
    assert (store["totals"]["first_time_download"], store["lower_bound"]) == (91, False)


def test_a_later_instance_replaces_the_whole_day_and_an_older_one_does_not(service):
    pid = product(service)
    commerce = AppStoreCommerce(service)
    stored(commerce, pid, DOWNLOADS + download("2026-12-13", "First-time download", 91)
           + download("2026-12-13", "Redownload", 9), instance="late", processing_date="2026-12-15")
    stored(commerce, pid, DOWNLOADS + download("2026-12-13", "First-time download", 12), instance="early",
           processing_date="2026-12-14")
    assert service.report(WS, pid)["store_results"]["app_store"]["totals"] == {"first_time_download": 91, "redownload": 9}
    stored(commerce, pid, DOWNLOADS + download("2026-12-13", "First-time download", 95), instance="corrected",
           processing_date="2026-12-16")
    assert service.report(WS, pid)["store_results"]["app_store"]["totals"] == {"first_time_download": 95, "redownload": 0}
    assert commerce.known(pid, "downloads_total", "DAILY") == {"late", "early", "corrected"}


def test_totals_without_a_connected_source_never_name_one(service):
    pid = product(service)
    stored(AppStoreCommerce(service), pid, DOWNLOADS + download("2026-12-12", "First-time download", 91))
    store = service.report(WS, pid)["store_results"]["app_store"]
    assert (store["source_id"], store["totals"]["first_time_download"]) == (None, 91)


def test_the_newest_standard_report_wins_wherever_it_was_imported(service):
    pid = product(service)
    commerce = AppStoreCommerce(service)
    stored(commerce, pid, DOWNLOADS + download("2026-12-12", "First-time download", 12), processing_date="2026-12-13")
    apple(service, pid, "2026-12-12", [("first_time_download", "App Store search", 40)], source="det")
    apple(service, pid, "2026-12-12", [("first_time_download", "App Store search", 95)], source="std", variant="standard")
    with service.db() as db:
        db.execute("UPDATE app_store_periods SET processing_date='2026-12-15' WHERE source_id='std'")
    assert service.report(WS, pid)["store_results"]["app_store"]["totals"]["first_time_download"] == 95
    stored(commerce, pid, DOWNLOADS + download("2026-12-12", "First-time download", 97), instance="i2", processing_date="2026-12-16")
    assert service.report(WS, pid)["store_results"]["app_store"]["totals"]["first_time_download"] == 97


def test_a_busy_database_is_retried_and_not_recorded_as_a_bad_report(service, monkeypatch):
    pid = product(service)
    commerce = AppStoreCommerce(service)
    provider = FakeProvider({("App Downloads Standard", "DAILY"): [
        {"instance_id": "d1", "processing_date": "2026-12-14", "segments": [
            (DOWNLOADS + download("2026-12-12", "First-time download", 91)).encode()]}]})

    def busy(*args):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(commerce, "store_totals", busy)
        result = asyncio.run(commerce.sync(provider, pid, APP, "req"))
    assert (result["imported"], result["failed"], result["errors"]) == (0, 0, 1)
    assert asyncio.run(commerce.sync(provider, pid, APP, "req"))["imported"] == 1


def test_sync_imports_daily_standard_reports_once(service):
    pid = product(service)
    commerce = AppStoreCommerce(service)
    provider = FakeProvider({
        ("App Downloads Standard", "DAILY"): [{"instance_id": "d1", "processing_date": "2026-12-14", "segments": [
            (DOWNLOADS + download("2026-12-12", "First-time download", 91)).encode()]}],
        ("App Store Purchases Standard", "DAILY"): [
            {"instance_id": "p1", "processing_date": "2026-12-14", "segments": [
                (PURCHASES + purchase("2026-12-12", "2026-12-10", 2, "12.40")).encode()]},
            {"instance_id": "bad", "processing_date": "2026-12-15", "segments": [b"not a report"]}],
    })
    result = asyncio.run(commerce.sync(provider, pid, APP, "req"))
    assert (result["imported"], result["failed"], result["errors"]) == (2, 1, 0)
    assert commerce.known(pid, "purchases_total", "DAILY") == {"p1"} | {"bad"}
    assert asyncio.run(commerce.sync(provider, pid, APP, "req"))["imported"] == 0
    assert {g for name, g, _ in provider.calls if "Standard" in name} == {"DAILY"}
