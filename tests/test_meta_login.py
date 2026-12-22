"""Connect with Facebook: one InstallTally app at Meta, no app or token on the customer's side."""

import base64
import io
import json
import sqlite3
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.connectors.meta import MetaError, exchange_code, list_ad_accounts
from fpmeasure.credential_keys import ProviderKeyRing
from fpmeasure.meta_connections import MetaConnections
from fpmeasure.meta_login import MetaLogin, MetaLoginConfig
from fpmeasure.service import Service, ServiceError

TOKEN = "EAAB" + "x" * 60
SECRET = "fixture-app-secret-0123456789abcdef"
ORIGIN = "https://app.example.test"
ACCOUNTS = [{"id": "1234567890", "name": "Orbit PL", "currency": "PLN"},
            {"id": "2234567890", "name": "Orbit US", "currency": "USD"}]


def ring():
    return ProviderKeyRing.from_config(
        {"active_key": "first", "keys": {"first": base64.urlsafe_b64encode(b"k" * 32).decode()}})


def config(**changes):
    return MetaLoginConfig(**(dict(app_id="1111111111", app_secret=SECRET, config_id="2222222222",
                                   app_origin=ORIGIN) | changes))


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "meta.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, viewer, stranger = [accounts._account_for_verified_identity("https://id.example.test", s)["id"]
                               for s in ("owner", "viewer", "stranger")]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    accounts.set_member(owner, ws, viewer, "viewer")
    other_ws = accounts.create_workspace(stranger, "Other")["id"]
    pid = service.create_product(ws, "orbit", "Orbit", android_package="com.example.orbit")["id"]
    other_pid = service.create_product(other_ws, "other", "Other", android_package="com.example.other")["id"]
    s = dict(service=service, accounts=accounts, owner=owner, viewer=viewer, stranger=stranger, ws=ws, pid=pid,
             other_ws=other_ws, other_pid=other_pid, now=1_797_300_000, exchanged=[], granted=list(ACCOUNTS))

    def exchange(settings, code):
        s["exchanged"].append(code)
        if code == "rejected":
            raise MetaError("invalid")
        return TOKEN

    s["connections"] = MetaConnections(accounts, ring(), clock=lambda: s["now"], check=lambda *_: "PLN",
                                       fetch=lambda *_: [])
    s["build"] = lambda **changes: MetaLogin(s["connections"], config(**changes), exchange=exchange,
                                             list_accounts=lambda token: s["granted"])
    s["login"] = s["build"]()
    return s


def start(s):
    url = s["login"].start(s["owner"], s["ws"], s["pid"])["url"]
    return url, parse_qs(urlsplit(url).query)["state"][0]


def arrive(s):
    """The customer came back from Meta with a code."""
    return s["login"].complete(s["owner"], state=start(s)[1], code="good")


def test_the_button_leads_to_metas_dialog_with_our_configuration_and_no_secret(state):
    url, value = start(state)
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "www.facebook.com", "/v27.0/dialog/oauth")
    assert {k: v[0] for k, v in parse_qs(parts.query).items()} == {
        "client_id": "1111111111", "config_id": "2222222222", "redirect_uri": ORIGIN + "/meta/callback",
        "response_type": "code", "override_default_response_type": "true", "state": value}
    assert SECRET not in url and SECRET not in repr(state["login"].config)
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT * FROM meta_login_requests").fetchall()
    assert len(raw) == 1 and value not in json.dumps([str(v) for v in raw[0]])


def test_the_owner_picks_an_account_and_the_connection_is_saved_without_showing_the_token(state):
    back = arrive(state)
    assert back["outcome"] == "choose" and (back["workspace"], back["product_id"]) == (state["ws"], state["pid"])
    args = (state["owner"], state["ws"], state["pid"], back["request_id"])
    assert state["login"].accounts(*args) == {"accounts": ACCOUNTS}
    raw = sqlite3.connect(state["service"].db_path).execute("SELECT * FROM meta_login_requests").fetchone()
    assert TOKEN.encode() not in b"".join(v if isinstance(v, bytes) else str(v).encode() for v in raw)
    saved = state["login"].choose(*args, ad_account_id="1234567890", expected_revision=0)
    assert saved["connected"] is True and saved["ad_account_id"] == "1234567890" and TOKEN not in json.dumps(saved)
    row = sqlite3.connect(state["service"].db_path)
    assert row.execute("SELECT count(*) FROM meta_login_requests").fetchone()[0] == 0
    with state["service"].db() as db:
        stored = state["connections"]._row(db, state["ws"], state["pid"])
    assert state["connections"]._open(stored) == TOKEN


