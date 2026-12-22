import json
import sqlite3
from datetime import date

from fpmeasure.connectors.apple_ads import load_campaign_days
from fpmeasure.connectors.meta import parse_insights
from fpmeasure.connectors.revenuecat import parse_chart
from fpmeasure.model import OutcomeRow, SpendRow

# 2026-10-26 and 2026-10-27, 00:00 UTC
D26, D27 = 1793232000 - 3 * 86400, 1793232000 - 2 * 86400

CHART = {
    "values": [
        {"cohort": D26, "measure": 0, "segment": 0, "value": 63, "incomplete": False},
        {"cohort": D26, "measure": 0, "segment": 1, "value": 41, "incomplete": False},
        {"cohort": D26, "measure": 1, "segment": 1, "value": 1, "incomplete": True},
        {"cohort": D26, "measure": 0, "segment": 2, "value": 12, "incomplete": False},
        {"cohort": D26, "measure": 1, "segment": 2, "value": 0, "incomplete": True},
        {"cohort": D27, "measure": 0, "segment": 2, "value": 22, "incomplete": False},
        {"cohort": D27, "measure": 1, "segment": 2, "value": 1, "incomplete": True},
    ],
    "segments": [
        {"display_name": "Total", "is_total": True},
        {"display_name": "Organic"},
        {"display_name": "Click"},
    ],
    "measures": [
        {"display_name": "New Customers"},
        {"display_name": "Paying Customers (7 days)"},
    ],
}


def test_revenuecat_chart_becomes_daily_outcomes_per_segment():
    rows = parse_chart(CHART, channel="apple_ads")

    assert OutcomeRow(
        day=date(2026, 10, 27),
        channel="apple_ads",
        segment="Click",
        new_customers=22,
        paying_customers=1,
        incomplete=True,
    ) in rows
    # The Total segment is derived, never an outcome of its own.
    assert all(r.segment != "Total" for r in rows)
    assert {r.segment for r in rows} == {"Organic", "Click"}


def test_revenuecat_chart_without_paying_measure_counts_zero_paying():
    chart = {**CHART, "measures": [{"display_name": "New Customers"}]}
    chart["values"] = [v for v in CHART["values"] if v["measure"] == 0]

    rows = parse_chart(chart, channel="x")

    assert all(r.paying_customers == 0 for r in rows)


def test_apple_ads_campaign_days_filtered_by_label_prefix(tmp_path):
    db = tmp_path / "aaa.sqlite"
    con = sqlite3.connect(db)
    con.execute(
        "create table daily_metrics (level text, key text, date text, granularity text,"
        " campaign_id integer, label text, spend real, impressions integer, taps integer,"
        " tap_new_downloads integer, tap_redownloads integer, view_installs integer)"
    )
    rows = [
        ("campaign", "1", "2026-10-26", "DAILY", 1, "PL Demo Search", 2.5, 30, 9, 6, 0, 0),
        ("campaign", "2", "2026-10-26", "DAILY", 2, "US - Discovery", 9.0, 100, 4, 1, 0, 0),
        ("campaign", "1", "2026-10-25", "DAILY", 1, "PL Demo Search", 1.0, 10, 2, 1, 0, 0),
        ("keyword", "k", "2026-10-26", "DAILY", 1, "PL Demo Search", 2.5, 30, 9, 6, 0, 0),
        ("campaign", "1", "2026-10-26", "WEEKLY", 1, "PL Demo Search", 99, 0, 0, 0, 0, 0),
    ]
    con.executemany("insert into daily_metrics values (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()

    spend = load_campaign_days(
        db, since=date(2026, 10, 26), until=date(2026, 10, 26), label_prefix="PL"
    )

    assert spend == [
        SpendRow(
            day=date(2026, 10, 26),
            channel="apple_ads",
            campaign="PL Demo Search",
            ad=None,
            spend=2.5,
            impressions=30,
            clicks=9,
            platform_installs=6,
        )
    ]


def test_apple_ads_can_count_redownloads_like_first_party_new_customers(tmp_path):
    db = tmp_path / "aaa.sqlite"
    con = sqlite3.connect(db)
    con.execute(
        "create table daily_metrics (level text, key text, date text, granularity text,"
        " campaign_id integer, label text, spend real, impressions integer, taps integer,"
        " tap_new_downloads integer, tap_redownloads integer, view_installs integer)"
    )
    con.execute(
        "insert into daily_metrics values"
        " ('campaign','1','2026-10-26','DAILY',1,'PL Demo Search',2.5,30,9,6,3,0)"
    )
    con.commit()

    spend = load_campaign_days(
        db,
        since=date(2026, 10, 26),
        until=date(2026, 10, 26),
        include_redownloads=True,
    )

    assert spend[0].platform_installs == 9


def test_meta_insight_rows_become_spend_rows():
    rows = [
        {
            "date_start": "2026-10-29",
            "campaign_name": "Demo Traffic",
            "ad_name": "Kite",
            "amount_spent": {"value": "8.50", "unit": "PLN"},
            "impressions": "950",
            "link_click": "32",
        },
        {
            "date_start": "2026-10-29",
            "campaign_name": "Demo Traffic",
            "ad_name": "Boat",
            "spend": "4.50",
            "impressions": "650",
            "inline_link_clicks": "14",
        },
    ]

    spend = parse_insights(rows)

    assert spend[0] == SpendRow(
        day=date(2026, 10, 29),
        channel="meta",
        campaign="Demo Traffic",
        ad="Kite",
        spend=8.50,
        impressions=950,
        clicks=32,
        platform_installs=None,
    )
    assert spend[1].spend == 4.50 and spend[1].clicks == 14


def test_meta_insights_accept_the_mcp_string_payload():
    payload = {"ad_entities": json.dumps([{"date_start": "2026-10-29", "spend": "1"}])}

    assert parse_insights(payload)[0].spend == 1.0
