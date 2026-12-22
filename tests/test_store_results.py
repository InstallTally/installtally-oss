"""Product-level store results for the dashboard.

Google Play and App Store measure different things (store-listing
acquisitions versus App Store downloads), so they stay in separate blocks and
are never added together. Updates and restores are not acquisitions. Apple's
hidden small counts make totals lower bounds, never zero.
"""

import json
from datetime import date, timedelta

import pytest

from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports

WS = "owner"


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://links.example.com")
    StoreReports(service)
    AppStoreReports(service)
    return service


def product(service, slug="app"):
    return service.create_product(
        WS, slug, "App", android_package="com.example." + slug,
        ios_app_id="123456789", apple_provider_token="12345",
    )["id"]


def play(service, product_id, breakdown, rows, month="2026-11", source="play"):
    with service.db() as db:
        db.execute(
            "INSERT OR IGNORE INTO provider_sources VALUES (?,?,?,?,?,?,?,?)",
            (product_id, source, "google_play", "com.example.app", "bucket", 1, 1, 1),
        )
        db.execute(
            "INSERT INTO provider_report_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (product_id, source, month, breakdown, 1, "g", "sha", "t", 1, 1,
             "store_listing_acquisitions", "store_listing_visit_date", len(rows), "[]"),
        )
        for position, row in enumerate(rows):
            if breakdown == "country":
                day, country, acquisitions, visitors = row
                values = (day, country, None, None, None, None, acquisitions, visitors)
            else:
                day, traffic, utm_source, utm_campaign, acquisitions = row
                values = (day, None, traffic, None, utm_source, utm_campaign, acquisitions, None)
            db.execute(
                "INSERT INTO provider_report_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (product_id, source, month, breakdown, position, *values, None),
            )


def apple(service, product_id, period, rows, source="ios", variant="detailed", processing_date=None):
    processing_date = processing_date or (date.fromisoformat(period) + timedelta(days=2)).isoformat()
    with service.db() as db:
        db.execute(
            "INSERT OR IGNORE INTO app_store_sources VALUES (?,?,?,?,?,?,?,?,?,?)",
            (product_id, source, "123456789", "req", "rep", variant, "DAILY", 1, 1, 1),
        )
        db.execute(
            "INSERT INTO app_store_instances VALUES (?,?,?,?,?,?,?,?,?)",
            (product_id, source, "inst-" + source + period, processing_date, "sha", "[]", "[]", 1, 1),
        )
        db.execute(
            "INSERT INTO app_store_periods VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (product_id, source, period, period, processing_date, "inst-" + source + period, 1, "sha", 1, 1, len(rows)),
        )
        for position, (kind, source_type, count) in enumerate(rows):
            db.execute(
                "INSERT INTO app_store_rows VALUES (?,?,?,?,?,?)",
                (product_id, source, period, position,
                 json.dumps({"download_type": kind, "source_type": source_type, "territory": "PL"}), count),
            )


def store(service, product_id, **kwargs):
    return service.report(WS, product_id, **kwargs)["store_results"]


def seed_play(service, pid):
    play(service, pid, "country", [
        ("2026-11-20", "PL", 100, 700), ("2026-11-20", "DE", 20, 90),
        ("2026-11-21", "PL", 110, 720), ("2026-11-21", "DE", 21, 80),
        ("2026-11-22", "PL", 104, 760), ("2026-11-22", "DE", 20, 112),
    ])
    play(service, pid, "traffic_source", [
        ("2026-11-20", "Google Play explore", None, None, 70),
        ("2026-11-20", "Ads and referrals", "fb", "123456789012345678", 50),
        ("2026-11-21", "Google Play explore", None, None, 81),
        ("2026-11-21", "Ads and referrals", "fb", "123456789012345678", 50),
        ("2026-11-22", "Google Play explore", None, None, 80),
        ("2026-11-22", "Other", "Other", "Other", 44),
    ])


def test_google_play_totals_days_and_top_sources_come_from_the_store_report(service):
    pid = product(service)
    seed_play(service, pid)
    result = store(service, pid)["google_play"]
    assert result["metric"] == "store_listing_acquisitions"
    assert (result["first_day"], result["report_through"]) == ("2026-11-20", "2026-11-22")
    assert result["totals"] == {"acquisitions": 375, "visitors": 2462}
    assert result["source_id"] == "play"
    assert result["incomplete_days"] == 0
    assert result["days"] == [
        {"day": "2026-11-20", "acquisitions": 120, "visitors": 790, "incomplete": False},
        {"day": "2026-11-21", "acquisitions": 131, "visitors": 800, "incomplete": False},
        {"day": "2026-11-22", "acquisitions": 124, "visitors": 872, "incomplete": False},
    ]
    assert result["top_sources"][:2] == [
        {"traffic_source": "Google Play explore", "utm_source": None, "utm_campaign": None, "acquisitions": 231},
        {"traffic_source": "Ads and referrals", "utm_source": "fb", "utm_campaign": "123456789012345678", "acquisitions": 100},
    ]


