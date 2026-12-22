"""Campaign redirects must survive many people arriving through one proxy address.

The service runs with ``proxy_headers=False`` behind a hosting proxy, so clicks from
different people can share one peer address. A bucket sized for sign-in or install
abuse would turn paid clicks into 429 responses.
"""

import pytest
from starlette.testclient import TestClient

from fpmeasure.server import BoundaryMiddleware, create_app
from fpmeasure.service import Service

ORIGIN = "https://links.example.com"
ANDROID = {"user-agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8)"}


@pytest.fixture
def service(tmp_path):
    return Service(tmp_path / "service.sqlite", ORIGIN)


@pytest.fixture
def slug(service):
    product = service.create_product(
        "owner", "app", "App", android_package="com.example.app"
    )
    return service.create_link("owner", product["id"], "H1", "meta", "PL", "h1")["slug"]


@pytest.fixture(autouse=True)
def frozen_minute(monkeypatch):
    # Keep every request inside one limiter window, however slow the run is.
    monkeypatch.setattr("fpmeasure.server.time.monotonic", lambda: 600.0)


def client_for(service):
    app = create_app(service, {"synthetic-test-token": "owner"})
    return TestClient(app, base_url=ORIGIN, follow_redirects=False)


def click(client, slug):
    return client.get(f"/r/{slug}", headers=ANDROID)


def bad_install(client):
    return client.post("/v1/installs", json={})


def test_many_clicks_behind_one_peer_all_redirect(service, slug):
    with client_for(service) as client:
        statuses = [click(client, slug).status_code for _ in range(200)]
    assert statuses == [302] * 200


def test_clicks_do_not_consume_the_install_limit(service, slug):
    with client_for(service) as client:
        for _ in range(100):
            click(client, slug)
        assert bad_install(client).status_code == 400


def test_exhausted_install_limit_does_not_block_clicks(service, slug):
    with client_for(service) as client:
        statuses = [bad_install(client).status_code for _ in range(61)]
        assert statuses == [400] * 60 + [429]
        assert click(client, slug).status_code == 302


def test_redirects_stay_bounded(service, slug):
    inner = create_app(service, {"synthetic-test-token": "owner"})
    limited = BoundaryMiddleware(
        inner, {"synthetic-test-token": "owner"}, redirect_limit=5
    )
    with TestClient(inner, base_url=ORIGIN):
        client = TestClient(limited, base_url=ORIGIN, follow_redirects=False)
        statuses = [click(client, slug).status_code for _ in range(6)]
        blocked = click(client, slug)
    assert statuses == [302] * 5 + [429]
    assert blocked.headers["retry-after"] == "60"


def test_desktop_link_page_offers_both_stores_and_credits_installtally(service, slug):
    # Desktop visitors choose a store; the page carries a small credit link back
    # to InstallTally (owner decision 2026-12-01) and records nothing about them.
    response = client_for(service).get(f"/r/{slug}", headers={"user-agent": "Mozilla/5.0 (Macintosh)"})
    assert response.status_code == 200
    body = response.text
    assert f'href="/r/{slug}?platform=android"' in body and f'href="/r/{slug}?platform=ios"' in body
    assert '<a href="https://installtally.com/">Free campaign links by InstallTally</a>' in body