def test_only_an_account_granted_in_the_dialog_can_be_chosen(state):
    request = arrive(state)["request_id"]
    with pytest.raises(ServiceError):
        state["login"].choose(state["owner"], state["ws"], state["pid"], request,
                              ad_account_id="9999999999", expected_revision=0)
    assert state["connections"].get(state["owner"], state["ws"], state["pid"])["connected"] is False


def test_a_state_works_once_for_the_account_that_started_and_only_in_time(state):
    _, value = start(state)
    with pytest.raises(ServiceError):
        state["login"].complete(state["stranger"], state=value, code="good")
    assert state["login"].complete(state["owner"], state=value, code="good")["outcome"] == "choose"
    with pytest.raises(ServiceError):
        state["login"].complete(state["owner"], state=value, code="good")
    _, late = start(state)
    state["now"] += MetaLogin.LIFETIME + 1
    with pytest.raises(ServiceError):
        state["login"].complete(state["owner"], state=late, code="good")
    for wrong in ("", "short", None, "x" * 43):
        with pytest.raises(ServiceError):
            state["login"].complete(state["owner"], state=wrong, code="good")
    assert state["exchanged"] == ["good"]


def test_cancelled_failed_and_empty_grants_return_to_the_app_without_storing_a_token(state):
    for code, granted, outcome in ((None, ACCOUNTS, "cancelled"), ("rejected", ACCOUNTS, "failed"), ("good", [], "no_accounts")):
        state["granted"] = granted
        back = state["login"].complete(state["owner"], state=start(state)[1], code=code)
        assert back == {"workspace": state["ws"], "product_id": state["pid"], "outcome": outcome, "request_id": None}
    assert sqlite3.connect(state["service"].db_path).execute(
        "SELECT count(*) FROM meta_login_requests").fetchone()[0] == 0


def test_viewers_and_other_workspaces_cannot_start_read_or_finish(state):
    request = arrive(state)["request_id"]
    for account, ws, pid in ((state["viewer"], state["ws"], state["pid"]),
                             (state["stranger"], state["ws"], state["pid"])):
        for action in (lambda a=account, w=ws, p=pid: state["login"].start(a, w, p),
                       lambda a=account, w=ws, p=pid: state["login"].accounts(a, w, p, request),
                       lambda a=account, w=ws, p=pid: state["login"].choose(a, w, p, request, ad_account_id="1234567890", expected_revision=0)):
            with pytest.raises(PermissionDenied):
                action()
    with pytest.raises(ServiceError):
        state["login"].accounts(state["stranger"], state["other_ws"], state["other_pid"], request)


def test_an_owner_who_lost_the_role_during_the_dialog_gets_nothing(state):
    _, value = start(state)
    state["accounts"].set_member(state["owner"], state["ws"], state["stranger"], "owner")
    state["accounts"].set_member(state["stranger"], state["ws"], state["owner"], "viewer")
    with pytest.raises(PermissionDenied):
        state["login"].complete(state["owner"], state=value, code="good")
    assert state["exchanged"] == []


def test_an_abandoned_choice_expires_and_the_import_run_erases_its_token(state):
    from datetime import date

    request = arrive(state)["request_id"]
    state["now"] += MetaLogin.LIFETIME + 1
    with pytest.raises(ServiceError):
        state["login"].accounts(state["owner"], state["ws"], state["pid"], request)
    state["connections"].sync_all(date(2026, 12, 16))
    assert sqlite3.connect(state["service"].db_path).execute(
        "SELECT count(*) FROM meta_login_requests").fetchone()[0] == 0


