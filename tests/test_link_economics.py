"""Cost per install and return on ad spend per campaign link and platform.

A ratio is shown only when its inputs are matched by the link's campaign token,
carry the same platform and currency, and cover the same days. Anything else
stays unknown: a store that has not reported a link is not zero installs, and
spend for days a store has not reported yet is left out of the cost per install.
"""

import pytest

from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports
from test_store_results import WS, apple, play, product


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://links.example.com")
    StoreReports(service)
    AppStoreReports(service)
    return service


def link(service, pid, name="pl_android_h1"):
    return service.create_link(WS, pid, name, "meta", "PL", "h1")


def spend(service, pid, rows, source="meta"):
    base = {"channel": "meta", "ad": "", "country": "PL", "currency": "PLN", "clicks": 10}
    return service.import_spend(WS, pid, [base | r for r in rows], source)


def economics(service, pid, link_id, **kwargs):
    results = service.report(WS, pid, **kwargs)["link_results"]
    return next(r for r in results if r["link_id"] == link_id)["economics"]


def play_campaign(service, pid, token, days):
    play(service, pid, "traffic_source",
         [(day, "Ads and referrals", "meta", token, count) for day, count in days], month="2026-12")


def test_android_cost_per_install_uses_spend_for_the_days_google_play_reported(service):
    pid = product(service)
    l = link(service, pid)
    play_campaign(service, pid, l["campaign_token"], [("2026-12-12", 4), ("2026-12-13", 6)])
    spend(service, pid, [
        {"day": "2026-12-12", "campaign": l["campaign_token"], "platform": "android", "spend": 16.0},
        {"day": "2026-12-13", "campaign": l["campaign_token"], "platform": "android", "spend": 30.0},
        {"day": "2026-12-14", "campaign": l["campaign_token"], "platform": "android", "spend": 30.0},
    ])
    android = economics(service, pid, l["id"])["android"]
    assert android["spend"] == 76.0 and android["currency"] == "PLN"
    assert android["installs"] == 10
    # 2026-12-14 is after the last reported Play day, so its spend is left out.
    assert android["cpi_spend"] == 46.0 and android["cpi_through"] == "2026-12-13"
    assert android["cpi"] == pytest.approx(4.6)
    assert android["cpi_status"] == "ok"


def test_spend_can_name_the_link_instead_of_its_token(service):
    pid = product(service)
    l = link(service, pid)
    play_campaign(service, pid, l["campaign_token"], [("2026-12-12", 5)])
    spend(service, pid, [{"day": "2026-12-12", "campaign": "pl_android_h1", "platform": "android", "spend": 10.0}])
    assert economics(service, pid, l["id"])["android"]["cpi"] == pytest.approx(2.0)


def test_a_link_the_store_has_not_listed_has_unknown_installs_not_zero(service):
    pid = product(service)
    l = link(service, pid)
    play_campaign(service, pid, "fp_someoneelse", [("2026-12-12", 5)])
    spend(service, pid, [{"day": "2026-12-12", "campaign": l["campaign_token"], "platform": "android", "spend": 10.0}])
    android = economics(service, pid, l["id"])["android"]
    assert android["installs"] is None and android["cpi"] is None
    assert android["cpi_status"] == "installs_unknown"
    assert android["spend"] == 10.0


def test_spend_without_a_platform_is_not_split_between_the_stores(service):
    pid = product(service)
    l = link(service, pid)
    play_campaign(service, pid, l["campaign_token"], [("2026-12-12", 5)])
    spend(service, pid, [{"day": "2026-12-12", "campaign": l["campaign_token"], "spend": 10.0}])
    result = economics(service, pid, l["id"])
    assert result["unassigned_spend"] == [{"currency": "PLN", "spend": 10.0}]
    assert result["android"]["spend"] is None
    assert result["android"]["cpi_status"] == "no_platform_spend"
    assert result["ios"]["cpi_status"] == "no_platform_spend"


