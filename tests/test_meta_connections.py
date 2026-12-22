"""Owner-managed Meta Ads connection per app and its daily spend import.

The access token is encrypted at rest, never returned, and used only to read
spend. Spend is attached to a campaign link by the link the ad points to, and
to a platform by the ad set's operating-system targeting.
"""

import base64
import io
import json
import sqlite3
import urllib.error
import urllib.parse
from datetime import date

import pytest

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.connectors.meta import MetaError, check_account, fetch_link_spend
from fpmeasure.credential_keys import ProviderKeyRing
from fpmeasure.meta_connections import MetaConnections, MetaSpendRuntime
from fpmeasure.service import Service, ServiceError

TOKEN = "EAAB" + "x" * 60


def ring():
    return ProviderKeyRing.from_config(
        {"active_key": "first", "keys": {"first": base64.urlsafe_b64encode(b"k" * 32).decode()}})


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "meta.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, viewer = [accounts._account_for_verified_identity("https://id.example.test", s)["id"]
                     for s in ("owner", "viewer")]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    accounts.set_member(owner, ws, viewer, "viewer")
    pid = service.create_product(ws, "orbit", "Orbit", android_package="com.example.orbit")["id"]
    checks, fetched = [], {}

    def check(ad_account_id, token):
        checks.append((ad_account_id, token))
        if token.endswith("bad"):
            raise MetaError("auth")
        return "PLN"

    def fetch(ad_account_id, token, since, until):
        fetched["args"] = (ad_account_id, token, since, until)
        if "error" in fetched:
            raise fetched["error"]
        return fetched.get("rows", [])

    connections = MetaConnections(accounts, ring(), clock=lambda: 1_797_300_000, check=check, fetch=fetch)
    return dict(service=service, connections=connections, owner=owner, viewer=viewer, ws=ws, pid=pid,
                checks=checks, fetched=fetched)


def connect(s, **changes):
    args = dict(ad_account_id="1234567890", access_token=TOKEN, expected_revision=0) | changes
    return s["connections"].connect(s["owner"], s["ws"], s["pid"], **args)


def test_owner_connects_and_the_token_is_encrypted_and_never_returned(state):
    public = connect(state)
    assert public == {"connected": True, "ad_account_id": "1234567890", "revision": 1,
                      "currency": "PLN", "last_sync_at": None, "last_status": None, "last_rows": None}
    assert state["checks"] == [("1234567890", TOKEN)]
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT * FROM meta_ad_connections").fetchone()
    assert TOKEN.encode() not in b"".join(v if isinstance(v, bytes) else str(v).encode() for v in raw)
    assert TOKEN not in json.dumps(state["connections"].get(state["owner"], state["ws"], state["pid"]))


def test_only_the_owner_manages_the_connection_and_stale_forms_are_rejected(state):
    with pytest.raises(PermissionDenied):
        state["connections"].connect(state["viewer"], state["ws"], state["pid"],
                                     ad_account_id="1234567890", access_token=TOKEN, expected_revision=0)
    connect(state)
    with pytest.raises(PermissionDenied):
        state["connections"].get(state["viewer"], state["ws"], state["pid"])
    with pytest.raises(ServiceError):
        connect(state)  # expected_revision 0 is stale now
    assert connect(state, expected_revision=1)["revision"] == 2


@pytest.mark.parametrize("change", [
    {"ad_account_id": "act_1234567890"}, {"ad_account_id": "12"}, {"access_token": "short"},
    {"access_token": "with space " + "x" * 40}, {"access_token": TOKEN + "bad"},
])
def test_invalid_account_or_rejected_token_stores_nothing(state, change):
    with pytest.raises(ServiceError) as error:
        connect(state, **change)
    assert TOKEN not in str(error.value)
    assert state["connections"].get(state["owner"], state["ws"], state["pid"])["connected"] is False


