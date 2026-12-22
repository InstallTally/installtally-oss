"""Overall cost per install, revenue and return on ad spend, per store.

These numbers need no campaign link and no SDK: all spend recorded for a
platform, divided by everything the store reports for the same days. They
include people who came without an ad, so they are never campaign results.
Revenue for the return counts only purchases by people who downloaded the app
on the days with spend; older customers would inflate it.
"""

import pytest

from fpmeasure.app_store_commerce import AppStoreCommerce
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from test_app_store_totals import DOWNLOADS, PURCHASES, download, purchase, stored
from test_store_results import WS, apple, play, product


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://links.example.com")
    StoreReports(service)
    AppStoreReports(service)
    return service


def spend(service, pid, days, *, platform="ios", currency="PLN", source="meta_ads", channel="meta", campaign="c"):
    service.import_spend(WS, pid, [
        {"day": day, "channel": channel, "campaign": campaign, "ad": "", "country": "PL", "currency": currency,
         "spend": amount, "clicks": 1, "platform": platform} for day, amount in days], source)


def downloads(service, pid, counts, processing_date="2026-12-31", instance="d"):
    stored(AppStoreCommerce(service), pid, DOWNLOADS + "".join(
        download(day, "First-time download", count) + download(day, "Redownload", 3) for day, count in counts),
        instance=instance + processing_date, processing_date=processing_date)


def purchases(service, pid, rows, processing_date="2026-12-31"):
    stored(AppStoreCommerce(service), pid, PURCHASES + "".join(purchase(*row) for row in rows),
           family="purchases_total", instance="p" + processing_date, processing_date=processing_date)


def rate(service, day, value=3.6):
    service.import_exchange_rates([{"day": day, "base": "USD", "quote": "PLN", "rate": value}], "nbp")


def overall(service, pid, platform="ios", **dates):
    return service.report(WS, pid, **dates)["overall_economics"][platform]


def december(first, *counts):
    return [(f"2026-12-{first + i:02d}", count) for i, count in enumerate(counts)]


def test_cost_per_install_covers_the_days_with_spend_that_the_store_reported(service):
    pid = product(service)
    downloads(service, pid, december(5, *[90] * 7, 91, 207, 109))            # 5-14 December
    spend(service, pid, december(12, 40.0, 50.0, 30.0, 45.0, 10.0))          # 12-16 December
    result = overall(service, pid)
    assert (result["status"], result["first_day"], result["last_day"]) == ("ok", "2026-12-12", "2026-12-14")
    assert (result["spend"], result["currency"], result["matched_spend"]) == (175.0, "PLN", 120.0)
    assert (result["installs"], result["installs_lower_bound"]) == (407, False)
    assert result["cost_per_install"] == round(120 / 407, 4)
    assert (result["installs_per_day"], result["installs_per_day_before"]) == (round(407 / 3, 1), 90.0)


def test_redownloads_are_not_new_installs(service):
    pid = product(service)
    downloads(service, pid, december(12, 10))
    spend(service, pid, december(12, 20.0))
    assert overall(service, pid)["installs"] == 10


def test_days_before_the_ads_need_a_week_without_spend(service):
    pid = product(service)
    downloads(service, pid, december(1, *[90] * 14))
    spend(service, pid, december(12, 40.0, 50.0))
    assert overall(service, pid)["installs_per_day_before"] == 90.0
    # The selected range starts in the middle of the ads: the days before it had ads too.
    assert overall(service, pid, since="2026-12-13")["installs_per_day_before"] is None
    fresh = product(service, "fresh")
    downloads(service, fresh, december(8, *[90] * 7))
    spend(service, fresh, december(12, 40.0))
    assert overall(service, fresh)["installs_per_day_before"] is None         # only four days


