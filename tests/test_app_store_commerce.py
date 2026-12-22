"""App Store purchases and subscription events per campaign.

Apple's Purchases and Subscription Event reports carry the campaign of the
original download. They are thresholded like the download reports, so revenue
per campaign is a lower bound and often absent. Proceeds are in USD; a return on
ad spend in another currency needs a stored exchange rate, never a guess.
"""

import asyncio

import pytest

from fpmeasure.app_store_commerce import AppStoreCommerce, CommerceRuntime
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.connectors.app_store import ReportError
from fpmeasure.connectors.app_store_commerce import parse_commerce
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from test_store_results import WS, product

APP = "123456789"
PURCHASES = (
    "Date\tApp Name\tApp Apple Identifier\tPurchase Type\tContent Name\tContent Apple Identifier\tItem Identifier\t"
    "Item Name\tDisplay Name\tPayment Method\tDevice\tPlatform Version\tSource Type\tSource Info\tCampaign\tPage Type\t"
    "Page Title\tApp Download Date\tPre-Order\tTerritory\tPurchases\tProceeds in USD\tSales in USD\tPaying Users\n"
)
EVENTS = (
    "Event Date\tApp Name\tApp Apple Identifier\tEvent Group\tEvent Name\tSubscription Name\tOffer Name\tVanity Code\t"
    "App Download Source Type\tCampaign\tPage Title\tTerritory\tCounts\n"
)


def purchase(day, campaign, purchases, proceeds, sales="1.00", payers=5, content="Yearly", device="iPhone"):
    return (f"{day}\tApp\t{APP}\tIn-app purchase\t{content}\t1\t\t\t\tVisa\t{device}\tiOS 18\tApp referrer\t\t"
            f"{campaign}\tNo page\tNo page\t\t\tPL\t{purchases}\t{proceeds}\t{sales}\t{payers}\n")


def event(day, campaign, name, count, group="Offer start"):
    return f"{day}\tApp\t{APP}\t{group}\t{name}\tYearly\t\t\tApp referrer\t{campaign}\tNo page\tPL\t{count}\n"


def test_purchases_are_summed_per_period_campaign_and_product():
    data = (PURCHASES + purchase("2026-12-07", "fp_a", 5, "21.10") + purchase("2026-12-07", "fp_a", 6, "8.90", device="iPad")
            + purchase("2026-12-07", "", 10, "43.45")).encode()
    rows = parse_commerce(data, family="purchases", app_id=APP, granularity="WEEKLY", processing_date="2026-12-18")
    assert rows == [
        {"period_start": "2026-12-07", "period_end": "2026-12-13", "campaign": "", "territory": "PL", "item": "Yearly",
         "count": 10, "proceeds_usd": 43.45, "sales_usd": 1.0, "paying_users": 5},
        {"period_start": "2026-12-07", "period_end": "2026-12-13", "campaign": "fp_a", "territory": "PL", "item": "Yearly",
         "count": 11, "proceeds_usd": 30.0, "sales_usd": 2.0, "paying_users": 10},
    ]


def test_subscription_events_keep_the_event_name_and_campaign():
    data = (EVENTS + event("2026-12-13", "fp_a", "Free trial start activation", 8)
            + event("2026-12-13", "fp_a", "Full price from free trial", 5, group="Paid subscription from offer")).encode()
    rows = parse_commerce(data, family="subscription_events", app_id=APP, granularity="DAILY", processing_date="2026-12-15")
    assert [(r["item"], r["count"], r["campaign"]) for r in rows] == [
        ("Free trial start activation", 8, "fp_a"), ("Full price from free trial", 5, "fp_a")]
    assert rows[0]["proceeds_usd"] is None


