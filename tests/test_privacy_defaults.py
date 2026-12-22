"""Privacy first is enforced by the service and communicated to MCP agents."""

import pytest
from urllib.parse import parse_qs, urlsplit
from fpmeasure.service import Service, ServiceError


@pytest.fixture
def service(tmp_path):
    return Service(tmp_path / "service.sqlite", "https://links.example.com")


def test_new_product_uses_shared_campaign_tags_without_per_click_records(service):
    p = service.create_product(
        "owner", "privacy", "Privacy", android_package="com.example.privacy"
    )
    assert p["config"]["measurement_mode"] == "aggregate"
    link = service.create_link("owner", p["id"], "H1", "meta", "PL", "h1")
    a = service.resolve_link(link["slug"], "android")
    b = service.resolve_link(link["slug"], "android")
    assert a["url"] == b["url"] and a["referral_token"] is None
    q = parse_qs(urlsplit(a["url"]).query)
    assert q["utm_source"] == ["meta"] and q["utm_campaign"] == [link["campaign_token"]]
    assert "fp_click" not in a["url"] and "fp_product" not in a["url"]
    with service.db() as db:
        assert db.execute("SELECT COUNT(*) FROM clicks").fetchone()[0] == 0
    status = service.integration_status("owner", p["id"])
    assert status["android"]["method"] == "google_play_campaign_aggregate"
    assert status["sdk_required"] is False
    report = service.report("owner", p["id"])
    assert report["totals"] == {"clicks": None, "installs": None}
    assert report["revenue_status"] == "unavailable"


def test_existing_product_without_mode_fails_closed_to_aggregate(service):
    p = service.create_product(
        "owner",
        "legacy",
        "Legacy",
        android_package="com.example.legacy",
        measurement_mode="referral",
    )
    link = service.create_link("owner", p["id"], "H1", "meta", "PL", "h1")
    old = service.resolve_link(link["slug"], "android")
    with service.db() as db:
        db.execute(
            "UPDATE products SET config=json_remove(config,'$.measurement_mode') WHERE id=?",
            (p["id"],),
        )
    new = service.resolve_link(link["slug"], "android")
    assert new["referral_token"] is None
    with pytest.raises(ServiceError, match="aggregate"):
        service.record_install(p["id"], "install", "android", old["referral_token"])


def test_aggregate_web_and_ios_redirects_have_no_person_level_tokens(service):
    p = service.create_product(
        "owner",
        "both",
        "Both",
        web_url="https://example.com",
        ios_app_id="12345",
        apple_provider_token="123",
    )
    link = service.create_link("owner", p["id"], "H1", "meta", "PL", "h1")
    assert (
        service.resolve_link(link["slug"], "web")["url"]
        == service.resolve_link(link["slug"], "web")["url"]
    )
    service.resolve_link(link["slug"], "ios")
    with service.db() as db:
        assert db.execute("SELECT COUNT(*) FROM clicks").fetchone()[0] == 0


def test_mode_is_validated_and_cannot_be_implicitly_enabled(service):
    with pytest.raises(ServiceError):
        service.create_product(
            "owner",
            "bad",
            "Bad",
            android_package="com.example.bad",
            measurement_mode="anything",
        )


def test_aggregate_reporting_does_not_expose_historical_referral_counts(service):
    p = service.create_product(
        "owner",
        "legacy",
        "Legacy",
        android_package="com.example.legacy",
        measurement_mode="referral",
    )
    link = service.create_link("owner", p["id"], "H1", "meta", "PL", "h1")
    click = service.resolve_link(link["slug"], "android")
    service.record_install(p["id"], "i1", "android", click["referral_token"])
    with service.db() as db:
        db.execute(
            "UPDATE products SET config=json_remove(config,'$.measurement_mode') WHERE id=?",
            (p["id"],),
        )
    r = service.report("owner", p["id"])
    assert r["totals"]["installs"] is None
    assert all(l["installs"] is None and l["clicks"] is None for l in r["links"])


def test_aggregate_campaign_revenue_is_retained_but_missing_revenue_stays_unknown(
    service,
):
    p = service.create_product(
        "owner", "revenue", "Revenue", ios_app_id="12345", apple_provider_token="123"
    )
    row = {
        "day": "2026-11-02",
        "channel": "meta",
        "campaign": "h1",
        "country": "PL",
        "platform": "ios",
        "installs": 10,
    }
    service.import_outcomes("owner", p["id"], [row], source="apple_campaigns")
    report = service.report("owner", p["id"])
    assert (
        report["revenue_status"] == "unavailable"
        and report["aggregate_outcomes"][0]["revenue"] is None
    )
    service.import_outcomes(
        "owner",
        p["id"],
        [dict(row, revenue=30, currency="EUR")],
        source="apple_campaigns",
    )
    report = service.report("owner", p["id"])
    assert report["revenue_status"] == "reported_aggregate"
    assert any(
        r["revenue"] == 30 and r["currency"] == "EUR"
        for r in report["aggregate_outcomes"]
    )