def test_ios_cost_per_install_counts_first_time_downloads_and_flags_hidden_counts(service):
    pid = product(service)
    l = link(service, pid, "pl_ios_h1")
    token = l["campaign_token"]
    apple_rows(service, pid, "2026-12-12", token, [("first_time_download", 6), ("redownload", 3)])
    apple_rows(service, pid, "2026-12-13", token, [("first_time_download", 4), ("first_time_download", None)])
    spend(service, pid, [
        {"day": "2026-12-12", "campaign": token, "platform": "ios", "spend": 20.0},
        {"day": "2026-12-13", "campaign": token, "platform": "ios", "spend": 30.0},
    ])
    ios = economics(service, pid, l["id"])["ios"]
    assert ios["installs"] == 10  # redownloads are not new installs
    assert ios["installs_lower_bound"] is True
    assert ios["cpi"] == pytest.approx(5.0)
    assert ios["cpi_status"] == "at_most"  # more hidden installs can only lower it


def apple_rows(service, pid, period, token, rows):
    import json
    apple(service, pid, period, [])
    with service.db() as db:
        for position, (kind, count) in enumerate(rows):
            db.execute(
                "INSERT INTO app_store_rows VALUES (?,?,?,?,?,?)",
                (pid, "ios", period, position,
                 json.dumps({"download_type": kind, "source_type": "App referrer",
                             "territory": "PL", "campaign": token}), count),
            )


def test_return_on_ad_spend_needs_campaign_revenue_in_the_same_currency(service):
    pid = product(service)
    l = link(service, pid)
    token = l["campaign_token"]
    spend(service, pid, [
        {"day": "2026-12-12", "campaign": token, "platform": "android", "spend": 40.0},
        {"day": "2026-12-13", "campaign": token, "platform": "android", "spend": 60.0},
        {"day": "2026-12-14", "campaign": token, "platform": "android", "spend": 50.0},
    ])
    assert economics(service, pid, l["id"])["android"]["roas_status"] == "revenue_unknown"
    service.import_outcomes(WS, pid, [
        {"day": "2026-12-12", "channel": "meta", "campaign": token, "country": "PL", "platform": "android",
         "installs": 0, "revenue": 30.0, "currency": "PLN"},
        {"day": "2026-12-13", "channel": "meta", "campaign": token, "country": "PL", "platform": "android",
         "installs": 0, "revenue": 45.0, "currency": "PLN"},
        {"day": "2026-12-13", "channel": "meta", "campaign": token, "country": "PL", "platform": "ios",
         "installs": 0, "revenue": 999.0, "currency": "PLN"},
    ], "revenuecat")
    android = economics(service, pid, l["id"])["android"]
    assert android["revenue"] == 75.0 and android["revenue_source"] == "revenuecat"
    # Revenue is known through 2026-12-13, so spend after that day is left out.
    assert android["roas_spend"] == 100.0 and android["roas_through"] == "2026-12-13"
    assert android["roas"] == pytest.approx(0.75)
    assert android["roas_status"] == "ok"


def test_revenue_in_another_currency_or_from_two_sources_gives_no_ratio(service):
    pid = product(service)
    l = link(service, pid)
    token = l["campaign_token"]
    spend(service, pid, [{"day": "2026-12-12", "campaign": token, "platform": "android", "spend": 40.0}])
    row = {"day": "2026-12-12", "channel": "meta", "campaign": token, "country": "PL", "platform": "android", "installs": 0}
    service.import_outcomes(WS, pid, [row | {"revenue": 10.0, "currency": "USD"}], "revenuecat")
    android = economics(service, pid, l["id"])["android"]
    assert android["roas"] is None and android["roas_status"] == "currency_mismatch"
    service.import_outcomes(WS, pid, [row | {"revenue": 10.0, "currency": "PLN"}], "revenuecat")
    service.import_outcomes(WS, pid, [row | {"revenue": 12.0, "currency": "PLN"}], "apple")
    android = economics(service, pid, l["id"])["android"]
    assert android["roas"] is None and android["roas_status"] == "overlapping_revenue_sources"