def test_the_days_before_are_a_comparison_and_never_credited_to_the_ads(service):
    pid = product(service)
    downloads(service, pid, december(1, 90, 100, 95, 85, 90, 100, 95, 85, 90, 110, 130, 150))   # average 94 until the 10th
    spend(service, pid, december(11, 30.0, 34.0))
    result = overall(service, pid)
    assert (result["installs_per_day"], result["installs_per_day_before"], result["days_before"]) == (140.0, 94.0, 10)
    # Ads without an InstallTally link and other networks are not recorded, so an increase proves nothing about these ads.
    assert not [key for key in result if "extra" in key or "estimated" in key]


def test_spend_before_the_first_store_report_is_left_out(service):
    pid = product(service)
    spend(service, pid, december(1, *[100.0] * 14))
    downloads(service, pid, december(5, *[100] * 10))
    result = overall(service, pid)
    assert (result["first_day"], result["matched_spend"], result["cost_per_install"]) == ("2026-12-05", 1000.0, 1.0)
    assert result["spend"] == 1400.0


def test_days_missing_from_a_busy_apps_report_are_left_out_of_spend_and_averages(service):
    # Ten installs a day and then no row at all: the day is missing, it did not have zero installs.
    pid = product(service)
    downloads(service, pid, [(f"2026-11-{d}", 10) for d in (17, 18, 20, 22, 24, 26, 28, 30)]
              + [(f"2026-12-{d:02d}", 14) for d in (1, 2, 4, 5, 7, 9, 10)])
    spend(service, pid, december(1, *[7.0] * 10))
    result = overall(service, pid)
    assert (result["installs_per_day"], result["ad_days"]) == (14.0, 7)
    assert result["installs_per_day_before"] is None                          # the days before have gaps as well
    assert (result["spend"], result["matched_spend"], result["cost_per_install"]) == (70.0, 49.0, 0.5)


def test_a_small_app_has_days_without_installs_and_their_spend_counts(service):
    pid = product(service)
    downloads(service, pid, [(day, 1) for day, _ in december(1, *[0] * 30)[::3]])                 # 1, 4, ... 28 December
    spend(service, pid, december(1, *[10.0] * 28))
    result = overall(service, pid)
    assert (result["matched_spend"], result["installs"], result["cost_per_install"]) == (280.0, 10, 28.0)
    assert result["installs_per_day"] == round(10 / 28, 1)


def test_earlier_minimum_counts_are_not_compared(service):
    pid = product(service)
    for day, _ in december(1, *[0] * 10):
        apple(service, pid, day, [("first_time_download", "App Store search", 10)])
    downloads(service, pid, december(11, 100, 100))
    spend(service, pid, december(11, 30.0, 34.0))
    result = overall(service, pid)
    assert (result["installs_per_day"], result["installs_per_day_before"], result["days_before"]) == (100.0, None, None)


def test_days_with_spend_for_an_unknown_platform_are_not_days_without_ads(service):
    pid = product(service)
    downloads(service, pid, december(1, *[90] * 12))
    spend(service, pid, december(1, *[5.0] * 10), platform="", campaign="both")
    spend(service, pid, december(11, 30.0, 34.0))
    assert overall(service, pid)["installs_per_day_before"] is None


def test_negative_counts_from_apples_noise_give_no_cost(service):
    pid = product(service)
    apple(service, pid, "2026-12-12", [("first_time_download", "App Store search", -2)])
    spend(service, pid, december(12, 40.0))
    result = overall(service, pid)
    assert (result["status"], result["installs"], result["cost_per_install"]) == ("hidden_counts", None, None)


def test_a_covered_day_without_a_row_has_no_installs(service):
    pid = product(service)
    downloads(service, pid, [("2026-12-10", 5), ("2026-12-14", 5)])
    spend(service, pid, december(12, 40.0))
    result = overall(service, pid)
    assert (result["status"], result["first_day"], result["matched_spend"], result["installs"]) == ("no_installs", "2026-12-12", 40.0, 0)


