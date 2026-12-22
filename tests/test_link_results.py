"""Store results per campaign link.

Google Play reports a link's token as `utm_campaign`; App Store detailed
download reports carry it as the `Campaign` (ct) dimension. A link that a
report does not list is unknown, never zero: Play folds small UTM values into
"Other" and both stores report with a delay.
"""

import json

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


def play_rows(service, product_id, rows, month="2026-11"):
    with service.db() as db:
        db.execute(
            "INSERT OR IGNORE INTO provider_sources VALUES (?,?,?,?,?,?,?,?)",
            (product_id, "play", "google_play", "com.example.app", "bucket", 1, 1, 1),
        )
        db.execute(
            "INSERT INTO provider_report_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (product_id, "play", month, "traffic_source", 1, "g", "sha", "t", 1, 1,
             "store_listing_acquisitions", "store_listing_visit_date", len(rows), "[]"),
        )
        for position, (day, source, campaign, acquisitions, visitors) in enumerate(rows):
            db.execute(
                "INSERT INTO provider_report_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (product_id, "play", month, "traffic_source", position, day, None,
                 "Ads and referrals", None, source, campaign, acquisitions, visitors, None),
            )


def apple_rows(service, product_id, period, rows, source="ios", variant="detailed"):
    with service.db() as db:
        db.execute(
            "INSERT OR IGNORE INTO app_store_sources VALUES (?,?,?,?,?,?,?,?,?,?)",
            (product_id, source, "123456789", "req", "rep-" + source, variant, "DAILY", 1, 1, 1),
        )
        db.execute(
            "INSERT INTO app_store_instances VALUES (?,?,?,?,?,?,?,?,?)",
            (product_id, source, "inst-" + period, period, "sha", "[]", "[]", 1, 1),
        )
        db.execute(
            "INSERT INTO app_store_periods VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (product_id, source, period, period, period, "inst-" + period, 1, "sha", 1, 1, len(rows)),
        )
        for position, (kind, campaign, count) in enumerate(rows):
            db.execute(
                "INSERT INTO app_store_rows VALUES (?,?,?,?,?,?)",
                (product_id, source, period, position,
                 json.dumps({"download_type": kind, "campaign": campaign, "territory": "PL"}), count),
            )


def results(service, product_id, **dates):
    report = service.report(WS, product_id, **dates)
    return {r["name"]: r for r in report["link_results"]}, report


