"""Continue with Google: the owner signs in, picks a property, and no service account is needed."""

import json
import sqlite3
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from test_google_analytics import PROPERTY, REPORT, SCOPE, campaign, info, opens, report  # noqa: F401
from test_google_play_download import TOKEN_URI, response
from test_play_connections import BUCKET, keys, private_key  # noqa: F401

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.analytics_connections import AnalyticsConnections
from fpmeasure.analytics_login import AnalyticsLogin, AnalyticsLoginConfig
from fpmeasure.connectors.google_analytics import AnalyticsError, GoogleAnalyticsReader, exchange_code
from fpmeasure.play_connections import PlayConnections
from fpmeasure.service import Service, ServiceError

CLIENT, SECRET = "1234567890-fixture.apps.googleusercontent.com", "GOCSPX-fixture-client-secret"
REFRESH = "1//fixture-refresh-token"
ORIGIN = "https://app.example.test"
SUMMARIES = "https://analyticsadmin.googleapis.com/v1beta/accountSummaries"
NOW = int(datetime(2026, 12, 16, 12, 0, tzinfo=UTC).timestamp())
OFFERED = [{"id": PROPERTY, "name": "Orbit", "account": "Orbit Studio"},
           {"id": "223456789", "name": "Website", "account": "Orbit Studio"}]


def config(**changes):
    return AnalyticsLoginConfig(**(dict(client_id=CLIENT, client_secret=SECRET, app_origin=ORIGIN) | changes))


def summaries(*properties, **more):
    return {"accountSummaries": [{"name": "accountSummaries/1", "account": "accounts/1", "displayName": "Orbit Studio",
                                  "propertySummaries": [{"property": "properties/" + i, "displayName": n,
                                                         "propertyType": "PROPERTY_TYPE_ORDINARY"} for i, n in properties]}]} | more


class Google:
    """Google's token endpoint, the list of properties and the report, over a synthetic transport."""

    def __init__(self):
        self.requests, self.rows = [], []
        self.token = (200, {"access_token": "fixture-access", "expires_in": 3600, "token_type": "Bearer"})
        self.grant = {"refresh_token": REFRESH, "scope": SCOPE}
        self.pages = [(200, summaries(("223456789", "Website"), (PROPERTY, "Orbit")))]
        self.report = None

    def handle(self, request):
        self.requests.append(request)
        address = str(request.url).split("?")[0]
        if address == TOKEN_URI:
            status, body = self.token
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"] and status == 200:
                body = body | self.grant
            return response(status, json_body=body)
        assert request.headers["authorization"] == "Bearer fixture-access"
        if address == SUMMARIES:
            status, body = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
            return response(status, json_body=body)
        assert address.endswith(":runReport")
        status, body = self.report or (200, report(self.rows))
        return response(status, json_body=body)

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "analytics.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, viewer, stranger = [accounts._account_for_verified_identity("https://id.example.test", s)["id"]
                               for s in ("owner", "viewer", "stranger")]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    accounts.set_member(owner, ws, viewer, "viewer")
    other_ws = accounts.create_workspace(stranger, "Other")["id"]
    pid = service.create_product(ws, "orbit", "Orbit", android_package="com.example.orbit")["id"]
    other_pid = service.create_product(other_ws, "other", "Other", android_package="com.example.other")["id"]
    google, clock, lines = Google(), [NOW], []
    play = PlayConnections(accounts, keys(), clock=lambda: clock[0])

    def build(**changes):
        connections = AnalyticsConnections(
            accounts, play.keys, play=play, clock=lambda: clock[0], login_config=config(**changes),
            reader_factory=lambda credential: GoogleAnalyticsReader(credential, transport=google.transport))
        return AnalyticsLogin(connections, log=lines.append,
                              exchange=lambda settings, code: exchange_code(settings, code, transport=google.transport))

    login = build()
    return dict(service=service, accounts=accounts, play=play, owner=owner, viewer=viewer, stranger=stranger, ws=ws, pid=pid,
                other_ws=other_ws, other_pid=other_pid, google=google, clock=clock, lines=lines, build=build, login=login,
                connections=login.connections)


def start(s):
    url = s["login"].start(s["owner"], s["ws"], s["pid"])["url"]
    return url, parse_qs(urlsplit(url).query)["state"][0]


def arrive(s):
    """The owner came back from Google with a code."""
    return s["login"].complete(s["owner"], state=start(s)[1], code="4/good")


