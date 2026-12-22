"""Real signed login and private consent HTTP boundary; no browser simulation."""

import secrets
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from starlette.testclient import TestClient
from test_account_api import (
    APP_KEY,
    APP_ORIGIN,
    PREFIX,
    headers,
    new_workspace,
    signed_login,
)
from test_oauth import CALLBACK, CHALLENGE, CLIENTS, VERIFIER
from test_oidc import Provider

from fpmeasure.accounts import Accounts
from fpmeasure.browser_api import BrowserAPI
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.server import create_app
from fpmeasure.service import Service


@pytest.fixture(params=[True, False], ids=["legacy-and-oauth", "oauth-only"])
def flow(tmp_path, request):
    service = Service(tmp_path / "consent.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    provider = Provider()
    login = OidcLogin(
        accounts,
        OidcConfig(
            issuer=provider.issuer,
            client_id="fixture-client",
            client_secret="fixture-secret",
            app_origin=APP_ORIGIN,
        ),
        transport=httpx2.MockTransport(provider.request),
    )
    oauth = OAuthServer(
        OAuthGrants(accounts, service.public_url + "/mcp"), APP_ORIGIN, CLIENTS
    )
    browser = BrowserAPI(login, APP_KEY, oauth=oauth)
    with TestClient(
        create_app(
            service,
            {"legacy-secret": "legacy"} if request.param else {},
            browser=browser,
        ),
        base_url=service.public_url,
    ) as client:
        owner = signed_login(client, provider, "owner")
        other = signed_login(client, provider, "other")
        workspace = new_workspace(client, owner)
        yield dict(
            client=client,
            oauth=oauth,
            browser=browser,
            owner=owner,
            other=other,
            ws=workspace,
            accounts=accounts,
        )


def begin(flow, scopes=(READ,)):
    response = flow["client"].get(
        "/authorize",
        params=dict(
            client_id="codex-fixture",
            redirect_uri=CALLBACK,
            response_type="code",
            code_challenge=CHALLENGE,
            code_challenge_method="S256",
            resource=flow["oauth"].grants.resource,
            scope=" ".join(scopes),
            state="client-state",
        ),
        follow_redirects=False,
    )
    assert response.status_code == 302, response.text
    return dict(
        request=parse_qs(urlsplit(response.headers["location"]).query)["request"][0],
        binding=secrets.token_urlsafe(32),
    )


def post(flow, path, session, data):
    return flow["client"].post(
        PREFIX + "/oauth/" + path, headers=headers(session), json=data
    )


def approve(flow, session=None, scopes=(READ,)):
    session = session or flow["owner"]
    pending = begin(flow, scopes)
    assert post(flow, "start", None, pending).status_code == 200
    assert post(flow, "consent", session, pending).status_code == 200
    result = post(
        flow,
        "approve",
        session,
        pending | dict(workspace_id=flow["ws"]["id"], scopes=list(scopes)),
    )
    assert result.status_code == 200, result.text
    code = parse_qs(urlsplit(result.json()["url"]).query)["code"][0]
    response = flow["client"].post(
        "/token",
        data=dict(
            grant_type="authorization_code",
            client_id="codex-fixture",
            redirect_uri=CALLBACK,
            code=code,
            code_verifier=VERIFIER,
            resource=flow["oauth"].grants.resource,
        ),
    )
    assert response.status_code == 200, response.text
    return response.json()


def grants(flow, session=None):
    return flow["client"].get(
        PREFIX + "/oauth/grants", headers=headers(session or flow["owner"])
    )


def test_verified_consent_token_and_own_grant_revocation(flow):
    tokens = approve(flow)
    listed = grants(flow)
    assert listed.status_code == 200
    assert listed.headers["cache-control"] == "no-store"
    grant = listed.json()[0]
    assert grant["client_name"] == "codex-fixture"
    assert grant["workspace_name"] == "Orbit Notes"
    assert grant["status"] == "active" and grant["effective_scopes"] == [READ]
    assert (
        tokens["access_token"] not in listed.text
        and tokens["refresh_token"] not in listed.text
    )
    assert grants(flow, flow["other"]).json() == []
    assert (
        post(flow, f"grants/{grant['id']}/revoke", flow["other"], {}).status_code == 403
    )
    assert flow["oauth"].grants.load_access(tokens["access_token"]) is not None
    assert (
        post(flow, f"grants/{grant['id']}/revoke", flow["owner"], {}).status_code == 200
    )
    assert flow["oauth"].grants.load_access(tokens["access_token"]) is None
    assert grants(flow).json()[0]["status"] == "revoked"
    assert grants(flow).json()[0]["effective_scopes"] == []
    assert grants(flow).json()[0]["workspace_name"] == "Orbit Notes"


@pytest.mark.parametrize(
    "changed,expected",
    [
        ({"Authorization": "App wrong"}, 401),
        ({"X-Fpmeasure-Session": ""}, 401),
        ({"X-Fpmeasure-CSRF": ""}, 403),
        ({"X-Fpmeasure-CSRF": "wrong"}, 403),
        ({"Origin": "https://other.example"}, 403),
    ],
)
def test_all_consent_mutations_require_private_session_and_csrf(
    flow, changed, expected
):
    pending = begin(flow)
    for path, data in [
        ("consent", pending),
        ("approve", pending | dict(workspace_id=flow["ws"]["id"], scopes=[READ])),
        ("deny", pending),
        ("grants/unknown/revoke", {}),
    ]:
        result = flow["client"].post(
            PREFIX + "/oauth/" + path,
            headers=headers(flow["owner"], **changed),
            json=data,
        )
        assert result.status_code == expected, (path, result.text)


def test_prelogin_start_only_binds_browser_and_cannot_switch_account(flow):
    pending = begin(flow)
    result = post(flow, "start", None, pending)
    assert result.status_code == 200
    assert result.json()["redirect_uri"] == CALLBACK
    assert grants(flow).json() == []
    assert (
        post(
            flow, "start", None, pending | {"binding": secrets.token_urlsafe(32)}
        ).status_code
        == 400
    )
    assert (
        post(
            flow,
            "consent",
            flow["other"],
            pending | {"binding": secrets.token_urlsafe(32)},
        ).status_code
        == 400
    )
    assert post(flow, "consent", flow["owner"], pending).status_code == 200
    assert post(flow, "consent", flow["other"], pending).status_code == 400
    assert post(flow, "deny", flow["other"], pending).status_code == 400
    assert (
        post(
            flow,
            "approve",
            flow["owner"],
            pending | dict(workspace_id="foreign", scopes=[READ]),
        ).status_code
        == 400
    )
    result = post(flow, "deny", flow["owner"], pending)
    assert result.status_code == 200
    assert parse_qs(urlsplit(result.json()["url"]).query)["error"] == ["access_denied"]
    assert post(flow, "deny", flow["owner"], pending).status_code == 400


def test_browser_binding_is_required_before_approval_and_account_cannot_be_supplied(
    flow,
):
    pending = begin(flow)
    data = pending | dict(workspace_id=flow["ws"]["id"], scopes=[READ])
    assert post(flow, "approve", flow["owner"], data).status_code == 400
    assert post(flow, "consent", flow["owner"], pending).status_code == 200
    assert (
        post(
            flow, "approve", flow["owner"], data | {"account_id": "injected"}
        ).status_code
        == 400
    )
    assert (
        post(
            flow, "approve", flow["owner"], data | {"scopes": [READ, WRITE]}
        ).status_code
        == 400
    )
    assert post(flow, "approve", flow["owner"], data).status_code == 200


def test_grant_display_distinguishes_consented_and_effective_access(flow):
    tokens = approve(flow, scopes=(READ, WRITE))
    resource = flow["oauth"].grants.resource
    response = flow["client"].post(
        "/token",
        data=dict(
            client_id="codex-fixture",
            grant_type="refresh_token",
            refresh_token=tokens["refresh_token"],
            resource=resource,
            scope=READ,
        ),
    )
    assert response.status_code == 200
    grant = grants(flow).json()[0]
    assert grant["scopes"] == [READ, WRITE]
    assert grant["effective_scopes"] == [READ]
    owner = (
        flow["client"]
        .get(PREFIX + "/me", headers=headers(flow["owner"]))
        .json()["account"]["id"]
    )
    other = (
        flow["client"]
        .get(PREFIX + "/me", headers=headers(flow["other"]))
        .json()["account"]["id"]
    )
    flow["accounts"].set_member(owner, flow["ws"]["id"], other, "owner")
    flow["accounts"].remove_member(other, flow["ws"]["id"], owner)
    grant = grants(flow).json()[0]
    assert grant["status"] == "revoked" and grant["effective_scopes"] == []
    assert grant["workspace_name"] is None


def test_oauth_start_requires_app_key_origin_and_head_never_approves(flow):
    pending = begin(flow)
    for supplied, expected in [({}, 401), ({"Authorization": "App " + APP_KEY}, 403)]:
        assert (
            flow["client"]
            .post(PREFIX + "/oauth/start", headers=supplied, json=pending)
            .status_code
            == expected
        )
    assert post(flow, "consent", flow["owner"], pending).status_code == 200
    for path in ["start", "consent", "approve", "deny", "grants/unknown/revoke"]:
        assert flow["client"].head(
            PREFIX + "/oauth/" + path, headers=headers(flow["owner"])
        ).status_code in (404, 405)
    assert grants(flow).json() == []


def test_oauth_browser_configuration_cannot_use_another_account_store_or_origin(flow):
    login = flow["browser"].login
    wrong_origin = OAuthServer(
        flow["oauth"].grants, "https://wrong.example.test", CLIENTS
    )
    with pytest.raises(ValueError):
        BrowserAPI(login, APP_KEY, oauth=wrong_origin)
    wrong_accounts = OAuthServer(
        OAuthGrants(Accounts(flow["accounts"].service), flow["oauth"].grants.resource),
        APP_ORIGIN,
        CLIENTS,
    )
    with pytest.raises(ValueError):
        BrowserAPI(login, APP_KEY, oauth=wrong_accounts)
    with pytest.raises(ValueError):
        create_app(
            flow["accounts"].service,
            {"legacy-secret": "legacy"},
            browser=flow["browser"],
            oauth_server=wrong_origin,
        )


def test_panel_chooses_adds_and_removes_workspaces_of_one_connection(flow):
    second = new_workspace(flow["client"], flow["owner"])["id"]
    third = new_workspace(flow["client"], flow["owner"])["id"]
    first = flow["ws"]["id"]
    pending = begin(flow, (READ,))
    post(flow, "start", None, pending)
    post(flow, "consent", flow["owner"], pending)
    empty = post(flow, "approve", flow["owner"], pending | dict(workspace_ids=[], scopes=[READ]))
    assert empty.status_code == 400 and "Select a workspace" in empty.text
    result = post(
        flow, "approve", flow["owner"],
        pending | dict(workspace_ids=[first, second], scopes=[READ]),
    )
    assert result.status_code == 200, result.text

    def workspaces():
        return [ws["id"] for ws in grants(flow).json()[0]["workspaces"]]

    assert workspaces() == [first, second]
    grant = grants(flow).json()[0]["id"]
    assert post(flow, f"grants/{grant}/workspaces", flow["owner"], dict(workspace_id=third)).status_code == 200
    assert workspaces() == [first, second, third]

    def remove(workspace, session):
        return flow["client"].delete(
            f"{PREFIX}/oauth/grants/{grant}/workspaces/{workspace}", headers=headers(session)
        )

    assert remove(first, flow["other"]).status_code == 403
    assert remove(first, flow["owner"]).status_code == 200
    assert workspaces() == [second, third]
    assert remove(second, flow["owner"]).status_code == 200
    last = remove(third, flow["owner"])
    assert last.status_code == 400 and "Revoke the connection" in last.text
    assert workspaces() == [third]


@pytest.mark.parametrize("change", ["csrf", "origin", "session"])
def test_changing_a_connection_needs_the_full_panel_proof(flow, change):
    approve(flow)
    second = new_workspace(flow["client"], flow["owner"])["id"]
    grant = grants(flow).json()[0]["id"]
    broken = headers(flow["owner"]) | {
        "csrf": {"X-Fpmeasure-CSRF": "wrong"},
        "origin": {"Origin": "https://evil.example"},
        "session": {"X-Fpmeasure-Session": ""},
    }[change]
    base = f"{PREFIX}/oauth/grants/{grant}/workspaces"
    assert flow["client"].post(base, headers=broken, json=dict(workspace_id=second)).status_code in (401, 403)
    assert flow["client"].delete(f"{base}/{flow['ws']['id']}", headers=broken).status_code in (401, 403)
    assert [ws["id"] for ws in grants(flow).json()[0]["workspaces"]] == [flow["ws"]["id"]]


def test_an_ended_connection_hides_names_of_workspaces_you_left(flow):
    approve(flow)
    me, other = (
        flow["client"].get(PREFIX + "/me", headers=headers(flow[who])).json()["account"]["id"]
        for who in ("owner", "other")
    )
    flow["accounts"].set_member(me, flow["ws"]["id"], other, "owner")
    flow["accounts"].remove_member(other, flow["ws"]["id"], me)
    grant = grants(flow).json()[0]
    assert grant["status"] == "revoked"
    assert "Orbit Notes" not in str(grant)
