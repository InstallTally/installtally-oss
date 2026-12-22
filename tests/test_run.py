import json
import sqlite3

from fpmeasure.cli import run_config

D26 = 1793232000 - 3 * 86400  # 2026-10-26 00:00 UTC


def _sqlite(path):
    con = sqlite3.connect(path)
    con.execute(
        "create table daily_metrics (level text, key text, date text, granularity text,"
        " campaign_id integer, label text, spend real, impressions integer, taps integer,"
        " tap_new_downloads integer, tap_redownloads integer, view_installs integer)"
    )
    con.execute(
        "insert into daily_metrics values"
        " ('campaign','1','2026-10-26','DAILY',1,'PL Demo Search',6.0,50,12,8,0,0)"
    )
    con.commit()


def _chart(path, segments, values):
    path.write_text(
        json.dumps(
            {
                "segments": [{"display_name": "Total", "is_total": True}]
                + [{"display_name": s} for s in segments],
                "measures": [
                    {"display_name": "New Customers"},
                    {"display_name": "Paying Customers (7 days)"},
                ],
                "values": values,
            }
        )
    )


def test_run_writes_a_report_with_channel_and_ad_results(tmp_path):
    _sqlite(tmp_path / "aaa.sqlite")
    _chart(
        tmp_path / "rc_apple.json",
        ["Organic", "Click"],
        [
            {"cohort": D26, "measure": 0, "segment": 1, "value": 40},
            {"cohort": D26, "measure": 1, "segment": 1, "value": 2},
            {"cohort": D26, "measure": 0, "segment": 2, "value": 6},
            {"cohort": D26, "measure": 1, "segment": 2, "value": 1},
        ],
    )
    (tmp_path / "meta.json").write_text(
        json.dumps(
            [
                {"date_start": "2026-10-26", "ad_name": "Kite", "spend": "9", "impressions": "900", "inline_link_clicks": "30"},
                {"date_start": "2026-10-26", "ad_name": "Boat", "spend": "3", "impressions": "300", "inline_link_clicks": "5"},
            ]
        )
    )
    _chart(
        tmp_path / "rc_meta.json",
        ["demo_kite", "demo_boat"],
        [
            {"cohort": D26, "measure": 0, "segment": 1, "value": 6},
            {"cohort": D26, "measure": 0, "segment": 2, "value": 1},
        ],
    )
    config = tmp_path / "config.toml"
    config.write_text(
        f"""
[run]
min_cell = 5

[[channels]]
name = "Demo Search Ads"
ceiling = 1.0
stop_above = 1.3
daily = true
[channels.spend]
source = "apple_ads_sqlite"
db = "{tmp_path / 'aaa.sqlite'}"
label_prefix = "PL"
since = "2026-10-26"
until = "2026-10-26"
[channels.outcomes]
source = "revenuecat_chart_file"
file = "{tmp_path / 'rc_apple.json'}"
attributed_segments = ["Click"]
baseline_segment = "Organic"

[[channels]]
name = "Demo Social Android"
ceiling = 2.10
stop_above = 3.0
[channels.spend]
source = "meta_insights_file"
file = "{tmp_path / 'meta.json'}"
[channels.outcomes]
source = "revenuecat_chart_file"
file = "{tmp_path / 'rc_meta.json'}"
attributed_segments = ["demo_kite", "demo_boat"]
[channels.ads]
Kite = "demo_kite"
Boat = "demo_boat"
"""
    )

    results, markdown = run_config(config, out_dir=tmp_path / "out")

    apple = results["Demo Search Ads"]["channel"]
    assert apple["cpi"] == 1.0 and apple["reconciliation"] == 0.75
    assert [d["name"] for d in results["Demo Search Ads"]["days"]] == ["2026-10-26"]
    assert results["Demo Search Ads"]["days"][0]["first_party_installs"] == 6
    assert results["Demo Search Ads"]["min_cell"] == 5
    assert results["Demo Search Ads"]["variant_of"] is None
    assert results["Demo Search Ads"]["min_installs"] == 100
    meta_ads = {a["name"]: a for a in results["Demo Social Android"]["ads"]}
    assert meta_ads["Kite"]["cpi"] == 1.5 and meta_ads["Kite"]["decision"] == "scale"
    # One install is below the cell minimum, so Boat gets no CPI.
    assert meta_ads["Boat"]["first_party_installs"] is None
    assert "Demo Search Ads" in markdown and "| Kite |" in markdown
    assert (tmp_path / "out" / "report.md").exists()
    assert json.loads((tmp_path / "out" / "results.json").read_text()) == results