def test_the_button_can_be_limited_to_workspaces_until_meta_approves_the_app(state):
    login = state["build"](workspaces=(state["ws"],))
    assert login.available(state["ws"]) is True and login.available(state["other_ws"]) is False
    with pytest.raises(ServiceError):
        login.start(state["stranger"], state["other_ws"], state["other_pid"])
    assert state["build"]().available(state["other_ws"]) is True


@pytest.mark.parametrize("change", [{"app_id": "abc"}, {"app_secret": ""}, {"config_id": ""},
                                    {"app_origin": "http://app.example.test"}])
def test_configuration_is_validated_without_repeating_the_secret(change):
    with pytest.raises(ValueError) as error:
        config(**change)
    assert SECRET not in str(error.value)


def graph(pages, seen):
    def opener(request, timeout):
        seen.append((request.full_url, dict(request.header_items())))
        body = pages.pop(0)
        if isinstance(body, tuple):
            raise urllib.error.HTTPError(request.full_url, body[0], "error", {},
                                         io.BytesIO(json.dumps({"error": {"code": body[1]}}).encode()))
        return io.BytesIO(json.dumps(body).encode())
    return opener


def test_the_code_is_exchanged_with_the_same_redirect_address_and_errors_hide_the_secret():
    seen = []
    assert exchange_code(config(), "the-code", opener=graph([{"access_token": TOKEN, "token_type": "bearer"}], seen)) == TOKEN
    parts = urlsplit(seen[0][0])
    assert (parts.netloc, parts.path) == ("graph.facebook.com", "/v27.0/oauth/access_token")
    assert {k: v[0] for k, v in parse_qs(parts.query).items()} == {
        "client_id": "1111111111", "client_secret": SECRET, "redirect_uri": ORIGIN + "/meta/callback", "code": "the-code"}
    for answer in ((400, 100), {"access_token": "bad token"}, {}, []):
        with pytest.raises(MetaError) as error:
            exchange_code(config(), "the-code", opener=graph([answer], []))
        assert SECRET not in str(error.value) and error.value.__cause__ is None


def test_granted_accounts_are_listed_across_pages_with_the_token_only_in_the_header():
    seen = []
    pages = [
        {"data": [{"account_id": "2234567890", "name": "Orbit US", "currency": "USD", "id": "act_2234567890"}],
         "paging": {"next": "https://graph.facebook.com/v27.0/me/adaccounts?after=abc&access_token=" + TOKEN}},
        {"data": [{"account_id": "1234567890", "name": "Orbit PL", "currency": "PLN"},
                  {"account_id": "not-a-number", "name": "x", "currency": "PLN"}]},
    ]
    assert list_ad_accounts(TOKEN, opener=graph(pages, seen)) == ACCOUNTS
    assert all(TOKEN not in url and headers["Authorization"] == "Bearer " + TOKEN for url, headers in seen)