@pytest.mark.parametrize("data", [
    b"Date\tPurchases\n2026-12-07\t5\n",                                    # not the documented columns
    (PURCHASES + purchase("2026-12-07", "fp_a", 5, "21.10").replace(APP, "999999999")).encode(),  # another app
    (PURCHASES + purchase("2026-12-07", "fp_a", "many", "21.10")).encode(),  # not a number
    (PURCHASES + purchase("2026-12-08", "fp_a", 5, "21.10")).encode(),       # weekly period must start on Monday
])
def test_unexpected_reports_are_rejected_without_echoing_cells(data):
    with pytest.raises(ReportError) as error:
        parse_commerce(data, family="purchases", app_id=APP, granularity="WEEKLY", processing_date="2026-12-18")
    assert "fp_a" not in str(error.value) and "999999999" not in str(error.value)


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://links.example.com")
    StoreReports(service)
    AppStoreReports(service)
    return service


def rows_for(token, *periods):
    return [{"period_start": a, "period_end": b, "campaign": token, "territory": "PL", "item": "Yearly",
             "count": n, "proceeds_usd": usd, "sales_usd": usd, "paying_users": n} for a, b, n, usd in periods]


def spend(service, pid, token, days, currency="PLN"):
    service.import_spend(WS, pid, [
        {"day": d, "channel": "meta", "campaign": token, "ad": "", "country": "PL", "currency": currency,
         "spend": s, "clicks": 1, "platform": "ios"} for d, s in days], "meta")


def ios(service, pid, link, **dates):
    report = service.report(WS, pid, **dates)
    return next(r for r in report["link_results"] if r["link_id"] == link["id"])["economics"]["ios"]


def test_a_newer_instance_replaces_a_period_and_an_older_one_does_not(service):
    pid = product(service)
    commerce = AppStoreCommerce(service)
    commerce.store(pid, "purchases", "WEEKLY", "i2", "2026-12-19", rows_for("fp_a", ("2026-12-07", "2026-12-13", 6, 30.0)))
    commerce.store(pid, "purchases", "WEEKLY", "i1", "2026-12-18", rows_for("fp_a", ("2026-12-07", "2026-12-13", 5, 20.0)))
    assert commerce.known(pid, "purchases", "WEEKLY") == {"i1", "i2"}
    with service.db() as db:
        assert db.execute("SELECT count, proceeds_usd FROM app_store_commerce_rows").fetchall()[0][:] == (6, 30.0)
    commerce.store(pid, "purchases", "WEEKLY", "i3", "2026-12-20", rows_for("fp_a", ("2026-12-07", "2026-12-13", 7, 35.0)))
    with service.db() as db:
        assert [tuple(r) for r in db.execute("SELECT count, proceeds_usd FROM app_store_commerce_rows")] == [(7, 35.0)]