def test_purchases_that_start_after_the_ads_give_no_return(service):
    pid = product(service)
    downloads(service, pid, december(1, *[100] * 14))
    spend(service, pid, december(1, *[10.0] * 14), currency="USD")
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "5.00")], processing_date="2026-12-16")
    result = overall(service, pid)
    assert (result["revenue_status"], result["revenue_from"], result["roas"]) == ("starts_later", "2026-12-12", None)
    later = overall(service, pid, since="2026-12-12")
    assert (later["revenue_status"], later["roas"]) == ("ok", round(5 / 30, 4))
    # Dates before the first purchases report are unknown, not zero.
    assert service.report(WS, pid, until="2026-12-10")["store_results"]["app_store"]["revenue"] is None


def test_a_day_apple_is_still_filling_is_not_used_yet(service):
    pid = product(service)
    downloads(service, pid, december(12, 100, 100), processing_date="2026-12-15")
    downloads(service, pid, december(14, 20), processing_date="2026-12-15", instance="early")
    spend(service, pid, december(12, 10.0, 10.0, 10.0), currency="USD")
    result = overall(service, pid)
    assert (result["last_day"], result["installs"], result["cost_per_install"]) == ("2026-12-13", 200, 0.1)
    # The same holds for purchases: the report of the 14th has only the first sales of the 13th.
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "5.00"), ("2026-12-13", "2026-12-13", 1, "1.00")], processing_date="2026-12-14")
    assert (overall(service, pid)["revenue_status"], overall(service, pid)["roas"]) == ("not_reported_yet", None)
    assert service.report(WS, pid)["store_results"]["app_store"]["revenue"]["report_through"] == "2026-12-12"


def test_an_unreadable_purchases_report_gives_no_return(service):
    pid = product(service)
    downloads(service, pid, december(11, 100, 100, 100))
    spend(service, pid, december(11, 10.0, 10.0, 10.0), currency="USD")
    purchases(service, pid, [("2026-12-11", "2026-12-11", 1, "5.00")], processing_date="2026-12-13")
    commerce = AppStoreCommerce(service)
    commerce._failed(pid, "purchases_total", "DAILY", {"instance_id": "broken", "processing_date": "2026-12-14"})
    purchases(service, pid, [("2026-12-13", "2026-12-13", 1, "5.00")], processing_date="2026-12-15")
    result = overall(service, pid)
    assert (result["revenue_status"], result["revenue_usd"], result["roas"]) == ("incomplete_report", None, None)
    assert service.report(WS, pid)["store_results"]["app_store"]["revenue"]["incomplete"] is True
    # A later report that covers the day again repairs it.
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "5.00")], processing_date="2026-12-16")
    assert (overall(service, pid)["revenue_status"], overall(service, pid)["roas"]) == ("ok", 0.5)


def test_a_purchases_report_that_never_came_gives_no_return(service):
    pid = product(service)
    downloads(service, pid, december(12, 100, 100))
    spend(service, pid, december(12, 10.0, 10.0), currency="USD")
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "1.00")], processing_date="2026-12-13")     # early sales only
    purchases(service, pid, [("2026-12-13", "2026-12-12", 1, "5.00")], processing_date="2026-12-15")     # the 14th is missing
    assert overall(service, pid)["revenue_status"] == "incomplete_report"
    assert service.report(WS, pid)["store_results"]["app_store"]["revenue"]["incomplete"] is True


def test_apple_reports_without_a_date_never_break_the_report(service):
    pid = product(service)
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 10.0), currency="USD")
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "5.00")])
    commerce = AppStoreCommerce(service)
    for family in ("downloads_total", "purchases_total"):
        commerce._failed(pid, family, "DAILY", {"instance_id": "undated-" + family})
        with service.db() as db:
            commerce._mark(db, pid, family, "DAILY", "imported-" + family, "", "imported")
    assert (overall(service, pid)["revenue_status"], overall(service, pid)["roas"]) == ("ok", 0.5)


def test_purchases_without_an_amount_are_unknown_not_zero(service):
    pid = product(service)
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 10.0), currency="USD")
    AppStoreCommerce(service).store_totals(pid, "purchases_total", "p", "2026-12-31", [
        {"day": "2026-12-12", "item": "2026-12-12", "source_type": "App Store search", "count": 5, "proceeds_usd": None}])
    result = overall(service, pid)
    assert (result["revenue_status"], result["roas"]) == ("incomplete_report", None)
    assert service.report(WS, pid)["store_results"]["app_store"]["revenue"]["incomplete"] is True


