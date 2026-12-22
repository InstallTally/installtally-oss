import sqlite3, json
import pytest
from fpmeasure.sources import DataSources
from fpmeasure.service import Service, ServiceError


def test_apple_source_filters_product_app_and_preserves_freshness(tmp_path):
    db = tmp_path / "apple.sqlite"
    c = sqlite3.connect(db)
    c.executescript(
        "CREATE TABLE entities(kind TEXT,id TEXT,payload TEXT); CREATE TABLE daily_metrics(level TEXT,campaign_id INTEGER,label TEXT,date TEXT,granularity TEXT,currency TEXT,spend REAL,taps INTEGER,tap_new_downloads INTEGER,ingested_at TEXT);"
    )
    for cid, app in [(1, "12345"), (2, "99999")]:
        c.execute(
            "INSERT INTO entities VALUES(?,?,?)",
            (
                "campaign",
                str(cid),
                json.dumps(
                    {
                        "id": cid,
                        "promotedObjectId": app,
                        "targeting": {"countryOrRegion": {"include": ["PL"]}},
                    }
                ),
            ),
        )
        c.execute(
            "INSERT INTO daily_metrics VALUES('campaign',?,'Campaign','2026-11-01','DAILY','EUR',10,20,5,'2026-11-02T10:00:00')",
            (cid,),
        )
    c.commit()
    c.close()
    service = Service(tmp_path / "app.sqlite", "https://links.example.com")
    p = service.create_product("owner", "test", "Test", ios_app_id="12345")
    sources = DataSources(
        service,
        {
            "apple": {
                "product_id": p["id"],
                "workspace": "owner",
                "type": "apple_ads_sqlite",
                "db": str(db),
                "ios_app_id": "12345",
            }
        },
    )
    assert sources.list_sources("owner", p["id"])[0]["id"] == "apple"
    result = sources.sync("owner", p["id"], "apple", "2026-11-01", "2026-11-01")
    assert result["data_through"] == "2026-11-01"
    report = service.report("owner", p["id"])
    assert report["costs"][0]["spend"] == 10
    assert sum(r["installs"] for r in report["aggregate_outcomes"]) == 5
    with pytest.raises(ServiceError):
        sources.sync("other", p["id"], "apple", "2026-11-01", "2026-11-01")
    other = service.create_product("owner", "other", "Other", ios_app_id="99999")
    assert sources.list_sources("owner", other["id"]) == []
    with pytest.raises(ServiceError):
        sources.sync("owner", other["id"], "apple", "2026-11-01", "2026-11-01")


def test_zero_activity_without_currency_is_skipped_but_nonzero_is_rejected(tmp_path):
    db = tmp_path / "apple.sqlite"
    c = sqlite3.connect(db)
    c.executescript(
        "CREATE TABLE entities(kind TEXT,id TEXT,payload TEXT); CREATE TABLE daily_metrics(level TEXT,campaign_id INTEGER,label TEXT,date TEXT,granularity TEXT,currency TEXT,spend REAL,taps INTEGER,tap_new_downloads INTEGER,ingested_at TEXT);"
    )
    c.execute(
        "INSERT INTO entities VALUES(?,?,?)",
        ("campaign", "1", json.dumps({"id": 1, "promotedObjectId": "12345"})),
    )
    c.execute(
        "INSERT INTO daily_metrics VALUES('campaign',1,'C','2026-11-01','DAILY',NULL,0,0,0,'2026-11-02')"
    )
    c.commit()
    service = Service(tmp_path / "app.sqlite", "https://links.example.com")
    p = service.create_product("owner", "test", "Test", ios_app_id="12345")
    sources = DataSources(
        service,
        {
            "a": {
                "product_id": p["id"],
                "workspace": "owner",
                "type": "apple_ads_sqlite",
                "db": str(db),
                "ios_app_id": "12345",
            }
        },
    )
    assert sources.sync("owner", p["id"], "a", "2026-11-01", "2026-11-01")["rows"] == 0
    c.execute("UPDATE daily_metrics SET spend=1")
    c.commit()
    c.close()
    with pytest.raises(ServiceError):
        sources.sync("owner", p["id"], "a", "2026-11-01", "2026-11-01")