def test_date_range_narrows_days_and_totals_but_keeps_the_report_date(service):
    pid = product(service)
    seed_play(service, pid)
    result = store(service, pid, since="2026-11-21", until="2026-11-21")["google_play"]
    assert result["totals"] == {"acquisitions": 131, "visitors": 800}
    assert [d["day"] for d in result["days"]] == ["2026-11-21"]
    assert result["report_through"] == "2026-11-22"


def test_app_store_counts_only_first_time_downloads_and_redownloads(service):
    pid = product(service)
    apple(service, pid, "2026-11-27", [
        ("first_time_download", "App Store search", 30),
        ("first_time_download", "Web referrer", 6),
        ("redownload", "App Store search", 10),
        ("auto_update", "App Store search", 200),
        ("restore", "App Store search", 60),
    ])
    apple(service, pid, "2026-11-28", [
        ("first_time_download", "App Store search", 36),
        ("manual_update", "App Store search", 25),
    ])
    result = store(service, pid)["app_store"]
    assert (result["first_period"], result["report_through"]) == ("2026-11-27", "2026-11-28")
    assert result["totals"] == {"first_time_download": 72, "redownload": 10}
    assert result["excluded"] == {"auto_update": 200, "manual_update": 25, "restore": 60}
    assert result["days"] == [
        {"day": "2026-11-27", "report": "detailed", "first_time_download": 36, "redownload": 10, "lower_bound": True, "complete": True},
        {"day": "2026-11-28", "report": "detailed", "first_time_download": 36, "redownload": 0, "lower_bound": True, "complete": True},
    ]
    assert result["top_sources"] == [
        {"source_type": "App Store search", "downloads": 76},
        {"source_type": "Web referrer", "downloads": 6},
    ]
    # A detailed report leaves small groups out without listing them.
    assert result["lower_bound"] is True and result["hidden_rows"] == {"first_time_download": 0, "redownload": 0}


def test_hidden_apple_counts_make_lower_bounds_never_zero(service):
    pid = product(service)
    apple(service, pid, "2026-11-27", [
        ("first_time_download", "App Store search", 12),
        ("first_time_download", "App referrer", None),
    ])
    result = store(service, pid)["app_store"]
    assert result["totals"]["first_time_download"] == 12
    assert result["hidden_rows"] == {"first_time_download": 1, "redownload": 0}
    assert result["days"][0]["lower_bound"] is True
    assert result["lower_bound"] is True


def test_no_store_data_and_test_mode_give_no_store_blocks(service, tmp_path):
    pid = product(service)
    assert store(service, pid) == {"google_play": None, "app_store": None}
    seed_play(service, pid)
    assert service.report(WS, pid, test_mode=True)["store_results"] == {"google_play": None, "app_store": None}
    bare = Service(tmp_path / "bare.sqlite", "https://links.example.com")
    other = bare.create_product(WS, "bare", "Bare", android_package="com.example.bare")["id"]
    assert bare.report(WS, other)["store_results"] == {"google_play": None, "app_store": None}


def test_store_results_stay_inside_their_product(service):
    first, second = product(service, "first"), product(service, "second")
    seed_play(service, first)
    assert store(service, second)["google_play"] is None


def test_unreported_play_numbers_are_flagged_not_counted_as_zero(service):
    pid = product(service)
    play(service, pid, "country", [("2026-10-01", "GB", 12, 120), ("2026-10-02", "PL", None, 10)], month="2026-10")
    result = store(service, pid)["google_play"]
    assert result["totals"]["acquisitions"] == 12
    assert result["incomplete_days"] == 1
    assert result["days"][1] == {"day": "2026-10-02", "acquisitions": None, "visitors": 10, "incomplete": True}


def test_one_source_per_store_so_overlapping_reports_are_not_double_counted(service):
    pid = product(service)
    apple(service, pid, "2026-11-27", [("first_time_download", "App Store search", 30)], source="std", variant="standard")
    apple(service, pid, "2026-11-27", [("first_time_download", "App Store search", 30)], source="det", variant="detailed")
    result = store(service, pid)["app_store"]
    assert result["source_id"] == "det"
    assert result["totals"]["first_time_download"] == 30
    seed_play(service, pid)
    play(service, pid, "country", [("2026-11-19", "PL", 99, 500)], source="older")
    play_result = store(service, pid)["google_play"]
    assert play_result["source_id"] == "play"  # the source with the latest reported day
    assert play_result["totals"]["acquisitions"] == 375