def test_return_on_ad_spend_from_apple_proceeds_is_converted_with_a_stored_rate(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token = link["campaign_token"]
    commerce = AppStoreCommerce(service)
    commerce.store(pid, "purchases", "WEEKLY", "w1", "2026-12-18", rows_for(token, ("2026-12-07", "2026-12-13", 5, 20.0)))
    commerce.store(pid, "purchases", "DAILY", "d1", "2026-12-15", rows_for(token, ("2026-12-13", "2026-12-13", 5, 9.0)))
    spend(service, pid, token, [("2026-12-12", 16.0), ("2026-12-13", 24.0), ("2026-12-14", 30.0)])
    result = ios(service, pid, link)
    assert result["roas"] is None and result["roas_status"] == "exchange_rate_unknown"
    assert result["revenue_usd"] == 20.0  # the day inside the week is not counted twice
    service.import_exchange_rates([{"day": "2026-12-11", "base": "USD", "quote": "PLN", "rate": 4.0}], "nbp")
    result = ios(service, pid, link)
    assert result["revenue"] == 80.0 and result["currency"] == "PLN"
    assert result["exchange_rate"] == 4.0 and result["revenue_source"] == "app_store_purchases"
    assert result["roas_through"] == "2026-12-13" and result["roas_spend"] == 40.0
    assert result["roas"] == pytest.approx(2.0)
    assert result["roas_status"] == "at_least"  # Apple withholds small rows, so revenue is a lower bound


def test_spend_in_usd_needs_no_rate_and_missing_campaign_revenue_stays_unknown(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    other = service.create_link(WS, pid, "other", "meta", "PL", "h2")
    commerce = AppStoreCommerce(service)
    commerce.store(pid, "purchases", "DAILY", "d1", "2026-12-15",
                   rows_for(link["campaign_token"], ("2026-12-13", "2026-12-13", 5, 9.0)))
    for l in (link, other):
        spend(service, pid, l["campaign_token"], [("2026-12-13", 18.0)], currency="USD")
    assert ios(service, pid, link)["roas"] == pytest.approx(0.5)
    hidden = ios(service, pid, other)
    assert hidden["roas"] is None and hidden["roas_status"] == "revenue_unknown" and hidden["revenue"] is None


def test_an_exchange_rate_older_than_a_week_is_not_used(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    AppStoreCommerce(service).store(pid, "purchases", "DAILY", "d1", "2026-12-15",
                                    rows_for(link["campaign_token"], ("2026-12-13", "2026-12-13", 5, 9.0)))
    spend(service, pid, link["campaign_token"], [("2026-12-13", 18.0)])
    service.import_exchange_rates([{"day": "2026-12-01", "base": "USD", "quote": "PLN", "rate": 4.0}], "nbp")
    assert ios(service, pid, link)["roas_status"] == "exchange_rate_unknown"


def test_trial_and_paid_starts_per_campaign_come_from_subscription_events(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token = link["campaign_token"]
    assert ios(service, pid, link)["trial_starts"] is None
    commerce = AppStoreCommerce(service)
    base = {"period_start": "2026-12-13", "period_end": "2026-12-13", "campaign": token, "territory": "PL",
            "proceeds_usd": None, "sales_usd": None, "paying_users": None}
    commerce.store(pid, "subscription_events", "DAILY", "e1", "2026-12-15", [
        base | {"item": "Free trial start activation", "count": 8},
        base | {"item": "Full price from free trial", "count": 5},
        base | {"item": "Full price subscription start activation", "count": 6},
        base | {"item": "Full price renewal", "count": 40},
    ])
    result = ios(service, pid, link)
    assert result["trial_starts"] == 8 and result["paid_starts"] == 11


class FakeProvider:
    def __init__(self, reports):
        self.reports, self.calls = reports, []

    async def fetch_report_segments(self, *, app_id, request_id, names, granularity, skip, limit):
        self.calls.append((sorted(names)[0], granularity, sorted(skip)))
        return [i for i in self.reports.get((sorted(names)[0], granularity), []) if i["instance_id"] not in skip][:limit]


def test_sync_imports_new_instances_once_and_survives_a_bad_report(service):
    pid = product(service)
    commerce = AppStoreCommerce(service)
    good = (PURCHASES + purchase("2026-12-07", "fp_a", 5, "21.10")).encode()
    provider = FakeProvider({
        ("App Store Purchases Detailed", "WEEKLY"): [
            {"instance_id": "w1", "processing_date": "2026-12-18", "segments": [good]}],
        ("App Store Subscription Event Report Detailed", "DAILY"): [
            {"instance_id": "bad", "processing_date": "2026-12-15", "segments": [b"not a report"]}],
    })
    result = asyncio.run(commerce.sync(provider, pid, APP, "req"))
    assert result["imported"] == 1 and result["failed"] == 1
    assert commerce.known(pid, "purchases", "WEEKLY") == {"w1"}
    again = asyncio.run(commerce.sync(provider, pid, APP, "req"))
    assert again["imported"] == 0
    assert ("App Store Purchases Detailed", "WEEKLY", ["w1"]) in provider.calls


def test_runtime_step_never_raises_and_reports_counts(service):
    class Connections:
        def __init__(self, service): self.service = service
        def commerce_readers(self): raise RuntimeError("PRIVATE_VALUE")
    lines = []
    runtime = CommerceRuntime(Connections(service), AppStoreCommerce(service), 3600, log=lines.append)
    line = runtime.step()
    assert line == {"event": "app_store_commerce", "status": "error", "error": "RuntimeError"} and lines == [line]


def test_downloader_returns_new_instances_of_a_named_report_with_verified_segments():
    import gzip
    import hashlib

    from cryptography.hazmat.primitives.asymmetric import ec

    from fpmeasure.connectors.app_store_download import AppleDownloadError
    from test_app_store_download import URL, downloader, item, page

    body = gzip.compress((PURCHASES + purchase("2026-12-07", "fp_a", 5, "21.10")).encode())
    request = page([item("analyticsReportRequests", "request-1", accessType="ONGOING", stoppedDueToInactivity=False)])
    reports = page([
        item("analyticsReports", "report-1", name="App Store Downloads Detailed", category="APP_STORE_COMMERCE"),
        item("analyticsReports", "report-9", name="App Store Purchases Detailed", category="COMMERCE"),
    ])
    instances = page([
        item("analyticsReportInstances", "old", processingDate="2026-12-11", granularity="WEEKLY"),
        item("analyticsReportInstances", "new", processingDate="2026-12-18", granularity="WEEKLY"),
    ])
    segments = page([item("analyticsReportSegments", "part-1", url=URL, sizeInBytes=len(body),
                          checksum=hashlib.md5(body, usedforsecurity=False).hexdigest())])
    key = ec.generate_private_key(ec.SECP256R1())
    client, net = downloader(key, [request, reports, instances, segments, body])
    got = asyncio.run(client.fetch_report_segments(
        app_id=APP, request_id="request-1", names=frozenset({"App Store Purchases Detailed"}),
        granularity="WEEKLY", skip={"old"}, limit=5))
    assert [(i["instance_id"], i["processing_date"]) for i in got] == [("new", "2026-12-18")]
    assert parse_commerce(got[0]["segments"], family="purchases", app_id=APP, granularity="WEEKLY",
                          processing_date="2026-12-18")[0]["count"] == 5
    assert b"Bearer" not in b"".join(net.streams[-1].sent)  # storage never receives the API token
    # A report the account does not have gives nothing; a request that is not this app's fails.
    client, _ = downloader(key, [request, page([reports["data"][0]])])
    assert asyncio.run(client.fetch_report_segments(
        app_id=APP, request_id="request-1", names=frozenset({"App Store Purchases Detailed"}),
        granularity="WEEKLY", skip=set(), limit=5)) == []
    client, _ = downloader(key, [request])
    with pytest.raises(AppleDownloadError):
        asyncio.run(client.fetch_report_segments(
            app_id=APP, request_id="request-2", names=frozenset({"App Store Purchases Detailed"}),
            granularity="WEEKLY", skip=set(), limit=5))


def test_nbp_rates_are_parsed_and_implausible_values_rejected():
    import io
    import json
    from datetime import date

    from fpmeasure.connectors.nbp import fetch_usd_pln

    def opener(payload):
        return lambda url, timeout: io.BytesIO(json.dumps(payload).encode())

    rows = fetch_usd_pln(date(2026, 12, 1), date(2026, 12, 14),
                         opener=opener({"rates": [{"effectiveDate": "2026-12-11", "mid": 3.6512}]}))
    assert rows == [{"day": "2026-12-11", "base": "USD", "quote": "PLN", "rate": 3.6512}]
    with pytest.raises(ValueError):
        fetch_usd_pln(date(2026, 12, 1), date(2026, 12, 14),
                      opener=opener({"rates": [{"effectiveDate": "2026-12-11", "mid": 365.12}]}))


DOWNLOADS = "Date\tApp Name\tApp Apple Identifier\tDownload Type\tDevice\tSource Type\tCampaign\tTerritory\tCounts\n"


def download(day, campaign, kind, count, device="iPhone"):
    return f"{day}\tApp\t{APP}\t{kind}\t{device}\tApp referrer\t{campaign}\tPL\t{count}\n"


def test_weekly_downloads_are_summed_per_campaign_and_download_type():
    data = (DOWNLOADS + download("2026-12-07", "fp_a", "First-time download", 9)
            + download("2026-12-07", "fp_a", "First-time download", 6, device="iPad")
            + download("2026-12-07", "fp_a", "Redownload", 5) + download("2026-12-07", "", "Auto-update", 300)).encode()
    rows = parse_commerce(data, family="downloads", app_id=APP, granularity="WEEKLY", processing_date="2026-12-18")
    assert [(r["campaign"], r["item"], r["count"]) for r in rows] == [
        ("", "auto_update", 300), ("fp_a", "first_time_download", 15), ("fp_a", "redownload", 5)]
    with pytest.raises(ReportError):
        parse_commerce((DOWNLOADS + download("2026-12-07", "fp_a", "Sideload", 1)).encode(), family="downloads",
                       app_id=APP, granularity="WEEKLY", processing_date="2026-12-18")


def test_link_installs_use_automatically_imported_weekly_downloads_without_counting_twice(service):
    from test_apple_granularities import period

    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token = link["campaign_token"]
    commerce = AppStoreCommerce(service)
    base = {"period_start": "2026-12-07", "period_end": "2026-12-13", "campaign": token, "territory": "PL",
            "proceeds_usd": None, "sales_usd": None, "paying_users": None}
    commerce.store(pid, "downloads", "WEEKLY", "w1", "2026-12-18", [
        base | {"item": "first_time_download", "count": 15}, base | {"item": "redownload", "count": 5}])
    period(service, pid, "daily", "DAILY", "2026-12-13", "2026-12-13", [("first_time_download", None, 20)])
    period(service, pid, "daily", "DAILY", "2026-12-14", "2026-12-14", [("first_time_download", token, 6)])
    report = service.report(WS, pid)
    apple = next(r for r in report["link_results"] if r["link_id"] == link["id"])["app_store"]
    assert apple["downloads"] == {"first_time_download": 21, "redownload": 5}
    assert apple["granularities"] == ["WEEKLY", "DAILY"] and apple["lower_bound"] is True
    assert apple["report_through"] == "2026-12-14"
    # The same week from an operator-managed weekly source is not added on top.
    period(service, pid, "weekly", "WEEKLY", "2026-12-07", "2026-12-13", [("first_time_download", token, 15)])
    again = next(r for r in service.report(WS, pid)["link_results"] if r["link_id"] == link["id"])["app_store"]
    assert again["downloads"]["first_time_download"] == 21
    # Product totals still come from daily rows only.
    assert report["store_results"]["app_store"]["totals"]["first_time_download"] == 26


def test_detailed_downloads_are_synced_weekly_and_monthly_but_not_daily(service):
    pid = product(service)
    provider = FakeProvider({})
    asyncio.run(AppStoreCommerce(service).sync(provider, pid, APP, "req"))
    downloads = [(name, gran) for name, gran, _ in provider.calls if "Downloads Detailed" in name]
    assert sorted(g for _, g in downloads) == ["MONTHLY", "WEEKLY"]


ENGAGEMENT = (
    "Date\tApp Name\tApp Apple Identifier\tEvent\tPage Type\tPage Title\tSource Type\tSource Info\tCampaign\t"
    "Engagement Type\tDevice\tPlatform Version\tTerritory\tCounts\tUnique Counts\n"
)


def view(day, campaign, name, count, source="com.facebook.Facebook"):
    return (f"{day}\tApp\t{APP}\t{name}\tStore sheet\tVarious\tApp referrer\t{source}\t{campaign}\t\tiPhone\tiOS 26\t"
            f"PL\t{count}\t{count}\n")


def viewed(token, item, *periods):
    return [{"period_start": a, "period_end": b, "campaign": token, "territory": "PL", "item": item, "count": n,
             "proceeds_usd": None, "sales_usd": None, "paying_users": None} for a, b, n in periods]


def app_store(service, pid, link, **dates):
    return next(r for r in service.report(WS, pid, **dates)["link_results"] if r["link_id"] == link["id"])["app_store"]


def test_store_views_are_summed_per_campaign_and_event():
    data = (ENGAGEMENT + view("2026-12-13", "fp_a", "Page view", 30)
            + view("2026-12-13", "fp_a", "Page view", 14, source="com.burbn.instagram")
            + view("2026-12-13", "fp_a", "Impression", 15) + view("2026-12-13", "", "Tap", 9)).encode()
    rows = parse_commerce(data, family="engagement", app_id=APP, granularity="DAILY", processing_date="2026-12-14")
    assert [(r["campaign"], r["item"], r["count"]) for r in rows] == [
        ("", "Tap", 9), ("fp_a", "Impression", 15), ("fp_a", "Page view", 44)]


def test_store_views_are_synced_daily_and_monthly(service):
    provider = FakeProvider({})
    asyncio.run(AppStoreCommerce(service).sync(provider, product(service), APP, "req"))
    assert sorted(g for name, g, _ in provider.calls if name == "App Store Discovery and Engagement Detailed") == [
        "DAILY", "MONTHLY"]


def test_a_link_shows_store_views_before_apple_lists_its_downloads(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    quiet = service.create_link(WS, pid, "quiet", "meta", "PL", "h2")
    token, commerce = link["campaign_token"], AppStoreCommerce(service)
    assert app_store(service, pid, link)["store_views"] is None
    commerce.store(pid, "engagement", "DAILY", "d1", "2026-12-15", [
        *viewed(token, "Page view", ("2026-12-12", "2026-12-12", 35), ("2026-12-13", "2026-12-13", 44)),
        *viewed(token, "Impression", ("2026-12-12", "2026-12-12", 6)), *viewed("", "Tap", ("2026-12-14", "2026-12-14", 9))])
    result = app_store(service, pid, link)
    assert result["status"] == "no_report" and result["downloads"] is None  # views are never installs
    assert result["store_views"] == {"page_views": 79, "impressions": 6, "first_period": "2026-12-12",
                                     "report_through": "2026-12-14", "lower_bound": True}
    assert app_store(service, pid, quiet)["store_views"] is None  # not named is unknown, not zero
    assert app_store(service, pid, link, since="2026-12-13")["store_views"]["page_views"] == 44
    assert app_store(service, pid, link, until="2026-12-11")["store_views"] is None


def test_a_month_and_its_days_are_not_added_and_the_larger_minimum_wins(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token, commerce = link["campaign_token"], AppStoreCommerce(service)
    commerce.store(pid, "engagement", "DAILY", "d1", "2026-12-01", viewed(
        token, "Page view", ("2026-11-28", "2026-11-28", 20), ("2026-11-29", "2026-11-29", 25), ("2026-12-01", "2026-12-01", 7)))
    commerce.store(pid, "engagement", "MONTHLY", "m1", "2026-12-05", viewed(token, "Page view", ("2026-11-01", "2026-11-30", 30)))
    assert app_store(service, pid, link)["store_views"]["page_views"] == 52  # the days named more than the month
    commerce.store(pid, "engagement", "MONTHLY", "m2", "2026-12-06", viewed(token, "Page view", ("2026-11-01", "2026-11-30", 569)))
    assert app_store(service, pid, link)["store_views"]["page_views"] == 576
    # Half of November cannot use the whole month.
    assert app_store(service, pid, link, since="2026-11-15", until="2026-11-30")["store_views"]["page_views"] == 45


def test_store_views_follow_the_published_contract(service):
    from jsonschema import Draft202012Validator

    from fpmeasure.public_contracts import build_openapi

    schema = build_openapi()
    stores = schema["components"]["schemas"]["Report"]["properties"]["link_results"]["items"]["properties"]
    assert "store_views" in stores["app_store"]["required"]
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    service.create_link(WS, pid, "quiet", "meta", "PL", "h2")
    AppStoreCommerce(service).store(pid, "engagement", "DAILY", "d1", "2026-12-15", viewed(
        link["campaign_token"], "Page view", ("2026-12-12", "2026-12-12", 35)))
    Draft202012Validator({"$ref": "#/components/schemas/Report", "components": schema["components"]}).validate(
        service.report(WS, pid))
