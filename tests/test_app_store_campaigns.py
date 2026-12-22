"""Campaign totals from the file App Store Connect exports on its Campaigns page.

Apple's API leaves small campaigns out. The page and its file show the whole
total of a campaign for the chosen dates, so a cost per download is exact there.
A zero in the file is a dash on the page: hidden or none, so it stays unknown.
"""

import pytest
from test_account_api import PREFIX, app_client, headers, new_workspace, signed_login  # noqa: F401
from test_store_results import WS, product

from fpmeasure.app_store_campaigns import AppStoreCampaigns, parse_campaigns
from fpmeasure.app_store_commerce import AppStoreCommerce
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports


def exported(*rows, start="9/16/26", end="12/14/26", extra=""):
    return (f'Name,"Orbit: Notes, Plans"\nStart Date,{start}\nEnd Date,{end}\n{extra}\n'
            "Campaign,Impressions,Total Downloads,Proceeds,Sessions\n"
            + "\n".join(f'"{name}",{a:.1f},{b:.1f},{c:.1f},{d:.1f}' for name, a, b, c, d in rows))


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://links.example.com")
    StoreReports(service)
    AppStoreReports(service)
    AppStoreCommerce(service)
    AppStoreCampaigns(service)
    return service


@pytest.fixture
def campaign(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    with service.db() as db:
        db.execute("UPDATE links SET created_at='2026-12-12T09:00:00+00:00' WHERE id=?", (link["id"],))
    service.import_spend(WS, pid, [
        {"day": day, "channel": "meta", "campaign": link["campaign_token"], "ad": "", "country": "PL", "currency": "PLN",
         "spend": amount, "clicks": 1, "platform": "ios"}
        for day, amount in [("2026-12-12", 20.0), ("2026-12-13", 25.0), ("2026-12-14", 12.0), ("2026-12-15", 30.0)]], "meta")
    return pid, link


def ios(service, pid, link, **dates):
    return next(r for r in service.report(WS, pid, **dates)["link_results"] if r["link_id"] == link["id"])["economics"]["ios"]


def test_the_exported_file_is_read_with_its_dates_and_unknown_zeros():
    found = parse_campaigns(exported(("fp_a", 165, 19, 0, 18), ("fp_b", 0, 0, 0, 0)))
    assert found == {"app_name": "Orbit: Notes, Plans", "start_day": "2026-09-16", "end_day": "2026-12-14", "campaigns": [
        {"campaign": "fp_a", "impressions": 165, "downloads": 19, "proceeds_usd": None, "sessions": 18},
        {"campaign": "fp_b", "impressions": None, "downloads": None, "proceeds_usd": None, "sessions": None}]}
    windows = "﻿" + exported(("fp_a", 1, 5, 2, 0)).replace("\n", "\r\n")
    assert parse_campaigns(windows)["campaigns"][0]["proceeds_usd"] == 2.0


@pytest.mark.parametrize("text", [
    "", "Date,Downloads\n2026-12-14,5", "x" * 500_001,
    exported(("fp_a", 1, 5, 0, 0), start="31/12/26"),            # not a month
    exported(("fp_a", 1, 5, 0, 0), start="12/15/26"),            # starts after it ends
    exported(("fp_a", 1, 5, 0, 0), extra="Territory,Poland\n"),  # filtered, so not the whole campaign
    exported(("fp_a", 1, 5, 0, 0), ("fp_a", 1, 6, 0, 0)),        # one campaign twice
    exported(("fp_a", 1, 5.5, 0, 0)), exported(("fp_a", 1, -5, 0, 0)),
])
def test_anything_else_is_refused_without_echoing_its_cells(text):
    with pytest.raises(ServiceError) as error:
        parse_campaigns(text)
    assert "fp_a" not in str(error.value) and "Poland" not in str(error.value)


def test_downloads_from_the_file_give_the_cost_per_install(service, campaign):
    pid, link = campaign
    token = link["campaign_token"]
    assert ios(service, pid, link)["cpi"] is None
    saved = AppStoreCampaigns(service).save(WS, pid, exported((token, 165, 19, 0, 18), ("other", 732, 120, 2, 480)))
    assert saved == {"start_day": "2026-09-16", "end_day": "2026-12-14", "matched": 1, "without_downloads": 0, "not_matched": 1}
    result = ios(service, pid, link)
    assert (result["installs"], result["installs_lower_bound"], result["installs_source"]) == (19, False, "campaigns_file")
    assert (result["cpi"], result["cpi_spend"], result["cpi_through"], result["cpi_status"]) == (3.0, 57.0, "2026-12-14", "ok")
    assert result["roas"] is None and result["roas_status"] == "revenue_unknown"
    # Dates from the link's first day on still hold everything the file counted; later ones do not.
    assert ios(service, pid, link, since="2026-12-12")["installs"] == 19
    assert ios(service, pid, link, since="2026-12-13")["installs"] is None
    assert ios(service, pid, link, until="2026-12-13")["installs"] is None


def test_a_campaign_below_apples_minimum_is_named_but_stays_unknown(service, campaign):
    pid, link = campaign
    saved = AppStoreCampaigns(service).save(WS, pid, exported((link["campaign_token"], 0, 0, 0, 0)))
    assert (saved["matched"], saved["without_downloads"]) == (1, 1)
    assert ios(service, pid, link)["installs"] is None


def test_several_campaigns_in_one_country_keep_their_own_cost(service, campaign):
    pid, link = campaign
    other = service.create_link(WS, pid, "ios two", "meta", "PL", "h2")
    with service.db() as db:
        db.execute("UPDATE links SET created_at='2026-12-12T09:00:00+00:00' WHERE id=?", (other["id"],))
    service.import_spend(WS, pid, [{"day": "2026-12-13", "channel": "meta", "campaign": other["campaign_token"], "ad": "",
                                    "country": "PL", "currency": "PLN", "spend": 42.0, "clicks": 1, "platform": "ios"}], "meta")
    AppStoreCampaigns(service).save(WS, pid, exported((link["campaign_token"], 1, 19, 0, 1), (other["campaign_token"], 1, 7, 0, 1)))
    assert (ios(service, pid, link)["cpi"], ios(service, pid, other)["cpi"]) == (3.0, 6.0)


def test_proceeds_in_the_file_give_the_return(service, campaign):
    pid, link = campaign
    service.import_exchange_rates([{"day": "2026-12-11", "base": "USD", "quote": "PLN", "rate": 4.0}], "nbp")
    AppStoreCampaigns(service).save(WS, pid, exported((link["campaign_token"], 165, 19, 5.7, 18)))
    result = ios(service, pid, link)
    assert (result["revenue_usd"], result["revenue"], result["revenue_source"]) == (5.7, 22.8, "campaigns_file")
    assert (result["roas"], result["roas_through"], result["roas_status"]) == (0.4, "2026-12-14", "ok")


def test_the_newest_file_is_used_and_never_added_to_another(service, campaign):
    pid, link = campaign
    campaigns, token = AppStoreCampaigns(service), link["campaign_token"]
    campaigns.save(WS, pid, exported((token, 165, 19, 0, 18)))
    campaigns.save(WS, pid, exported((token, 210, 29, 0, 20), end="12/15/26"))
    assert (ios(service, pid, link)["installs"], ios(service, pid, link)["cpi"]) == (29, 3.0)
    assert ios(service, pid, link, until="2026-12-14")["installs"] == 19


def test_a_filtered_file_cannot_replace_a_whole_one(service, campaign):
    """The page can filter to one download day; the count then no longer belongs to the dates in the file."""
    pid, link = campaign
    campaigns, token = AppStoreCampaigns(service), link["campaign_token"]
    campaigns.save(WS, pid, exported((token, 165, 19, 0, 18)))
    for end in ("12/14/26", "12/15/26"):
        with pytest.raises(ServiceError, match="fewer downloads"):
            campaigns.save(WS, pid, exported((token, 53, 7, 0, 3), end=end))
    campaigns.save(WS, pid, exported((token, 53, 7, 0, 3), start="12/12/26", end="12/12/26"))  # one day by its dates
    assert ios(service, pid, link)["installs"] == 19


def test_a_file_of_another_app_is_refused(service, campaign):
    with pytest.raises(ServiceError, match="does not name any of this app"):
        AppStoreCampaigns(service).save(WS, campaign[0], exported(("other", 732, 120, 2, 480)))
    with pytest.raises(ServiceError):
        AppStoreCampaigns(service).save("stranger", campaign[0], exported((campaign[1]["campaign_token"], 1, 5, 0, 0)))


def test_a_larger_count_from_apples_reports_wins(service, campaign):
    pid, link = campaign
    token = link["campaign_token"]
    AppStoreCampaigns(service).save(WS, pid, exported((token, 165, 19, 0, 18)))
    AppStoreCommerce(service).store(pid, "downloads", "MONTHLY", "m1", "2027-01-05", [
        {"period_start": "2026-12-01", "period_end": "2026-12-31", "campaign": token, "territory": "PL",
         "item": "first_time_download", "count": 60, "proceeds_usd": None, "sales_usd": None, "paying_users": None}])
    result = ios(service, pid, link)
    assert (result["installs"], result["installs_source"], result["cpi_status"]) == (60, "store_report", "at_most")


def test_the_result_follows_the_published_contract(service, campaign):
    from jsonschema import Draft202012Validator

    from fpmeasure.public_contracts import build_openapi

    pid, link = campaign
    AppStoreCampaigns(service).save(WS, pid, exported((link["campaign_token"], 165, 19, 0, 18)))
    schema = build_openapi()
    Draft202012Validator({"$ref": "#/components/schemas/Report", "components": schema["components"]}).validate(
        service.report(WS, pid))
    economics = schema["components"]["schemas"]["Report"]["properties"]["link_results"]["items"]["properties"]["economics"]
    assert "installs_source" in economics["properties"]["ios"]["required"]


def test_the_panel_adds_the_file_with_a_session_and_csrf(app_client):  # noqa: F811
    client, browser, provider = app_client
    accounts = browser.accounts
    owner = signed_login(client, provider)
    workspace = new_workspace(client, owner)["id"]
    inside = {"X-Fpmeasure-Workspace": workspace}
    pid = client.post(PREFIX + "/products", headers=headers(owner, **inside), json={
        "slug": "orbit", "name": "Orbit", "ios_app_id": "123456789", "apple_provider_token": "12345"}).json()["id"]
    token = client.post(f"{PREFIX}/products/{pid}/links", headers=headers(owner, **inside),
                        json={"name": "pl_top3", "channel": "meta", "country": "PL", "ad": "top3"}).json()["campaign_token"]
    path, text = f"{PREFIX}/products/{pid}/app-store-campaigns", exported((token, 165, 19, 0, 18), ("someone_else", 9, 7, 0, 1))

    saved = client.post(path, headers=headers(owner, **inside), json={"text": text})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"start_day": "2026-09-16", "end_day": "2026-12-14", "matched": 1, "without_downloads": 0, "not_matched": 1}
    assert "no-store" in saved.headers["cache-control"]

    assert client.post(path, headers=headers(owner, **inside) | {"X-Fpmeasure-CSRF": "wrong"},
                       json={"text": text}).status_code == 403
    assert client.post(path, headers=headers(owner, **inside), json={"text": 7}).status_code == 400
    refused = client.post(path, headers=headers(owner, **inside), json={"text": "Campaign\nprivate_name"})
    assert refused.status_code == 400 and "private_name" not in refused.text

    reader = signed_login(client, provider, "reader")
    reader_id = client.get(PREFIX + "/me", headers=headers(reader)).json()["account"]["id"]
    accounts.set_member(accounts.authenticate(owner["token"]), workspace, reader_id, "viewer")
    assert client.post(path, headers=headers(reader, **inside), json={"text": text}).status_code == 403
    stranger = signed_login(client, provider, "stranger")
    assert client.post(path, headers=headers(stranger, **inside), json={"text": text}).status_code == 403