def test_days_between_ads_count_neither_installs_nor_buyers(service):
    pid = product(service)
    downloads(service, pid, december(1, *[100] * 20))
    spend(service, pid, [("2026-12-02", 100.0), ("2026-12-19", 100.0)], currency="USD")
    purchases(service, pid, [("2026-12-02", "2026-12-02", 1, "5.00"), ("2026-12-10", "2026-12-10", 9, "500.00"), ("2026-12-19", "2026-12-19", 1, "5.00")])
    result = overall(service, pid)
    assert (result["ad_days"], result["installs"], result["cost_per_install"], result["roas"]) == (2, 200, 1.0, 0.05)


def test_buyers_from_a_day_missing_in_the_downloads_report_are_left_out(service):
    pid = product(service)
    downloads(service, pid, [("2026-12-10", 100), ("2026-12-12", 100)])
    spend(service, pid, december(10, 100.0, 100.0, 100.0), currency="USD")
    purchases(service, pid, [(f"2026-12-{d}", f"2026-12-{d}", 1, "50.00") for d in (10, 11, 12)])
    result = overall(service, pid)
    assert (result["ad_days"], result["matched_spend"], result["revenue"], result["roas"]) == (2, 200.0, 100.0, 0.5)


def test_an_old_day_that_apple_never_completed_is_left_out(service):
    pid = product(service)
    downloads(service, pid, december(12, 20), processing_date="2026-12-13")   # the report of the 14th could not be read
    downloads(service, pid, december(13, 100, 100), processing_date="2026-12-16")
    spend(service, pid, december(12, 10.0, 10.0, 10.0))
    result = overall(service, pid)
    assert (result["first_day"], result["ad_days"], result["installs"], result["installs_lower_bound"]) == ("2026-12-13", 2, 200, False)


def test_a_connected_source_can_have_an_unfinished_day_too(service):
    pid = product(service)
    rows = [("first_time_download", "App Store search", 100)]
    apple(service, pid, "2026-12-13", rows, source="std", variant="standard", processing_date="2026-12-15")
    apple(service, pid, "2026-12-14", [("first_time_download", "App Store search", 20)], source="std", variant="standard", processing_date="2026-12-15")
    spend(service, pid, december(13, 10.0, 10.0))
    days = service.report(WS, pid)["store_results"]["app_store"]["days"]
    assert [(d["day"], d["complete"]) for d in days] == [("2026-12-13", True), ("2026-12-14", False)]
    assert (overall(service, pid)["last_day"], overall(service, pid)["cost_per_install"]) == ("2026-12-13", 0.1)


def test_counts_the_store_hides_are_unknown_not_zero(service):
    pid = product(service)
    apple(service, pid, "2026-12-12", [("first_time_download", "App Store search", None)])
    spend(service, pid, december(12, 40.0))
    play(service, pid, "country", [("2026-12-12", "PL", None, 300)], month="2026-12")
    spend(service, pid, december(12, 40.0), platform="android")
    for platform in ("ios", "android"):
        result = overall(service, pid, platform)
        assert (result["status"], result["installs"], result["cost_per_install"]) == ("hidden_counts", None, None)


def test_strong_ad_days_do_not_hide_the_empty_days_before_them(service):
    pid = product(service)
    downloads(service, pid, [(day, 3) for day, _ in december(1, *[0] * 14) if day[-2:] not in ("02", "04", "06", "08", "10", "12")]
              + december(15, *[100] * 5))
    spend(service, pid, december(15, *[10.0] * 5))
    result = overall(service, pid)
    assert (result["installs_per_day"], result["installs_per_day_before"], result["days_before"]) == (100.0, round(24 / 14, 1), 14)