def choose(s, property_id=PROPERTY, revision=0):
    return s["login"].choose(s["owner"], s["ws"], s["pid"], arrive(s)["request_id"],
                             property_id=property_id, expected_revision=revision)


def get(s):
    return s["connections"].get(s["owner"], s["ws"], s["pid"])


def stored(s, table):
    """Everything a copy of the database would show."""
    rows = sqlite3.connect(s["service"].db_path).execute("SELECT * FROM " + table).fetchall()  # noqa: S608
    return len(rows), b"".join(v if isinstance(v, bytes) else str(v).encode() for row in rows for v in row)


def test_the_button_asks_google_only_to_read_analytics_and_to_keep_working_without_the_owner(state):
    url, value = start(state)
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "accounts.google.com", "/o/oauth2/v2/auth")
    assert {k: v[0] for k, v in parse_qs(parts.query).items()} == {
        "client_id": CLIENT, "redirect_uri": ORIGIN + "/google-analytics/callback", "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "select_account consent", "state": value}
    assert SECRET not in url and SECRET not in repr(state["login"].config)
    rows, raw = stored(state, "analytics_login_requests")
    assert rows == 1 and value.encode() not in raw


def test_the_owner_picks_a_property_and_the_connection_never_shows_the_token(state):
    back = arrive(state)
    assert back == {"workspace": state["ws"], "product_id": state["pid"], "outcome": "choose", "request_id": back["request_id"]}
    args = (state["owner"], state["ws"], state["pid"], back["request_id"])
    assert state["login"].choices(*args) == {"properties": OFFERED}
    assert REFRESH.encode() not in stored(state, "analytics_login_requests")[1]
    saved = state["login"].choose(*args, property_id=PROPERTY, expected_revision=0)
    assert (saved["connected"], saved["property_id"], saved["reader"], saved["reader_email"]) == (True, PROPERTY, "google_login", None)
    assert REFRESH not in json.dumps(saved) and REFRESH.encode() not in stored(state, "analytics_connections")[1]
    assert stored(state, "analytics_login_requests")[0] == 0


def test_a_property_that_google_did_not_list_cannot_be_chosen(state):
    with pytest.raises(ServiceError, match="properties"):
        choose(state, "999999999")
    assert get(state)["connected"] is False


def test_the_daily_import_reads_with_the_sign_in_of_the_owner(state):
    link = campaign(state)
    choose(state)
    state["google"].requests.clear()
    state["google"].rows = [("20261215", link["campaign_token"], "30")]
    assert state["connections"].sync_all() == {"connections": 1, "rows": 1, "errors": 0}
    token, asked = state["google"].requests
    assert {k: v[0] for k, v in parse_qs(token.content.decode()).items()} == {
        "grant_type": "refresh_token", "client_id": CLIENT, "client_secret": SECRET, "refresh_token": REFRESH, "scope": SCOPE}
    assert str(asked.url) == REPORT
    assert (get(state)["last_status"], get(state)["first_opens"]) == ("ok", 30)


def test_access_removed_at_google_is_reported_and_keeps_the_numbers(state):
    link = campaign(state)
    choose(state)
    state["google"].rows = [("20261215", link["campaign_token"], "30")]
    state["connections"].sync_all()
    state["google"].token = (400, {"error": "invalid_grant", "error_description": "PRIVATE_CANARY"})
    assert state["connections"].sync_all()["errors"] == 1
    assert (get(state)["last_status"], get(state)["first_opens"]) == ("authentication", 30)


def test_a_server_without_the_button_settings_cannot_read_but_says_so(state):
    campaign(state)
    choose(state)
    without = AnalyticsConnections(state["accounts"], state["play"].keys, play=state["play"], clock=lambda: NOW)
    assert without.sync_all()["errors"] == 1
    assert get(state)["last_status"] == "credential_configuration"


def test_the_owner_can_move_between_a_service_account_and_the_button(state, info):  # noqa: F811
    args = (state["owner"], state["ws"], state["pid"])
    state["connections"].connect(*args, property_id=PROPERTY, credentials=info, expected_revision=0)
    assert choose(state, revision=1)["reader"] == "google_login"
    with pytest.raises(ServiceError, match="JSON key"):  # the sign-in is not a key that could be kept
        state["connections"].connect(*args, property_id=PROPERTY, credentials=None, expected_revision=2)
    state["play"].connect(*args, "play", BUCKET, info)
    assert get(state)["reader_email"] is None  # Google Play's account does not read this connection
    assert state["connections"].connect(*args, property_id=PROPERTY, credentials=None, expected_revision=2)["reader"] == "google_play"
    assert REFRESH.encode() not in stored(state, "analytics_connections")[1]


def test_a_sign_in_cannot_be_uploaded_as_a_key(state):
    pasted = {"type": "authorized_user", "client_id": CLIENT, "client_secret": SECRET, "refresh_token": REFRESH}
    with pytest.raises(ServiceError, match="service account"):
        state["connections"].connect(state["owner"], state["ws"], state["pid"], property_id=PROPERTY, credentials=pasted,
                                     expected_revision=0)


def test_disconnecting_deletes_the_sign_in(state):
    choose(state)
    state["connections"].disconnect(state["owner"], state["ws"], state["pid"], expected_revision=1)
    row = sqlite3.connect(state["service"].db_path).execute(
        "SELECT connected,key_id,nonce,ciphertext FROM analytics_connections").fetchone()
    assert row == (0, None, None, None)


@pytest.mark.parametrize("change, code, outcome, error", [
    ({}, None, "cancelled", None),
    ({"grant": {"refresh_token": REFRESH, "scope": "openid"}}, "4/x", "cancelled", ("exchange", "not_granted")),
    ({"grant": {"scope": SCOPE}}, "4/x", "failed", ("exchange", "invalid_response")),
    ({"token": (400, {"error": "PRIVATE_CANARY"})}, "4/x", "failed", ("exchange", "authentication")),
    ({"token": (503, {})}, "4/x", "failed", ("exchange", "provider_unavailable")),
    ({"pages": [(403, {"error": {"details": [{"reason": "SERVICE_DISABLED"}]}})]}, "4/x", "failed", ("properties", "api_disabled")),
    ({"pages": [(200, {})]}, "4/x", "no_properties", None),
])
def test_a_sign_in_that_ends_without_a_property_stores_nothing_and_can_be_diagnosed(state, change, code, outcome, error):
    for name, value in change.items():
        setattr(state["google"], name, value)
    back = state["login"].complete(state["owner"], state=start(state)[1], code=code)
    assert back == {"workspace": state["ws"], "product_id": state["pid"], "outcome": outcome, "request_id": None}
    assert stored(state, "analytics_login_requests")[0] == 0
    assert state["lines"] == ([{"event": "analytics_login", "status": "failed", "step": error[0], "error": error[1]}] if error else [])


def test_a_state_works_once_for_the_account_that_started_and_only_in_time(state):
    _, value = start(state)
    with pytest.raises(ServiceError):
        state["login"].complete(state["stranger"], state=value, code="4/good")
    assert state["login"].complete(state["owner"], state=value, code="4/good")["outcome"] == "choose"
    with pytest.raises(ServiceError):
        state["login"].complete(state["owner"], state=value, code="4/good")
    _, late = start(state)
    state["clock"][0] += AnalyticsLogin.LIFETIME + 1
    with pytest.raises(ServiceError, match="expired"):
        state["login"].complete(state["owner"], state=late, code="4/good")


def test_viewers_and_other_workspaces_cannot_start_read_or_finish(state):
    request = arrive(state)["request_id"]
    for account in (state["viewer"], state["stranger"]):
        for action in (lambda a=account: state["login"].start(a, state["ws"], state["pid"]),
                       lambda a=account: state["login"].choices(a, state["ws"], state["pid"], request),
                       lambda a=account: state["login"].choose(a, state["ws"], state["pid"], request,
                                                               property_id=PROPERTY, expected_revision=0)):
            with pytest.raises(PermissionDenied):
                action()
    with pytest.raises(ServiceError):
        state["login"].choices(state["stranger"], state["other_ws"], state["other_pid"], request)


def test_an_abandoned_choice_is_erased_by_the_import_run(state):
    arrive(state)
    state["clock"][0] += AnalyticsLogin.LIFETIME + 1
    state["connections"].sync_all()
    assert stored(state, "analytics_login_requests")[0] == 0


def test_the_button_can_be_limited_to_workspaces_until_google_verifies_the_app(state):
    login = state["build"](workspaces=(state["ws"],))
    assert login.available(state["ws"]) is True and login.available(state["other_ws"]) is False
    with pytest.raises(ServiceError, match="not available"):
        login.start(state["stranger"], state["other_ws"], state["other_pid"])


def test_a_refusal_after_the_choice_is_about_the_google_account_not_a_service_account(state):
    request = arrive(state)["request_id"]
    state["google"].report = (403, {"error": {"code": 403}})
    with pytest.raises(ServiceError) as error:
        state["login"].choose(state["owner"], state["ws"], state["pid"], request, property_id=PROPERTY, expected_revision=0)
    assert "Google account" in str(error.value) and "service account" not in str(error.value)


# --- Reading from Google ---------------------------------------------------


def person():
    return {"type": "authorized_user", "client_id": CLIENT, "client_secret": SECRET, "refresh_token": REFRESH}


def test_properties_are_listed_across_pages_sorted_by_account_and_name():
    google = Google()
    google.pages = [(200, summaries(("223456789", "Website"), nextPageToken="next")),
                    (200, summaries((PROPERTY, "Orbit"), ("not-a-number", "x")))]
    assert GoogleAnalyticsReader(person(), transport=google.transport).properties() == OFFERED
    pages = [parse_qs(urlsplit(str(r.url)).query) for r in google.requests[1:]]
    assert pages == [{"pageSize": ["200"]}, {"pageSize": ["200"], "pageToken": ["next"]}]


@pytest.mark.parametrize("body", [{"accountSummaries": "x"}, {"accountSummaries": [1]},
                                  {"accountSummaries": [{"propertySummaries": [{"property": 5}]}]}])
def test_an_unexpected_list_of_properties_is_refused(body):
    google = Google()
    google.pages = [(200, body)]
    with pytest.raises(AnalyticsError, match="invalid_response"):
        GoogleAnalyticsReader(person(), transport=google.transport).properties()


def test_the_code_is_exchanged_with_the_same_redirect_address_and_errors_hide_the_secret():
    google = Google()
    assert exchange_code(config(), "4/the-code", transport=google.transport) == REFRESH
    assert str(google.requests[0].url) == TOKEN_URI
    assert {k: v[0] for k, v in parse_qs(google.requests[0].content.decode()).items()} == {
        "grant_type": "authorization_code", "client_id": CLIENT, "client_secret": SECRET, "code": "4/the-code",
        "redirect_uri": ORIGIN + "/google-analytics/callback"}
    google.token = (401, {"error": "invalid_client", "error_description": SECRET})
    with pytest.raises(AnalyticsError) as error:
        exchange_code(config(), "4/the-code", transport=google.transport)
    assert SECRET not in str(error.value) and error.value.__cause__ is None


# --- Settings, upgrade and the private browser API -------------------------


@pytest.mark.parametrize("change", [{"client_id": "fixture"}, {"client_secret": ""}, {"app_origin": "http://app.example.test"}])
def test_configuration_is_validated_without_repeating_the_secret(change):
    with pytest.raises(ValueError) as error:
        config(**change)
    assert SECRET not in str(error.value)


def test_one_variable_turns_the_button_on_for_some_workspaces_or_all():
    from fpmeasure.server import analytics_login_settings

    assert analytics_login_settings({}) is None
    assert analytics_login_settings({"ANALYTICS_LOGIN_WORKSPACES": " , "}) is None
    assert analytics_login_settings({"ANALYTICS_LOGIN_WORKSPACES": "ws_a, ws_b"}) == {"workspaces": ["ws_a", "ws_b"]}
    assert analytics_login_settings({"ANALYTICS_LOGIN_WORKSPACES": "all"}) == {"workspaces": None}


def test_the_button_uses_the_google_client_of_the_sign_in(tmp_path):
    import base64

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.play_connections import PlayConnectionConfig

    play = PlayConnectionConfig.from_config({"encryption": {
        "active_key": "first", "keys": {"first": base64.urlsafe_b64encode(b"k" * 32).decode()}}})
    base = {"issuer": "https://accounts.google.com", "client_id": CLIENT, "client_secret": SECRET,
            "app_origin": ORIGIN, "application_key": "fixture-app-key-at-least-32-characters"}

    def build(name, **extra):
        return BrowserAPI.from_config(Service(tmp_path / name, "https://api.example.test"), base | extra, play_config=play)

    off = build("a.sqlite")
    assert off.analytics_login is None
    # Turning the button off must not stop the imports of people who have already used it.
    assert (off.analytics_connections.login_config.client_id, off.analytics_connections.login_config.client_secret) == (CLIENT, SECRET)
    assert build("d.sqlite", client_id="not-google").analytics_connections.login_config is None
    login = build("b.sqlite", analytics_login={"workspaces": ["ws_a"]}).analytics_login
    assert (login.config.client_id, login.config.client_secret) == (CLIENT, SECRET)
    assert login.available("ws_a") and not login.available("ws_b")
    with pytest.raises(ValueError) as error:
        build("c.sqlite", analytics_login={"workspaces": None}, client_id="not-google")
    assert SECRET not in str(error.value)


def test_the_import_run_deletes_the_sign_in_of_an_archived_app(state):
    choose(state)
    state["service"].archive_product(state["ws"], state["pid"])
    assert state["connections"].sync_all() == {"connections": 0, "rows": 0, "errors": 0}
    row = sqlite3.connect(state["service"].db_path).execute(
        "SELECT connected,key_id,nonce,ciphertext,revision FROM analytics_connections").fetchone()
    assert row == (0, None, None, None, 2)


def test_a_database_of_the_previous_release_keeps_its_connections(state, info):  # noqa: F811
    args = (state["owner"], state["ws"], state["pid"])
    state["connections"].connect(*args, property_id=PROPERTY, credentials=info, expected_revision=0)
    db = sqlite3.connect(state["service"].db_path)
    before = db.execute("SELECT * FROM analytics_connections").fetchall()
    sql = db.execute("SELECT sql FROM sqlite_master WHERE name='analytics_connections'").fetchone()[0]
    assert ",'google_login'" in sql
    db.executescript("ALTER TABLE analytics_connections RENAME TO now;" + sql.replace(",'google_login'", "")
                     + ";INSERT INTO analytics_connections SELECT * FROM now;DROP TABLE now;")
    db.close()
    state["login"] = state["build"]()
    state["connections"] = state["login"].connections
    assert sqlite3.connect(state["service"].db_path).execute("SELECT * FROM analytics_connections").fetchall() == before
    state["connections"].sync_all()
    assert get(state)["last_status"] == "ok"  # the uploaded key still opens
    assert choose(state, revision=1)["reader"] == "google_login"


def test_http_routes_carry_the_whole_flow(state):
    from starlette.testclient import TestClient

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.oidc import OidcConfig, OidcLogin
    from fpmeasure.server import create_app

    key = "fixture-app-key-at-least-32-characters"

    def browser(**parts):
        return BrowserAPI(
            OidcLogin(state["accounts"], OidcConfig(issuer="https://id.example.test", client_id="fixture",
                                                    client_secret="fixture", app_origin=ORIGIN)), key, **parts)

    sessions = {role: state["accounts"]._start_session(state[role]) for role in ("owner", "viewer")}

    def headers(role="owner"):
        return {"Authorization": "App " + key, "Origin": ORIGIN, "X-Fpmeasure-Session": sessions[role].token,
                "X-Fpmeasure-CSRF": sessions[role].csrf_token, "X-Fpmeasure-Workspace": state["ws"]}

    def client(**parts):
        return TestClient(create_app(state["service"], {"fixture-legacy-key": state["ws"]}, browser=browser(**parts)),
                          base_url=state["service"].public_url)

    base = f"/internal/app/products/{state['pid']}/analytics-connection"
    with client(analytics_connections=state["connections"]) as http:
        assert http.get(base, headers=headers()).json()["google_login"] is False
        assert http.post(base + "/login", headers=headers(), json={}).status_code == 404
    with client(analytics_connections=state["connections"], analytics_login=state["login"]) as http:
        assert http.get(base, headers=headers()).json()["google_login"] is True
        assert http.post(base + "/login", headers=headers("viewer"), json={}).status_code == 403
        url = http.post(base + "/login", headers=headers(), json={}).json()["url"]
        body = {"state": parse_qs(urlsplit(url).query)["state"][0], "code": "4/good"}
        done = "/internal/app/analytics-login/complete"
        assert http.post(done, headers=headers("viewer"), json=body).status_code == 400
        assert http.post(done, headers=headers() | {"X-Fpmeasure-CSRF": "x"}, json=body).status_code == 403
        back = http.post(done, headers=headers(), json=body)
        assert back.status_code == 200 and REFRESH not in back.text
        path = base + "/login/" + back.json()["request_id"]
        assert http.get(path, headers=headers("viewer")).status_code == 403
        assert http.get(path, headers=headers()).json() == {"properties": OFFERED}
        assert http.post(path, headers=headers(), json={"property_id": PROPERTY, "expected_revision": 0, "x": 1}).status_code == 400
        saved = http.post(path, headers=headers(), json={"property_id": PROPERTY, "expected_revision": 0})
        assert saved.status_code == 200 and saved.json()["reader"] == "google_login" and REFRESH not in saved.text
        assert http.get(path, headers=headers()).status_code == 400
