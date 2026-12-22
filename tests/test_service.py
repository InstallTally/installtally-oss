"""Acceptance: two products, owned links, install matching, MCP-ready operations."""

import pytest
from fpmeasure.service import Service, ServiceError


@pytest.fixture
def service(tmp_path):
    return Service(tmp_path / "service.sqlite", "https://links.example.com")


def product(s, workspace="owner", slug="mommy"):
    return s.create_product(
        workspace,
        slug,
        "Example",
        android_package="com.example." + slug,
        ios_app_id="1234567890",
        apple_provider_token="123456789",
        measurement_mode="referral",
    )


def test_two_products_need_configuration_only_and_are_isolated(service):
    a = product(service)
    b = product(service, slug="other")
    link = service.create_link("owner", a["id"], "H1", "meta", "US", "h1")
    click = service.resolve_link(link["slug"], "android")
    assert "com.example.mommy" in click["url"]
    assert "fp_click" in click["url"]
    assert service.record_install(
        a["id"], "install-one", "android", click["referral_token"]
    )["attributed"]
    assert service.record_install(
        a["id"], "install-one", "android", click["referral_token"]
    )["duplicate"]
    assert service.report("owner", a["id"])["totals"]["installs"] == 1
    assert service.report("owner", b["id"])["totals"]["installs"] == 0
    with pytest.raises(ServiceError):
        service.report("intruder", a["id"])
    with pytest.raises(ServiceError):
        service.create_link("intruder", a["id"], "H1", "meta", "US", "h1")


def test_referral_cannot_be_forged_reused_or_cross_product(service):
    a, b = product(service), product(service, slug="other")
    link = service.create_link("owner", a["id"], "H1", "meta", "PL", "h1")
    click = service.resolve_link(link["slug"], "android")
    for pid, token in [(b["id"], click["referral_token"]), (a["id"], "invented")]:
        with pytest.raises(ServiceError):
            service.record_install(pid, "i1", "android", token)
    service.record_install(a["id"], "i1", "android", click["referral_token"])
    with pytest.raises(ServiceError):
        service.record_install(a["id"], "i2", "android", click["referral_token"])
    assert service.report("owner", a["id"])["totals"]["installs"] == 1


def test_test_mode_does_not_pollute_live_reports(service):
    a = product(service)
    link = service.create_link(
        "owner", a["id"], "QA", "test", "PL", "qa", test_mode=True
    )
    click = service.resolve_link(link["slug"], "android")
    service.record_install(a["id"], "qa-install", "android", click["referral_token"])
    assert service.report("owner", a["id"])["totals"]["installs"] == 0
    assert service.report("owner", a["id"], test_mode=True)["totals"]["installs"] == 1
    status = service.integration_status("owner", a["id"])
    assert status["android"]["test_install_received"]
    assert not status["android"]["production_verified"]


def test_ios_tokens_preserved_without_inventing_deferred_attribution(service):
    a = product(service)
    link = service.create_link("owner", a["id"], "H1", "meta", "US", "h1")
    click = service.resolve_link(link["slug"], "ios")
    assert "pt=123456789" in click["url"] and "ct=" in click["url"]
    assert click["referral_token"] is None
    assert (
        service.integration_status("owner", a["id"])["ios"]["method"]
        == "apple_campaign_aggregate"
    )
    with pytest.raises(ServiceError):
        service.record_install(a["id"], "i1", "ios", "invented")


def test_no_open_redirect_and_archive_stops_link(service):
    with pytest.raises(ServiceError):
        service.create_product(
            "owner", "unsafe", "Unsafe", android_package="com.example;evil"
        )
    with pytest.raises(ServiceError):
        service.create_product(
            "owner", "unsafe", "Unsafe", web_url="http://127.0.0.1/private"
        )
    a = product(service)
    link = service.create_link("owner", a["id"], "H1", "meta", "PL", "h1")
    service.archive_link("owner", a["id"], link["id"])
    with pytest.raises(ServiceError):
        service.resolve_link(link["slug"], "android")


def test_cost_import_is_idempotent_and_currencies_never_mixed(service):
    a = product(service)
    rows = [
        {
            "day": "2026-11-02",
            "channel": "meta",
            "campaign": "H1",
            "ad": "h1",
            "country": "PL",
            "currency": "PLN",
            "spend": 20,
            "clicks": 10,
        }
    ]
    service.import_spend("owner", a["id"], rows)
    service.import_spend("owner", a["id"], rows)
    service.import_spend("owner", a["id"], [dict(rows[0], currency="EUR", spend=3)])
    report = service.report("owner", a["id"])
    assert {r["currency"]: r["spend"] for r in report["costs"]} == {"PLN": 20, "EUR": 3}
    assert report["measurement_status"] == "no_attributed_installs"
    with pytest.raises(ServiceError):
        service.import_spend("other", a["id"], rows)