def test_the_same_campaign_name_on_two_networks_is_not_the_same_money(service):
    pid = product(service)
    service.create_link(WS, pid, "Launch", "facebook", "PL", "a")
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 5.0), channel="facebook", campaign="Launch")
    spend(service, pid, december(12, 15.0), channel="tiktok", campaign="Launch", source="manual")
    assert (overall(service, pid)["status"], overall(service, pid)["cost_per_install"]) == ("ok", 0.2)


def test_odd_spend_rows_never_break_the_report(service):
    pid = product(service)
    downloads(service, pid, december(12, 100))
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "5.00")])
    spend(service, pid, december(12, 0.004), currency="USD")
    assert overall(service, pid)["roas"] == 1250.0
    spend(service, pid, [("0001-01-01", 1.0)], currency="USD")
    assert overall(service, pid)["first_day"] == "2026-12-12"


def test_return_counts_purchases_by_people_who_downloaded_on_the_days_with_spend(service):
    pid = product(service)
    downloads(service, pid, december(12, 100, 200))
    spend(service, pid, december(12, 40.0, 60.0))
    purchases(service, pid, [
        ("2026-12-12", "2026-12-12", 1, "5.00"), ("2026-12-14", "2026-12-13", 2, "9.00"),
        ("2026-12-13", "2026-12-01", 4, "50.00"), ("2026-12-13", "", 9, "300.00"),       # older customers
        ("2026-12-14", "2026-12-14", 1, "7.00"),                                         # downloaded after the last spend
    ])
    rate(service, "2026-12-13", 3.5)
    result = overall(service, pid)
    assert (result["revenue_status"], result["revenue_usd"], result["exchange_rate"]) == ("ok", 14.0, 3.5)
    assert (result["revenue"], result["roas"]) == (49.0, 0.49)
    assert result["revenue_through"] == "2026-12-29"                          # Apple completes a day within two days
    store = service.report(WS, pid)["store_results"]["app_store"]["revenue"]
    assert store == {"proceeds_usd": 371.0, "purchases": 17, "first_day": "2026-12-12", "report_through": "2026-12-29", "incomplete": False}


def test_no_purchase_by_new_downloads_is_a_return_of_zero_not_unknown(service):
    pid = product(service)
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 40.0), currency="USD")
    purchases(service, pid, [("2026-12-12", "", 9, "300.00")])
    result = overall(service, pid)
    assert (result["revenue_status"], result["revenue"], result["roas"], result["exchange_rate"]) == ("ok", 0.0, 0.0, None)


def test_unknown_revenue_stays_unknown(service):
    pid = product(service)
    downloads(service, pid, december(12, 100, 100))
    spend(service, pid, december(12, 40.0, 40.0))
    result = overall(service, pid)
    assert (result["revenue_status"], result["revenue"], result["roas"]) == ("no_revenue_report", None, None)
    assert service.report(WS, pid)["store_results"]["app_store"]["revenue"] is None
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "5.00")], processing_date="2026-12-13")
    late = overall(service, pid)                                              # purchases end before the spend does
    assert (late["revenue_status"], late["roas"]) == ("not_reported_yet", None)
    purchases(service, pid, [("2026-12-12", "2026-12-12", 1, "5.00"), ("2026-12-13", "2026-12-12", 1, "5.00")], processing_date="2026-12-15")
    unconverted = overall(service, pid)
    assert (unconverted["revenue_status"], unconverted["revenue_usd"], unconverted["roas"]) == ("exchange_rate_unknown", 10.0, None)


def test_android_uses_google_play_acquisitions_and_has_no_revenue(service):
    pid = product(service)
    play(service, pid, "country", [("2026-12-08", "PL", 30, 300), ("2026-12-08", "DE", None, 10), ("2026-12-09", "PL", 50, 400)],
         month="2026-12")
    spend(service, pid, december(8, 10.0, 30.0, 99.0), platform="android")
    result = overall(service, pid, "android")
    assert (result["last_day"], result["matched_spend"], result["installs"], result["cost_per_install"]) == ("2026-12-09", 40.0, 80, 0.5)
    assert result["installs_lower_bound"] is True                             # Google left a country blank
    assert (result["revenue_status"], result["revenue_usd"], result["roas"]) == ("no_revenue_report", None, None)