def test_play_and_app_store_results_are_attributed_to_their_link(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    h5 = service.create_link(WS, pid, "h5", "meta", "PL", "h5")
    play_rows(service, pid, [
        ("2026-11-25", "meta", h1["campaign_token"], 7, 30),
        ("2026-11-26", "meta", h1["campaign_token"], 5, 20),
        ("2026-11-26", "Other", "Other", 600, 2000),
    ])
    apple_rows(service, pid, "2026-11-25", [
        ("first_time_download", h1["campaign_token"], 4),
        ("redownload", h1["campaign_token"], 2),
        ("first_time_download", None, 900),
    ])
    by_name, _ = results(service, pid)
    play = by_name["h1"]["google_play"]
    assert play == {"status": "reported", "acquisitions": 12, "visitors": 50,
                    "first_day": "2026-11-25", "last_day": "2026-11-26",
                    "report_through": "2026-11-26"}
    apple = by_name["h1"]["app_store"]
    assert apple["status"] == "reported"
    assert apple["downloads"] == {"first_time_download": 4, "redownload": 2}
    assert (apple["first_period"], apple["last_period"]) == ("2026-11-25", "2026-11-25")
    assert by_name["h1"]["campaign_token"] == h1["campaign_token"]
    # The other link is absent from both reports: unknown, not zero.
    missing_play = by_name["h5"]["google_play"]
    assert (missing_play["status"], missing_play["acquisitions"], missing_play["visitors"],
            missing_play["report_through"]) == ("not_in_report", None, None, "2026-11-26")
    assert by_name["h5"]["app_store"]["status"] == "not_in_report"
    assert by_name["h5"]["app_store"]["downloads"] is None


def test_without_store_reports_the_status_says_so(service):
    pid = product(service)
    service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    by_name, report = results(service, pid)
    assert by_name["h1"]["google_play"]["status"] == "no_report"
    assert by_name["h1"]["app_store"]["status"] == "no_report"
    assert any("Other" in item for item in report["limitations"])


def test_date_range_and_product_isolation(service):
    pid, other = product(service), product(service, "other")
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    play_rows(service, pid, [
        ("2026-11-20", "meta", h1["campaign_token"], 3, 9),
        ("2026-11-25", "meta", h1["campaign_token"], 7, 30),
    ])
    # The same token under another product must never count.
    play_rows(service, other, [("2026-11-25", "meta", h1["campaign_token"], 99, 99)])
    by_name, _ = results(service, pid, since="2026-11-24", until="2026-11-30")
    assert by_name["h1"]["google_play"]["acquisitions"] == 7


def test_report_works_on_a_database_without_store_tables(tmp_path):
    service = Service(tmp_path / "plain.sqlite", "https://links.example.com")
    pid = service.create_product(WS, "plain", "Plain", android_package="com.example.plain")["id"]
    service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    report = service.report(WS, pid)
    assert report["link_results"][0]["google_play"]["status"] == "no_report"


def test_suppressed_apple_counts_are_never_shown_as_zero(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    apple_rows(service, pid, "2026-11-25", [
        ("first_time_download", h1["campaign_token"], 4),
        ("first_time_download", h1["campaign_token"], None),
        ("redownload", h1["campaign_token"], None),
    ])
    by_name, _ = results(service, pid)
    apple = by_name["h1"]["app_store"]
    assert apple["downloads"] == {"first_time_download": 4}
    assert "redownload" not in apple["downloads"]
    assert apple["suppressed_rows"] == 2
    assert apple["lower_bound"] is True


# A link the store does not list: say why, so "no number" is not a dead end.


def started(service, link, day):
    with service.db() as db:
        db.execute("UPDATE links SET created_at=? WHERE id=?", (day + "T08:00:00+00:00", link["id"]))


def android_spend(service, product_id, link, day, platform="android"):
    service.import_spend(WS, product_id, [{
        "day": day, "channel": "meta", "campaign": link["campaign_token"], "ad": "", "country": "PL",
        "platform": platform, "currency": "PLN", "spend": 10.0, "clicks": 5,
    }], "meta")


def test_a_report_that_ends_before_the_campaign_is_waiting_not_missing(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-27")
    play_rows(service, pid, [("2026-11-26", "Other", "Other", 60, 200)])
    apple_rows(service, pid, "2026-11-26", [("first_time_download", None, 9)])
    by_name, _ = results(service, pid)
    waiting = {"reason": "report_not_there_yet", "link_created": "2026-11-27",
               "first_spend": None, "report_days": 0}
    assert by_name["h1"]["google_play"]["missing"] == waiting
    assert by_name["h1"]["app_store"]["missing"] == waiting


def test_a_report_that_covers_the_campaign_without_naming_it_says_so(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-25")
    play_rows(service, pid, [
        ("2026-11-24", "Other", "Other", 60, 200),
        ("2026-11-25", "Other", "Other", 60, 200),
        ("2026-11-25", "google", "brand", 8, 20),
        ("2026-11-26", "Other", "Other", 60, 200),
    ])
    apple_rows(service, pid, "2026-11-25", [("first_time_download", None, 9)])
    by_name, _ = results(service, pid)
    play, apple = by_name["h1"]["google_play"], by_name["h1"]["app_store"]
    # Two report days since the campaign started; several rows a day count once.
    assert (play["missing"]["reason"], play["missing"]["report_days"]) == ("not_named", 2)
    assert (apple["missing"]["reason"], apple["missing"]["report_days"]) == ("not_named", 1)
    # The reason never turns an unknown count into a number.
    assert play["acquisitions"] is None and apple["downloads"] is None


def test_spend_that_starts_after_the_report_ends_is_named_for_its_platform(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-20")
    android_spend(service, pid, h1, "2026-11-27")
    play_rows(service, pid, [("2026-11-26", "Other", "Other", 60, 200)])
    apple_rows(service, pid, "2026-11-26", [("first_time_download", None, 9)])
    by_name, _ = results(service, pid)
    play, apple = by_name["h1"]["google_play"]["missing"], by_name["h1"]["app_store"]["missing"]
    # The link is older, so the report may already cover ads whose spend was not imported.
    # State both dates instead of claiming to know when the ads started.
    assert (play["reason"], play["link_created"], play["first_spend"]) == (
        "report_before_spend", "2026-11-20", "2026-11-27")
    # Android spend says nothing about iOS.
    assert (apple["reason"], apple["first_spend"]) == ("not_named", None)


def test_spend_without_a_platform_counts_for_both_stores(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-20")
    android_spend(service, pid, h1, "2026-11-27", platform="")
    play_rows(service, pid, [("2026-11-26", "Other", "Other", 60, 200)])
    apple_rows(service, pid, "2026-11-26", [("first_time_download", None, 9)])
    by_name, _ = results(service, pid)
    for store in ("google_play", "app_store"):
        assert by_name["h1"][store]["missing"]["reason"] == "report_before_spend"


def test_spend_older_than_the_link_belongs_to_another_campaign(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "Autumn", "meta", "PL", "h1")
    started(service, h1, "2026-11-27")
    service.import_spend(WS, pid, [{
        "day": "2026-10-01", "channel": "meta", "campaign": "Autumn", "ad": "", "country": "PL",
        "platform": "android", "currency": "PLN", "spend": 10.0, "clicks": 5}], "meta")
    play_rows(service, pid, [("2026-11-25", "Other", "Other", 60, 200), ("2026-11-26", "Other", "Other", 60, 200)])
    by_name, _ = results(service, pid)
    missing = by_name["Autumn"]["google_play"]["missing"]
    assert (missing["reason"], missing["first_spend"], missing["report_days"]) == ("report_not_there_yet", None, 0)


def test_a_test_link_never_takes_dates_from_live_spend(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "Launch", "meta", "PL", "h1", test_mode=True)
    started(service, h1, "2026-11-20")
    service.import_spend(WS, pid, [{
        "day": "2026-11-27", "channel": "meta", "campaign": "Launch", "ad": "", "country": "PL",
        "platform": "android", "currency": "PLN", "spend": 10.0, "clicks": 5}], "meta")
    play_rows(service, pid, [("2026-11-26", "Other", "Other", 60, 200)])
    report = service.report(WS, pid, test_mode=True)
    missing = report["link_results"][0]["google_play"]["missing"]
    assert (missing["reason"], missing["first_spend"]) == ("not_named", None)


def test_a_standard_app_store_report_cannot_list_campaigns(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-20")
    apple_rows(service, pid, "2026-11-26", [("first_time_download", None, 9)], source="plain", variant="standard")
    by_name, _ = results(service, pid)
    apple = by_name["h1"]["app_store"]
    assert (apple["status"], apple["report_through"]) == ("not_in_report", "2026-11-26")
    assert (apple["missing"]["reason"], apple["missing"]["report_days"]) == ("no_campaign_report", 0)


@pytest.mark.parametrize("enabled, reason, through", [
    (1, "report_not_there_yet", None),
    (0, "no_campaign_report", "2026-11-26"),
])
def test_a_connected_detailed_report_is_waited_for_not_asked_for_again(service, enabled, reason, through):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-20")
    apple_rows(service, pid, "2026-11-26", [("first_time_download", None, 9)], source="plain", variant="standard")
    with service.db() as db:
        db.execute(
            "INSERT INTO app_store_sources VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, "detailed", "123456789", "req", "rep-detailed", "detailed", "DAILY", enabled, 1, 1),
        )
    by_name, _ = results(service, pid)
    apple = by_name["h1"]["app_store"]
    assert (apple["status"], apple["downloads"]) == ("not_in_report", None)
    assert (apple["missing"]["reason"], apple["missing"]["report_days"]) == (reason, 0)
    # The standard report's last day says nothing about campaigns we still wait for.
    assert apple["report_through"] == through


def test_a_standard_report_never_hides_the_detailed_one(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    apple_rows(service, pid, "2026-11-26", [("first_time_download", None, 9)], source="a-standard", variant="standard")
    apple_rows(service, pid, "2026-11-27", [("first_time_download", None, 9)], source="a-standard", variant="standard")
    apple_rows(service, pid, "2026-11-26", [("first_time_download", h1["campaign_token"], 7)], source="b-detailed")
    by_name, _ = results(service, pid)
    apple = by_name["h1"]["app_store"]
    assert apple["downloads"] == {"first_time_download": 7}
    # Only the report that lists campaigns says how far campaign data reaches.
    assert apple["report_through"] == "2026-11-26"


def test_report_days_are_read_once_however_many_links_are_missing(service, monkeypatch):
    pid = product(service)
    for i in range(12):
        started(service, service.create_link(WS, pid, f"h{i}", "meta", "PL", f"h{i}"), "2026-11-20")
    play_rows(service, pid, [("2026-11-26", "Other", "Other", 60, 200)])
    statements = []
    with service.db() as db:
        db.set_trace_callback(statements.append)
        links = [dict(r) for r in db.execute("SELECT * FROM links WHERE product_id=?", (pid,))]
        found = service._link_results(db, pid, links, "0001-01-01", "9999-12-31")
    assert {r["google_play"]["missing"]["report_days"] for r in found} == {1}
    assert sum("DISTINCT day" in sql for sql in statements) == 1
    assert sum("FROM spend" in sql for sql in statements) == 1


def test_a_date_range_before_the_campaign_is_not_a_store_problem(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-25")
    play_rows(service, pid, [("2026-11-20", "Other", "Other", 60, 200), ("2026-11-26", "Other", "Other", 60, 200)])
    by_name, _ = results(service, pid, since="2026-11-15", until="2026-11-21")
    assert by_name["h1"]["google_play"]["missing"]["reason"] == "outside_date_range"


def test_days_the_report_skipped_are_not_called_unnamed(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    started(service, h1, "2026-11-10")
    play_rows(service, pid, [("2026-11-01", "Other", "Other", 60, 200), ("2026-11-26", "Other", "Other", 60, 200)])
    by_name, _ = results(service, pid, since="2026-11-08", until="2026-11-15")
    missing = by_name["h1"]["google_play"]["missing"]
    assert (missing["reason"], missing["report_days"]) == ("no_report_days", 0)


def test_only_a_link_absent_from_an_existing_report_carries_a_reason(service):
    pid = product(service)
    h1 = service.create_link(WS, pid, "h1", "meta", "PL", "h1")
    play_rows(service, pid, [("2026-11-25", "meta", h1["campaign_token"], 7, 30)])
    by_name, _ = results(service, pid)
    assert by_name["h1"]["google_play"]["status"] == "reported"
    assert "missing" not in by_name["h1"]["google_play"]
    assert by_name["h1"]["app_store"]["status"] == "no_report"
    assert "missing" not in by_name["h1"]["app_store"]


def test_every_reason_is_part_of_the_published_contract(service):
    from jsonschema import Draft202012Validator

    from fpmeasure.public_contracts import build_openapi

    schema = build_openapi()
    stores = schema["components"]["schemas"]["Report"]["properties"]["link_results"]["items"]["properties"]
    for store in ("google_play", "app_store"):
        assert stores[store]["properties"]["missing"]["properties"]["reason"]["enum"] == [
            "report_not_there_yet", "report_before_spend", "not_named", "no_report_days",
            "no_campaign_report", "outside_date_range"]
    pid = product(service)
    started(service, service.create_link(WS, pid, "h1", "meta", "PL", "h1"), "2026-11-25")
    play_rows(service, pid, [("2026-11-26", "Other", "Other", 60, 200)])
    _, report = results(service, pid)
    Draft202012Validator(
        {"$ref": "#/components/schemas/Report", "components": schema["components"]}
    ).validate(report)