def test_http_routes_carry_the_whole_flow(state):
    from starlette.testclient import TestClient

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.oidc import OidcConfig, OidcLogin
    from fpmeasure.server import create_app

    key = "fixture-app-key-at-least-32-characters"
    browser = BrowserAPI(
        OidcLogin(state["accounts"], OidcConfig(issuer="https://id.example.test", client_id="fixture",
                                                client_secret="fixture", app_origin=ORIGIN)),
        key, meta_connections=state["connections"], meta_login=state["login"])
    sessions = {role: state["accounts"]._start_session(state[role]) for role in ("owner", "viewer")}

    def headers(role="owner"):
        return {"Authorization": "App " + key, "Origin": ORIGIN, "X-Fpmeasure-Session": sessions[role].token,
                "X-Fpmeasure-CSRF": sessions[role].csrf_token, "X-Fpmeasure-Workspace": state["ws"]}

    base = f"/internal/app/products/{state['pid']}/meta-connection"
    with TestClient(create_app(state["service"], {"fixture-legacy-key": state["ws"]}, browser=browser),
                    base_url=state["service"].public_url) as client:
        assert client.get(base, headers=headers()).json()["facebook_login"] is True
        assert client.post(base + "/login", headers=headers("viewer"), json={}).status_code == 403
        url = client.post(base + "/login", headers=headers(), json={}).json()["url"]
        value = parse_qs(urlsplit(url).query)["state"][0]
        body = {"state": value, "code": "good"}
        assert client.post("/internal/app/meta-login/complete", headers=headers("viewer"), json=body).status_code == 400
        assert client.post("/internal/app/meta-login/complete", headers=headers() | {"X-Fpmeasure-CSRF": "x"}, json=body).status_code == 403
        back = client.post("/internal/app/meta-login/complete", headers=headers(), json=body)
        assert back.status_code == 200 and TOKEN not in back.text
        path = base + "/login/" + back.json()["request_id"]
        assert client.get(path, headers=headers("viewer")).status_code == 403
        assert client.get(path, headers=headers()).json() == {"accounts": ACCOUNTS}
        saved = client.post(path, headers=headers(), json={"ad_account_id": "2234567890", "expected_revision": 0})
        assert saved.status_code == 200 and saved.json()["ad_account_id"] == "2234567890" and TOKEN not in saved.text
        assert client.get(path, headers=headers()).status_code == 400


def test_without_meta_app_settings_the_button_is_absent_and_tokens_still_work(state):
    from fpmeasure.server import meta_login_settings

    assert state["connections"].get(state["owner"], state["ws"], state["pid"]).get("facebook_login") in (None, False)
    full = {"META_LOGIN_APP_ID": "1111111111", "META_LOGIN_APP_SECRET": SECRET, "META_LOGIN_CONFIG_ID": "2222222222"}
    assert meta_login_settings({}) is None
    for missing in full:
        assert meta_login_settings({k: v for k, v in full.items() if k != missing}) is None
    assert meta_login_settings(full) == {"app_id": "1111111111", "app_secret": SECRET, "config_id": "2222222222", "workspaces": None}
    assert meta_login_settings(full | {"META_LOGIN_WORKSPACES": "ws_a, ws_b"})["workspaces"] == ["ws_a", "ws_b"]


def test_runtime_configuration_enables_the_button_and_bad_values_never_print_the_secret(tmp_path):
    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.play_connections import PlayConnectionConfig

    play = PlayConnectionConfig.from_config({"encryption": {
        "active_key": "first", "keys": {"first": base64.urlsafe_b64encode(b"k" * 32).decode()}}})
    base = {"issuer": "https://id.example.test", "client_id": "fixture", "client_secret": "fixture",
            "app_origin": ORIGIN, "application_key": "fixture-app-key-at-least-32-characters"}
    settings = {"app_id": "1111111111", "app_secret": SECRET, "config_id": "2222222222", "workspaces": ["ws_a"]}

    def build(name, **extra):
        return BrowserAPI.from_config(Service(tmp_path / name, "https://api.example.test"), base | extra, play_config=play)

    assert build("a.sqlite").meta_login is None
    login = build("b.sqlite", meta_login=settings).meta_login
    assert login.config.redirect_uri == ORIGIN + "/meta/callback" and login.available("ws_a") and not login.available("ws_b")
    with pytest.raises(ValueError) as error:
        build("c.sqlite", meta_login=settings | {"app_id": "wrong"})
    assert SECRET not in str(error.value)


def test_a_failed_login_leaves_a_diagnosable_log_line_without_the_code_or_token(state):
    lines = []
    login = MetaLogin(state["connections"], config(), log=lines.append,
                      exchange=lambda settings, code: TOKEN, list_accounts=lambda token: (_ for _ in ()).throw(MetaError("auth")))
    value = parse_qs(urlsplit(login.start(state["owner"], state["ws"], state["pid"])["url"]).query)["state"][0]
    assert login.complete(state["owner"], state=value, code="secret-code")["outcome"] == "failed"
    assert lines == [{"event": "meta_login", "status": "failed", "step": "accounts", "error": "auth"}]