def test_atomic_bad_import_and_missing_product_fail_closed(service):
    a = product(service)
    rows = [
        {
            "day": "2026-11-02",
            "channel": "meta",
            "campaign": "H1",
            "ad": "h1",
            "country": "PL",
            "currency": "PLN",
            "spend": 20,
            "clicks": 10,
        }
    ]
    with pytest.raises(ServiceError):
        service.import_spend("owner", a["id"], rows + [dict(rows[0], spend=-3)])
    assert service.report("owner", a["id"])["costs"] == []
    with pytest.raises(ServiceError):
        service.report("owner", "")


def test_dates_filter_clicks_installs_and_spend(service):
    a = product(service)
    link = service.create_link("owner", a["id"], "H1", "meta", "PL", "h1")
    service.resolve_link(link["slug"], "android")
    assert (
        service.report("owner", a["id"], since="2000-01-01", until="2000-01-02")[
            "totals"
        ]["clicks"]
        == 0
    )
    with pytest.raises(ServiceError):
        service.report("owner", a["id"], since="2026-11-05", until="2026-11-02")


def test_expired_referral_and_archive_product_cannot_accept_install(service):
    p = product(service)
    link = service.create_link("owner", p["id"], "H1", "meta", "PL", "h1")
    click = service.resolve_link(link["slug"], "android")
    with service.db() as db:
        db.execute("UPDATE clicks SET expires_at='2000-01-01T00:00:00+00:00'")
    with pytest.raises(ServiceError):
        service.record_install(p["id"], "i1", "android", click["referral_token"])
    service.archive_product("owner", p["id"])
    with pytest.raises(ServiceError):
        service.resolve_link(link["slug"], "android")


def test_platform_evidence_does_not_claim_web_test_as_android_install(service):
    p = service.create_product(
        "owner",
        "website",
        "Website",
        web_url="https://example.com",
        measurement_mode="referral",
    )
    link = service.create_link(
        "owner", p["id"], "QA", "test", "PL", "qa", test_mode=True
    )
    click = service.resolve_link(link["slug"], "web")
    service.record_install(p["id"], "web-session", "web", click["referral_token"])
    assert not service.integration_status("owner", p["id"])["android"][
        "test_install_received"
    ]


def test_duplicate_spend_sources_are_not_silently_added(service):
    p = product(service)
    r = {
        "day": "2026-11-02",
        "channel": "meta",
        "campaign": "H1",
        "ad": "h1",
        "country": "PL",
        "currency": "PLN",
        "spend": 10,
        "clicks": 5,
    }
    service.import_spend("owner", p["id"], [r], source="csv")
    service.import_spend("owner", p["id"], [r], source="api")
    costs = service.report("owner", p["id"])["costs"]
    assert len(costs) == 2 and {c["source"] for c in costs} == {"csv", "api"}


def test_report_keeps_country_campaign_and_source_for_cost_reconciliation(service):
    p = product(service)
    rows = [
        {
            "day": "2026-11-01",
            "channel": "apple_ads",
            "campaign": "123",
            "ad": "",
            "country": "PL",
            "currency": "EUR",
            "spend": 10,
            "clicks": 5,
        },
        {
            "day": "2026-11-01",
            "channel": "apple_ads",
            "campaign": "456",
            "ad": "",
            "country": "US",
            "currency": "EUR",
            "spend": 20,
            "clicks": 10,
        },
    ]
    service.import_spend("owner", p["id"], rows, source="apple")
    actual = service.report("owner", p["id"])["spend_rows"]
    assert {(r["country"], r["campaign"], r["source"], r["spend"]) for r in actual} == {
        ("PL", "123", "apple", 10),
        ("US", "456", "apple", 20),
    }


def test_ios_campaign_cannot_claim_tracking_without_provider_token(service):
    p = service.create_product("owner", "ios-only", "iOS", ios_app_id="12345")
    link = service.create_link("owner", p["id"], "H1", "meta", "PL", "h1")
    with pytest.raises(ServiceError, match="provider token"):
        service.resolve_link(link["slug"], "ios")
