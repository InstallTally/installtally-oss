"""A readable name for a campaign link, separate from the name that matches imported spend."""

import pytest
from test_account_api import PREFIX, app_client, headers, new_workspace, signed_login  # noqa: F401

from fpmeasure.service import Service, ServiceError

WS = "studio"


@pytest.fixture
def service(tmp_path):
    return Service(tmp_path / "labels.sqlite", "https://links.example.test")


def product(service, slug="orbit"):
    return service.create_product(WS, slug, slug.title(), android_package=f"com.example.{slug}")["id"]


def link(service, pid, name="pl_ios_top3"):
    return service.create_link(WS, pid, name, "meta", "PL", "top3")


def test_a_label_is_kept_apart_from_the_name_that_matches_spend(service):
    pid = product(service)
    created = link(service, pid)
    assert service.link_labels(WS, pid) == {}
    service.label_link(WS, pid, created["id"], "  Three best ads, iOS  ")
    assert service.link_labels(WS, pid) == {created["id"]: "Three best ads, iOS"}
    service.label_link(WS, pid, created["id"], "Best ads on iPhone")
    assert service.link_labels(WS, pid) == {created["id"]: "Best ads on iPhone"}
    # The public link keeps its name and shape, so spend imported by name still matches.
    assert service.list_links(WS, pid) == [created | {"url": created["url"]}]


def test_an_empty_label_returns_to_the_link_name(service):
    pid = product(service)
    created = link(service, pid)
    service.label_link(WS, pid, created["id"], "Best ads")
    service.label_link(WS, pid, created["id"], " ")
    assert service.link_labels(WS, pid) == {}


def test_labels_stay_inside_one_product_and_are_bounded(service):
    pid, other = product(service), product(service, "beacon")
    created = link(service, pid)
    for workspace, product_id in ((WS, other), ("someone-else", pid)):
        with pytest.raises(ServiceError):
            service.label_link(workspace, product_id, created["id"], "Taken over")
    with pytest.raises(ServiceError):
        service.label_link(WS, pid, created["id"], "x" * 81)
    with pytest.raises(ServiceError):
        service.label_link(WS, pid, created["id"], "two\nlines")
    assert service.link_labels(WS, pid) == {} and service.link_labels(WS, other) == {}


def test_the_panel_reads_and_saves_labels_with_a_session_and_csrf(app_client):  # noqa: F811
    client, browser, provider = app_client
    accounts = browser.accounts
    owner = signed_login(client, provider)
    workspace = new_workspace(client, owner)["id"]
    inside = {"X-Fpmeasure-Workspace": workspace}
    pid = client.post(PREFIX + "/products", headers=headers(owner, **inside),
                      json={"slug": "orbit", "name": "Orbit", "android_package": "com.example.orbit"}).json()["id"]
    lid = client.post(f"{PREFIX}/products/{pid}/links", headers=headers(owner, **inside),
                      json={"name": "pl_top3", "channel": "meta", "country": "PL", "ad": "top3"}).json()["id"]
    path = f"{PREFIX}/products/{pid}/links/{lid}/label"

    saved = client.put(path, headers=headers(owner, **inside), json={"label": "Three best ads"})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"link_id": lid, "label": "Three best ads"}
    labels = client.get(f"{PREFIX}/products/{pid}/link-labels", headers=headers(owner, **inside))
    assert labels.json() == {lid: "Three best ads"}
    assert "no-store" in labels.headers["cache-control"]

    assert client.put(path, headers=headers(owner, **inside) | {"X-Fpmeasure-CSRF": "wrong"},
                      json={"label": "No"}).status_code == 403
    assert client.put(path, headers=headers(owner, **inside), json={"label": 7}).status_code == 400
    assert client.put(path, headers=headers(owner, **inside), json={"label": "x" * 81}).status_code == 400

    reader = signed_login(client, provider, "reader")
    reader_id = client.get(PREFIX + "/me", headers=headers(reader)).json()["account"]["id"]
    accounts.set_member(accounts.authenticate(owner["token"]), workspace, reader_id, "viewer")
    assert client.get(f"{PREFIX}/products/{pid}/link-labels", headers=headers(reader, **inside)).json() == {lid: "Three best ads"}
    assert client.put(path, headers=headers(reader, **inside), json={"label": "Mine"}).status_code == 403
    stranger = signed_login(client, provider, "stranger")
    assert client.get(f"{PREFIX}/products/{pid}/link-labels", headers=headers(stranger, **inside)).status_code == 403