def test_disconnect_erases_the_token_and_stops_imports(state):
    connect(state)
    public = state["connections"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
    assert public["connected"] is False and public["revision"] == 2
    raw = sqlite3.connect(state["service"].db_path).execute(
        "SELECT ciphertext, nonce FROM meta_ad_connections").fetchone()
    assert raw == (None, None)
    assert state["connections"].sync_all(date(2026, 12, 16)) == {"connections": 0, "rows": 0, "errors": 0}


def test_daily_sync_attaches_spend_to_links_by_destination_and_platform(state):
    service, ws, pid = state["service"], state["ws"], state["pid"]
    android = service.create_link(ws, pid, "pl_android_top3", "meta", "PL", "top3")
    ios = service.create_link(ws, pid, "pl_ios_top3", "meta", "PL", "top3")
    connect(state)
    state["fetched"]["rows"] = [
        {"day": "2026-12-15", "ad_id": "111", "spend": 40.5, "clicks": 120, "platform": "android",
         "link_url": android["url"], "currency": "PLN"},
        {"day": "2026-12-15", "ad_id": "112", "spend": 20.0, "clicks": 50, "platform": "android",
         "link_url": android["url"] + "?utm=x", "currency": "PLN"},
        {"day": "2026-12-15", "ad_id": "211", "spend": 33.0, "clicks": 60, "platform": "ios",
         "link_url": ios["url"], "currency": "PLN"},
        {"day": "2026-12-15", "ad_id": "999", "spend": 5.0, "clicks": 9, "platform": "android",
         "link_url": "https://example.app.link/old", "currency": "PLN"},
    ]
    result = state["connections"].sync_all(date(2026, 12, 16))
    assert result == {"connections": 1, "rows": 3, "errors": 0}
    assert state["fetched"]["args"] == ("1234567890", TOKEN, date(2026, 12, 9), date(2026, 12, 16))
    rows = service.report(ws, pid)["spend_rows"]
    assert sorted((r["campaign"], r["ad"], r["platform"], r["spend"], r["source"]) for r in rows) == sorted([
        (android["campaign_token"], "111", "android", 40.5, "meta_ads"),
        (android["campaign_token"], "112", "android", 20.0, "meta_ads"),
        (ios["campaign_token"], "211", "ios", 33.0, "meta_ads"),
    ])
    state["connections"].sync_all(date(2026, 12, 16))  # a second run replaces, never doubles
    assert len(service.report(ws, pid)["spend_rows"]) == 3
    public = state["connections"].get(state["owner"], ws, pid)
    assert (public["last_status"], public["last_rows"], public["last_sync_at"]) == ("ok", 3, 1_797_300_000)


def test_a_failing_account_is_recorded_and_does_not_stop_the_others(state):
    connect(state)
    state["fetched"]["error"] = MetaError("auth")
    assert state["connections"].sync_all(date(2026, 12, 16)) == {"connections": 1, "rows": 0, "errors": 1}
    assert state["connections"].get(state["owner"], state["ws"], state["pid"])["last_status"] == "auth"
    lines = []
    line = MetaSpendRuntime(state["connections"], 3600, log=lines.append).step()
    assert line == {"event": "meta_spend", "status": "ok", "connections": 1, "rows": 0, "errors": 1}


def graph(pages, seen):
    def opener(request, timeout):
        seen.append((request.full_url, dict(request.header_items())))
        body = pages.pop(0)
        if isinstance(body, tuple):
            status, code = body
            raise urllib.error.HTTPError(request.full_url, status, "error", {},
                                         io.BytesIO(json.dumps({"error": {"code": code}}).encode()))
        return io.BytesIO(json.dumps(body).encode())
    return opener


def test_graph_reader_sends_the_token_only_in_a_header_and_maps_link_and_platform():
    seen = []
    pages = [
        {"currency": "PLN", "id": "act_1234567"},
        {"data": [{"ad_id": "111", "spend": "40.50", "inline_link_clicks": "120", "date_start": "2026-12-15"},
                  {"ad_id": "211", "spend": "33", "date_start": "2026-12-15"}],
         "paging": {"next": "https://graph.facebook.com/v27.0/act_1234567/insights?after=abc"}},
        {"data": []},
        {"data": [{"id": "111", "creative": {"asset_feed_spec": {"link_urls": [
                      {"website_url": "https://api.example.test/r/aaa"}]}},
                   "adset": {"targeting": {"user_os": ["Android"]}}}],
         "paging": {"next": "https://graph.facebook.com/v27.0/act_1234567/ads?after=def"}},
        {"data": [{"id": "211", "creative": {"object_story_spec": {"link_data": {"link": "https://api.example.test/r/bbb"}}},
                   "adset": {"targeting": {"user_os": ["iOS"]}}}]},
    ]
    rows = fetch_link_spend("1234567", TOKEN, date(2026, 12, 9), date(2026, 12, 16), opener=graph(pages, seen))
    assert rows == [
        {"day": "2026-12-15", "ad_id": "111", "spend": 40.5, "clicks": 120, "platform": "android",
         "link_url": "https://api.example.test/r/aaa", "currency": "PLN"},
        {"day": "2026-12-15", "ad_id": "211", "spend": 33.0, "clicks": 0, "platform": "ios",
         "link_url": "https://api.example.test/r/bbb", "currency": "PLN"},
    ]
    assert all(TOKEN not in url for url, _ in seen)
    assert all(headers.get("Authorization") == "Bearer " + TOKEN for _, headers in seen)
    assert all(url.startswith("https://graph.facebook.com/") for url, _ in seen)


def test_graph_errors_are_classified_without_leaking_the_token():
    with pytest.raises(MetaError) as error:
        check_account("1234567", TOKEN, opener=graph([(400, 190)], []))
    assert error.value.code == "auth" and TOKEN not in str(error.value)
    with pytest.raises(MetaError) as error:
        fetch_link_spend("1234567", TOKEN, date(2026, 12, 9), date(2026, 12, 16), opener=graph([
            {"currency": "PLN"}, {"data": [], "paging": {"next": "https://evil.example/steal"}}], []))
    assert error.value.code == "invalid"


def test_http_routes_are_owner_only_and_never_return_the_token(state):
    from starlette.testclient import TestClient

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.oidc import OidcConfig, OidcLogin
    from fpmeasure.server import create_app

    accounts, key, origin = state["connections"].accounts, "fixture-app-key-at-least-32-characters", "https://app.example.test"
    browser = BrowserAPI(
        OidcLogin(accounts, OidcConfig(issuer="https://id.example.test", client_id="fixture",
                                       client_secret="fixture", app_origin=origin)),
        key, meta_connections=state["connections"])
    sessions = {role: accounts._start_session(state[role]) for role in ("owner", "viewer")}

    def headers(role="owner"):
        return {"Authorization": "App " + key, "Origin": origin, "X-Fpmeasure-Session": sessions[role].token,
                "X-Fpmeasure-CSRF": sessions[role].csrf_token, "X-Fpmeasure-Workspace": state["ws"]}

    path = f"/internal/app/products/{state['pid']}/meta-connection"
    body = {"ad_account_id": "1234567890", "access_token": TOKEN, "expected_revision": 0,
            "acknowledge_read_access": True}
    with TestClient(create_app(state["service"], {"fixture-legacy-key": state["ws"]}, browser=browser), base_url=state["service"].public_url) as client:
        assert client.get("/internal/app/me", headers=headers()).json()["capabilities"]["meta_ads_connections"] is True
        assert client.get(path, headers=headers()).json()["connected"] is False
        assert client.put(path, headers=headers("viewer"), json=body).status_code == 403
        assert client.put(path, headers=headers(), json=body | {"acknowledge_read_access": False}).status_code == 400
        saved = client.put(path, headers=headers(), json=body)
        assert saved.status_code == 201 and saved.json()["connected"] is True and TOKEN not in saved.text
        assert TOKEN not in client.get(path, headers=headers()).text
        rejected = client.put(path, headers=headers(), json=body | {"access_token": TOKEN + "bad", "expected_revision": 1})
        assert rejected.status_code == 400 and TOKEN not in rejected.text
        gone = client.request("DELETE", path, headers=headers(), json={"expected_revision": 1})
        assert gone.status_code == 200 and gone.json()["connected"] is False


@pytest.mark.parametrize("status, code, expected", [
    (400, 190, "auth"), (403, 200, "auth"), (400, 10, "auth"), (401, None, "auth"),
    (400, 17, "rate_limited"), (403, 4, "rate_limited"), (400, 80004, "rate_limited"),
    (400, 100, "invalid"), (500, 1, "transport"),
])
def test_a_rate_limit_or_bad_request_is_not_reported_as_a_rejected_token(status, code, expected):
    with pytest.raises(MetaError) as error:
        check_account("1234567", TOKEN, opener=graph([(status, code)], []))
    assert error.value.code == expected


def test_the_default_client_never_follows_a_redirect_with_the_token():
    import http.server
    import threading

    from fpmeasure.connectors import meta

    received = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.path, self.headers.get("Authorization")))
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        request = meta.urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/start", headers={"Authorization": "Bearer " + TOKEN})
        with pytest.raises(urllib.error.HTTPError):
            meta._open(request, timeout=5)
    finally:
        server.shutdown()
        server.server_close()
    assert [path for path, _ in received] == ["/start"]