def test_spend_in_two_currencies_gives_no_ratio(service):
    pid = product(service)
    l = link(service, pid)
    play_campaign(service, pid, l["campaign_token"], [("2026-12-12", 5)])
    spend(service, pid, [{"day": "2026-12-12", "campaign": l["campaign_token"], "platform": "android", "spend": 10.0}])
    spend(service, pid, [{"day": "2026-12-12", "campaign": l["campaign_token"], "platform": "android", "spend": 3.0,
                          "currency": "USD"}], source="meta-usd")
    android = economics(service, pid, l["id"])["android"]
    assert android["cpi"] is None and android["cpi_status"] == "mixed_currencies"


def test_no_spend_and_test_mode(service):
    pid = product(service)
    l = link(service, pid)
    play_campaign(service, pid, l["campaign_token"], [("2026-12-12", 5)])
    android = economics(service, pid, l["id"])["android"]
    assert android["spend"] is None and android["cpi_status"] == "no_platform_spend"
    test_link = service.create_link(WS, pid, "qa", "test", "PL", "qa", test_mode=True)
    assert economics(service, pid, test_link["id"], test_mode=True) is None


def test_date_range_limits_spend_installs_and_revenue(service):
    pid = product(service)
    l = link(service, pid)
    token = l["campaign_token"]
    play_campaign(service, pid, token, [("2026-12-12", 4), ("2026-12-13", 6)])
    spend(service, pid, [
        {"day": "2026-12-12", "campaign": token, "platform": "android", "spend": 16.0},
        {"day": "2026-12-13", "campaign": token, "platform": "android", "spend": 30.0},
    ])
    android = economics(service, pid, l["id"], since="2026-12-13", until="2026-12-13")["android"]
    assert (android["spend"], android["installs"], android["cpi"]) == (30.0, 6, pytest.approx(5.0))


def test_spend_platform_is_validated_and_same_day_rows_per_platform_coexist(service):
    pid = product(service)
    l = link(service, pid)
    token = l["campaign_token"]
    spend(service, pid, [
        {"day": "2026-12-12", "campaign": token, "platform": "android", "spend": 16.0},
        {"day": "2026-12-12", "campaign": token, "platform": "ios", "spend": 9.0},
    ])
    result = economics(service, pid, l["id"])
    assert (result["android"]["spend"], result["ios"]["spend"]) == (16.0, 9.0)
    with pytest.raises(ServiceError):
        spend(service, pid, [{"day": "2026-12-12", "campaign": token, "platform": "windows", "spend": 1.0}])


def test_existing_spend_table_gains_the_platform_column_without_losing_rows(tmp_path):
    import sqlite3
    path = tmp_path / "old.sqlite"
    first = Service(path, "https://links.example.com")
    pid = first.create_product(WS, "app", "App", android_package="com.example.app")["id"]
    with sqlite3.connect(path) as db:
        db.executescript("""
            DROP TABLE spend;
            CREATE TABLE spend (
              product_id TEXT NOT NULL REFERENCES products(id), day TEXT NOT NULL,
              channel TEXT NOT NULL, campaign TEXT NOT NULL, ad TEXT NOT NULL,
              country TEXT NOT NULL, currency TEXT NOT NULL, spend REAL NOT NULL,
              clicks INTEGER NOT NULL, source TEXT NOT NULL, imported_at TEXT NOT NULL,
              PRIMARY KEY(product_id,day,channel,campaign,ad,country,currency,source));
        """)
        db.execute("INSERT INTO spend VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (pid, "2026-11-25", "meta", "old", "", "PL", "PLN", 29.89, 81, "meta", "t"))
    upgraded = Service(path, "https://links.example.com")
    rows = upgraded.report(WS, pid)["spend_rows"]
    assert [(r["campaign"], r["spend"], r["platform"]) for r in rows] == [("old", 29.89, "")]
    Service(path, "https://links.example.com")  # a second start changes nothing
    assert len(upgraded.report(WS, pid)["spend_rows"]) == 1