@pytest.mark.parametrize("prepare, status", [
    (lambda s, p: None, "no_platform_spend"),
    (lambda s, p: spend(s, p, december(12, 0.0)), "no_platform_spend"),
    (lambda s, p: spend(s, p, december(20, 5.0)), "not_reported_yet"),
    (lambda s, p: (spend(s, p, december(12, 5.0)), spend(s, p, december(12, 5.0), currency="EUR")), "mixed_currencies"),
    (lambda s, p: (spend(s, p, december(12, 5.0)), spend(s, p, december(12, 5.0), source="manual", campaign="x")), "overlapping_spend_sources"),
    (lambda s, p: (spend(s, p, december(12, 5.0)), spend(s, p, december(12, 5.0), source="manual", channel="Facebook")), "overlapping_spend_sources"),
])
def test_no_ratio_without_comparable_spend(service, prepare, status):
    pid = product(service)
    downloads(service, pid, december(12, 100, 100))
    prepare(service, pid)
    result = overall(service, pid)
    assert (result["status"], result["cost_per_install"], result["roas"]) == (status, None, None)


def test_a_link_name_and_its_token_are_one_campaign(service):
    pid = product(service)
    link = service.create_link(WS, pid, "Winter", "instagram", "PL", "a")
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 5.0), channel="instagram", campaign=link["campaign_token"])
    spend(service, pid, december(12, 5.0), channel="meta", campaign="Winter", source="manual")
    result = overall(service, pid)
    assert (result["status"], result["spend_sources"]) == ("overlapping_spend_sources", ["manual", "meta_ads"])


def test_two_sources_for_meta_ads_are_one_spend_whatever_they_call_it(service):
    pid = product(service)
    for country in ("PL", "DE"):
        link = service.create_link(WS, pid, "Winter", "instagram", country, "a")
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 50.0), channel="instagram", campaign=link["campaign_token"])
    spend(service, pid, december(12, 50.0), channel="Facebook", campaign="Ads Manager name", source="manual")
    assert overall(service, pid)["status"] == "overlapping_spend_sources"


def test_two_channels_on_one_day_are_added(service):
    pid = product(service)
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 5.0))
    spend(service, pid, december(12, 15.0), channel="apple_ads", source="manual", campaign="search")
    assert overall(service, pid)["cost_per_install"] == 0.2


def test_spend_without_a_platform_is_named_and_not_split(service):
    pid = product(service)
    downloads(service, pid, december(12, 100))
    spend(service, pid, december(12, 40.0))
    spend(service, pid, december(12, 7.0), platform="", campaign="other")
    report = service.report(WS, pid)["overall_economics"]
    assert report["unassigned_spend"] == [{"currency": "PLN", "spend": 7.0}]
    assert report["ios"]["cost_per_install"] == 0.4


def test_a_store_without_reports_and_test_mode(service):
    pid = product(service)
    spend(service, pid, december(12, 40.0))
    result = overall(service, pid)
    assert (result["status"], result["spend"], result["installs"]) == ("not_reported_yet", 40.0, None)
    assert service.report(WS, pid, test_mode=True)["overall_economics"] is None


def test_the_selected_dates_choose_the_ads_and_downloads_but_not_the_later_payments(service):
    pid = product(service)
    downloads(service, pid, december(12, 100, 200, 300))
    spend(service, pid, december(12, 10.0, 20.0, 30.0), currency="USD")
    purchases(service, pid, [("2026-12-13", "2026-12-13", 1, "5.00"), ("2026-12-14", "2026-12-13", 1, "9.00")])
    result = overall(service, pid, since="2026-12-13", until="2026-12-13")
    assert (result["installs"], result["cost_per_install"], result["revenue"], result["roas"]) == (200, 0.1, 14.0, 0.7)
    assert result["revenue_through"] == "2026-12-29"