def test_ad_links_are_read_the_way_meta_still_accepts_and_archived_ads_keep_theirs():
    """Meta rejects the `ids` parameter since v26, and leaves archived ads out unless their status is requested."""
    ad = {"id": "111", "creative": {"link_url": "https://api.example.test/r/aaa"},
          "adset": {"targeting": {"user_os": ["Android"]}}}

    def meta(request, timeout):
        parts = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(parts.query))
        if "ids" in query:
            raise urllib.error.HTTPError(request.full_url, 400, "error", {},
                                         io.BytesIO(json.dumps({"error": {"code": 100}}).encode()))
        if parts.path.endswith("/insights"):
            body = {"data": [{"ad_id": "111", "spend": "5", "date_start": "2026-12-15"}]}
        elif parts.path.endswith("/act_1234567/ads"):
            wanted = {f["field"]: f["value"] for f in json.loads(query["filtering"])}
            body = {"data": [ad] if wanted["id"] == ["111"] and "ARCHIVED" in wanted.get("effective_status", []) else []}
        else:
            body = {"currency": "PLN"}
        return io.BytesIO(json.dumps(body).encode())

    rows = fetch_link_spend("1234567", TOKEN, date(2026, 12, 9), date(2026, 12, 16), opener=meta)
    assert [(r["ad_id"], r["link_url"], r["platform"]) for r in rows] == [
        ("111", "https://api.example.test/r/aaa", "android")]


def test_a_token_in_a_paging_link_is_removed_and_video_ads_are_matched():
    seen = []
    pages = [
        {"currency": "PLN"},
        {"data": [{"ad_id": "311", "spend": "12", "inline_link_clicks": "7", "date_start": "2026-12-15"}],
         "paging": {"next": "https://graph.facebook.com/v27.0/act_1234567/insights?access_token=" + TOKEN + "&after=abc"}},
        {"data": []},
        {"data": [{"id": "311", "creative": {"object_story_spec": {"video_data": {
            "call_to_action": {"value": {"link": "https://api.example.test/r/ccc"}}}}},
            "adset": {"targeting": {"user_os": ["iOS_ver_17.0_and_above"]}}}]},
    ]
    rows = fetch_link_spend("1234567", TOKEN, date(2026, 12, 9), date(2026, 12, 16), opener=graph(pages, seen))
    assert [(r["link_url"], r["platform"]) for r in rows] == [("https://api.example.test/r/ccc", "ios")]
    assert all(TOKEN not in url for url, _ in seen) and "after=abc" in seen[2][0]


def test_an_ad_set_for_both_systems_leaves_the_platform_unset(state):
    service, ws, pid = state["service"], state["ws"], state["pid"]
    link = service.create_link(ws, pid, "both", "meta", "PL", "top3")
    connect(state)
    state["fetched"]["rows"] = [{"day": "2026-12-15", "ad_id": "1", "spend": 10.0, "clicks": 1, "platform": "",
                                 "link_url": link["url"], "currency": "PLN"}]
    state["connections"].sync_all(date(2026, 12, 16))
    economics = service.report(ws, pid)["link_results"][0]["economics"]
    assert economics["unassigned_spend"] == [{"currency": "PLN", "spend": 10.0}]


def test_saving_a_connection_wakes_the_import_instead_of_waiting_for_the_next_run(state):
    import time

    lines = []
    runtime = MetaSpendRuntime(state["connections"], 3600, log=lines.append)
    runtime.start()
    try:
        for _ in range(100):
            if lines:
                break
            time.sleep(0.02)
        assert [line["connections"] for line in lines] == [0]
        connect(state)
        for _ in range(100):
            if len(lines) > 1:
                break
            time.sleep(0.02)
        assert [line["connections"] for line in lines] == [0, 1]
    finally:
        assert runtime.stop() is True


def test_two_apps_can_share_one_ad_account_and_each_imports_only_its_own_ads(state):
    service, ws, first = state["service"], state["ws"], state["pid"]
    second = service.create_product(ws, "orbit-two", "Orbit Two", android_package="com.example.two")["id"]
    links = {pid: service.create_link(ws, pid, "pl_android", "meta", "PL", "a") for pid in (first, second)}
    for pid in (first, second):
        state["connections"].connect(state["owner"], ws, pid, ad_account_id="1234567890", access_token=TOKEN,
                                     expected_revision=0)
    state["fetched"]["rows"] = [
        {"day": "2026-12-15", "ad_id": str(100 + n), "spend": 10.0 + n, "clicks": 1, "platform": "android",
         "link_url": links[pid]["url"], "currency": "PLN"} for n, pid in enumerate((first, second))]
    assert state["connections"].sync_all(date(2026, 12, 16)) == {"connections": 2, "rows": 2, "errors": 0}
    assert [[r["ad"] for r in service.report(ws, pid)["spend_rows"]] for pid in (first, second)] == [["100"], ["101"]]
