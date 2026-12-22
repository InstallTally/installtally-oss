"""Using another Google account next to this one, without signing out."""

import secrets
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from starlette.testclient import TestClient
from test_account_api import APP_KEY, APP_ORIGIN, PREFIX, headers, signed_login
from test_oauth import CALLBACK, CHALLENGE, CLIENTS
from test_oidc import Provider

from fpmeasure.accounts import Accounts
from fpmeasure.browser_api import BrowserAPI
from fpmeasure.mcp_server import GUIDE
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.server import create_app
from fpmeasure.service import Service


class Scene:
    def __init__(self, client, provider, accounts, clock, grants):
        self.client, self.provider, self.accounts, self.clock = client, provider, accounts, clock
        self.grants = grants
        self.me = signed_login(client, provider, "me", email="me@example.com", email_verified=True)
        self.other = signed_login(
            client, provider, "other", email="other@example.com", email_verified=True
        )
        self.third = signed_login(client, provider, "third")
        self.shop = self.workspace(self.other, "Shop")
        self.blog = self.workspace(self.other, "Blog")

    def call(self, method, path, session, **json):
        extra = {} if method == "GET" else {"json": json}
        return self.client.request(method, PREFIX + path, headers=headers(session), **extra)

    def workspace(self, session, name):
        return self.call("POST", "/workspaces", session, name=name).json()["id"]

    def account(self, session):
        return self.call("GET", "/me", session).json()["account"]["id"]

    def names(self, session):
        return {w["name"]: w["role"] for w in self.call("GET", "/me", session).json()["workspaces"]}

    def connect(self, session, *workspace_ids, scopes=(READ,)):
        """An AI client this account connected. Returns its grant ID and access token."""
        code = self.grants.issue_code(
            self.account(session), list(workspace_ids), "codex-fixture", CALLBACK, CHALLENGE, list(scopes)
        )
        return code.grant_id, self.grants.exchange_code("codex-fixture", code.code).access_token

    def sees(self, token):
        access = self.grants.load_access(token)
        return {ws.name: ws.role for ws in access.workspaces}

    def choose(self, link, workspace_ids, grant_ids=(), session=None):
        return self.call(
            "POST", f"/account-links/{link}", session or self.me,
            workspace_ids=list(workspace_ids), grant_ids=list(grant_ids),
        )

    def ask(self, scopes=(READ,)):
        """An AI client asks for a connection, and this browser shows the choice."""
        answer = self.client.get(
            "/authorize",
            params=dict(
                client_id="codex-fixture", redirect_uri=CALLBACK, response_type="code",
                code_challenge=CHALLENGE, code_challenge_method="S256",
                resource=self.grants.resource, scope=" ".join(scopes), state="client-state",
            ),
            follow_redirects=False,
        )
        pending = dict(
            request=parse_qs(urlsplit(answer.headers["location"]).query)["request"][0],
            binding=secrets.token_urlsafe(32),
        )
        assert self.call("POST", "/oauth/start", self.me, **pending).status_code == 200
        assert self.call("POST", "/oauth/consent", self.me, **pending).status_code == 200
        return pending

    def allow(self, pending, workspace_ids, links=(), scopes=(READ,)):
        return self.call(
            "POST", "/oauth/approve", self.me, **pending,
            workspace_ids=list(workspace_ids), scopes=list(scopes), account_links=list(links),
        )

    def start(self, session=None):
        answer = self.call("POST", "/account-links/start", session or self.me)
        assert answer.status_code == 200, answer.text
        self.provider.authorization = parse_qs(urlsplit(answer.json()["url"]).query)
        return dict(
            state=self.provider.authorization["state"][0],
            binding=answer.json()["binding"],
            code="provider-code",
        )

    def prove(self, subject="other", session=None, **claims):
        started = self.start(session)
        self.provider.claim_changes = {"sub": subject} | claims
        answer = self.call("POST", "/account-links/complete", session or self.me, **started)
        assert answer.status_code == 200, answer.text
        return answer.json()


@pytest.fixture
def scene(tmp_path):
    clock = [1_900_000_000]
    accounts = Accounts(
        Service(tmp_path / "links.sqlite", "https://api.example.test"), clock=lambda: clock[0]
    )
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
    grants = OAuthGrants(
        accounts, accounts.service.public_url + "/mcp", clock=lambda: clock[0]
    )
    browser = BrowserAPI(
        login, APP_KEY, oauth=OAuthServer(grants, APP_ORIGIN, CLIENTS)
    )
    with TestClient(
        create_app(accounts.service, {"legacy-secret": "legacy"}, browser=browser),
        base_url=accounts.service.public_url,
    ) as client:
        yield Scene(client, provider, accounts, clock, grants)


def test_chosen_workspaces_of_the_other_account_open_from_this_one(scene):
    proven = scene.prove()
    assert proven["problem"] is None
    link = proven["link"]
    offer = scene.call("GET", f"/account-links/{link}", scene.me).json()
    assert offer == {
        "email": "other@example.com",
        "workspaces": [
            {"id": scene.blog, "name": "Blog", "account": "other", "joined": False},
            {"id": scene.shop, "name": "Shop", "account": "other", "joined": False},
        ],
        "connections": [],
    }
    shared = scene.choose(link, [scene.shop])
    assert shared.status_code == 200, shared.text
    # Still signed in as the first account, now with the chosen workspace only.
    assert scene.names(scene.me) == {"Shop": "owner"}
    assert scene.names(scene.other) == {"Shop": "owner", "Blog": "owner"}
    again = scene.choose(link, [scene.blog])
    assert again.status_code == 400
    assert scene.names(scene.me) == {"Shop": "owner"}


def test_google_always_shows_the_account_chooser_for_this_step(scene):
    scene.start()
    assert scene.provider.authorization["prompt"] == ["select_account"]
    answer = scene.client.post(PREFIX + "/login/start", headers=headers(), json={})
    assert "prompt" not in parse_qs(urlsplit(answer.json()["url"]).query)


def test_the_other_account_can_take_the_workspace_back(scene):
    link = scene.prove()["link"]
    scene.choose(link, [scene.shop])
    me = scene.account(scene.me)
    members = scene.call("GET", f"/workspaces/{scene.shop}/members", scene.other).json()
    assert {"account_id": me, "role": "owner"} in members
    assert scene.call("DELETE", f"/workspaces/{scene.shop}/members/{me}", scene.other).status_code == 200
    assert scene.names(scene.me) == {}


def test_picking_the_same_or_an_unknown_account_changes_nothing(scene):
    assert scene.prove("me") == {"link": None, "problem": "same_account"}
    with scene.accounts.service.db() as db:
        before = db.execute("SELECT count(*) FROM accounts").fetchone()[0]
    assert scene.prove("brand-new") == {"link": None, "problem": "unknown_account"}
    with scene.accounts.service.db() as db:
        assert db.execute("SELECT count(*) FROM accounts").fetchone()[0] == before


def test_only_the_account_that_started_can_use_the_link(scene):
    started = scene.start()
    scene.provider.claim_changes = {"sub": "other"}
    assert scene.call("POST", "/account-links/complete", scene.third, **started).status_code == 400
    answer = scene.call("POST", "/account-links/complete", scene.me, **started)
    link = answer.json()["link"]
    assert scene.call("GET", f"/account-links/{link}", scene.third).status_code == 400
    stolen = scene.choose(link, [scene.shop], session=scene.third)
    assert stolen.status_code == 400
    assert scene.names(scene.third) == {}


def test_a_link_expires_and_a_sign_in_proof_is_not_a_link(scene):
    started = scene.start()
    assert scene.call("GET", f"/account-links/{started['binding']}", scene.me).status_code == 400
    scene.provider.claim_changes = {"sub": "other"}
    link = scene.call("POST", "/account-links/complete", scene.me, **started).json()["link"]
    scene.clock[0] += 601
    assert scene.call("GET", f"/account-links/{link}", scene.me).status_code == 400
    late = scene.choose(link, [scene.shop])
    assert late.status_code == 400
    assert scene.names(scene.me) == {}


def test_an_ordinary_sign_in_cannot_become_a_link(scene):
    answer = scene.client.post(PREFIX + "/login/start", headers=headers(), json={}).json()
    scene.provider.authorization = parse_qs(urlsplit(answer["url"]).query)
    scene.provider.claim_changes = {"sub": "other"}
    refused = scene.call(
        "POST", "/account-links/complete", scene.me,
        state=scene.provider.authorization["state"][0], binding=answer["binding"], code="provider-code",
    )
    assert refused.status_code == 400


@pytest.mark.parametrize("choice", ["not-owner", "mixed", "none", "twice", "strange-connection"])
def test_only_workspaces_and_connections_of_the_two_accounts_and_all_or_nothing(scene, choice):
    theirs = scene.workspace(scene.third, "Third")
    scene.accounts.set_member(
        scene.account(scene.third), theirs, scene.account(scene.other), "editor"
    )
    grant, token = scene.connect(scene.third, theirs)
    link = scene.prove()["link"]
    offered = scene.call("GET", f"/account-links/{link}", scene.me).json()["workspaces"]
    assert [w["name"] for w in offered] == ["Blog", "Shop"]
    ids, grants = {
        "not-owner": ([theirs], []),
        "mixed": ([scene.shop, theirs], []),
        "none": ([], []),
        "twice": ([scene.shop, scene.shop], []),
        "strange-connection": ([scene.shop], [grant]),
    }[choice]
    refused = scene.choose(link, ids, grants)
    assert refused.status_code in (400, 403)
    assert scene.names(scene.me) == {}
    assert scene.sees(token) == {"Third": "owner"}


def test_a_connection_on_either_account_gets_the_workspaces_of_both(scene):
    # The person is signed in without an AI client. The other account has one.
    mine = scene.workspace(scene.me, "Mine")
    grant, token = scene.connect(scene.other, scene.shop, scopes=(READ, WRITE))
    link = scene.prove()["link"]
    offer = scene.call("GET", f"/account-links/{link}", scene.me).json()
    assert [(w["name"], w["account"], w["joined"]) for w in offer["workspaces"]] == [
        ("Blog", "other", False), ("Mine", "yours", False), ("Shop", "other", False),
    ]
    [connection] = offer["connections"]
    assert (connection["id"], connection["account"], connection["scopes"]) == (grant, "other", [READ, WRITE])
    assert connection["client_name"] and connection["created_at"] == scene.clock[0]

    done = scene.choose(link, [mine, scene.shop], [grant])
    assert done.status_code == 200, done.text
    assert scene.sees(token) == {"Shop": "owner", "Mine": "owner"}
    assert scene.names(scene.other) == {"Shop": "owner", "Blog": "owner", "Mine": "owner"}
    assert scene.names(scene.me) == {"Mine": "owner", "Shop": "owner"}


def test_the_direction_does_not_matter(scene):
    mine = scene.workspace(scene.me, "Mine")
    grant, token = scene.connect(scene.me, mine)
    link = scene.prove()["link"]
    [connection] = scene.call("GET", f"/account-links/{link}", scene.me).json()["connections"]
    assert (connection["id"], connection["account"]) == (grant, "yours")
    assert scene.choose(link, [mine, scene.shop], [grant]).status_code == 200
    assert scene.sees(token) == {"Mine": "owner", "Shop": "owner"}


def test_a_workspace_both_accounts_already_use_can_still_reach_the_ai_client(scene):
    scene.accounts.set_member(
        scene.account(scene.other), scene.shop, scene.account(scene.me), "owner"
    )
    mine = scene.workspace(scene.me, "Mine")
    grant, token = scene.connect(scene.me, mine)
    link = scene.prove()["link"]
    offered = scene.call("GET", f"/account-links/{link}", scene.me).json()["workspaces"]
    assert [(w["name"], w["joined"]) for w in offered] == [("Blog", False), ("Mine", False), ("Shop", True)]
    assert scene.choose(link, [scene.shop], [grant]).status_code == 200
    assert scene.sees(token) == {"Mine": "owner", "Shop": "owner"}


def test_an_ended_connection_is_not_offered_and_changes_nothing(scene):
    grant, _ = scene.connect(scene.other, scene.shop)
    link = scene.prove()["link"]
    scene.grants.revoke_grant(scene.account(scene.other), grant)
    assert scene.call("GET", f"/account-links/{link}", scene.me).json()["connections"] == []
    assert scene.choose(link, [scene.shop], [grant]).status_code in (400, 403)
    assert scene.names(scene.me) == {}
    # The proof is not used up, so the person can choose again.
    assert scene.choose(link, [scene.shop]).status_code == 200


def test_a_role_you_already_have_never_changes(scene):
    scene.accounts.set_member(
        scene.account(scene.other), scene.shop, scene.account(scene.me), "viewer"
    )
    link = scene.prove()["link"]
    offered = scene.call("GET", f"/account-links/{link}", scene.me).json()["workspaces"]
    assert {w["name"]: w["joined"] for w in offered} == {"Shop": True, "Blog": False}
    scene.choose(link, [scene.shop, scene.blog])
    assert scene.names(scene.me) == {"Shop": "viewer", "Blog": "owner"}


def test_a_colleagues_ai_connection_is_never_extended(scene):
    # The colleague may open the shared workspace, so only the owner of the
    # connection stands between it and the choice.
    theirs = scene.workspace(scene.third, "Third")
    scene.accounts.set_member(
        scene.account(scene.other), scene.shop, scene.account(scene.third), "editor"
    )
    grant, token = scene.connect(scene.third, theirs)
    link = scene.prove()["link"]
    assert scene.call("GET", f"/account-links/{link}", scene.me).json()["connections"] == []
    assert scene.choose(link, [scene.shop], [grant]).status_code == 403
    assert scene.sees(token) == {"Third": "owner"}
    assert scene.names(scene.me) == {}


def test_the_offer_names_the_access_the_ai_client_will_have(scene):
    # Approved with changes, then the account became a viewer: reads only, until
    # it owns a workspace again.
    theirs = scene.workspace(scene.third, "Third")
    third, other = scene.account(scene.third), scene.account(scene.other)
    scene.accounts.set_member(third, theirs, other, "editor")
    grant, token = scene.connect(scene.other, theirs, scopes=(READ, WRITE))
    scene.accounts.set_member(third, theirs, other, "viewer")
    link = scene.prove()["link"]
    [connection] = scene.call("GET", f"/account-links/{link}", scene.me).json()["connections"]
    assert scene.choose(link, [scene.shop], [grant]).status_code == 200
    assert connection["scopes"] == scene.grants.load_access(token).scopes == [READ, WRITE]


def test_allowing_a_connection_adds_the_chosen_workspaces_of_the_other_account(scene):
    mine = scene.workspace(scene.me, "Mine")
    pending, link = scene.ask(), scene.prove()["link"]
    assert scene.names(scene.me) == {"Mine": "owner"}
    allowed = scene.allow(pending, [mine, scene.shop], [link])
    assert allowed.status_code == 200, allowed.text
    code = parse_qs(urlsplit(allowed.json()["url"]).query)["code"][0]
    token = scene.grants.exchange_code("codex-fixture", code).access_token
    assert scene.sees(token) == {"Mine": "owner", "Shop": "owner"}
    assert scene.names(scene.me) == {"Mine": "owner", "Shop": "owner"}
    # The other account gets nothing here, and the proof is used up.
    assert scene.names(scene.other) == {"Shop": "owner", "Blog": "owner"}
    assert scene.choose(link, [scene.blog]).status_code == 400


@pytest.mark.parametrize("refusal", ["ownership-lost", "too-many", "not-requested", "strange-link"])
def test_a_refused_connection_shares_nothing(scene, refusal):
    mine = scene.workspace(scene.me, "Mine")
    pending, link = scene.ask(), scene.prove()["link"]
    chosen, links, scopes = [mine, scene.shop, scene.blog], [link], (READ,)
    if refusal == "ownership-lost":
        third, other = scene.account(scene.third), scene.account(scene.other)
        scene.accounts.set_member(other, scene.blog, third, "owner")
        scene.accounts.remove_member(third, scene.blog, other)
    elif refusal == "too-many":
        chosen += [scene.workspace(scene.me, f"Extra {n}") for n in range(50)]
    elif refusal == "not-requested":
        scopes = (READ, WRITE)
    else:
        links.append(secrets.token_urlsafe(32))
    before = scene.names(scene.me)
    assert scene.allow(pending, chosen, links, scopes).status_code == 400
    assert scene.names(scene.me) == before
    assert scene.call("GET", "/oauth/grants", scene.me).json() == []
    # Neither the request nor the proof is used up.
    assert scene.allow(pending, [mine, scene.shop], [link]).status_code == 200


def test_more_workspaces_than_one_step_takes(scene):
    link = scene.prove()["link"]
    refused = scene.choose(link, [scene.workspace(scene.me, f"Extra {n}") for n in range(51)])
    assert (refused.status_code, refused.json()["error"]) == (400, "Select up to 50 workspaces")


def test_the_assistant_knows_where_a_missing_app_can_be():
    # Otherwise it would register the app a second time, in the wrong workspace.
    guide = " ".join(GUIDE.split())
    assert "may belong to another Google account of the owner: ask before you create it again" in guide
    assert "https://app.installtally.com/connections" in guide


@pytest.mark.parametrize("missing", ["csrf", "session", "origin"])
def test_every_step_needs_the_signed_in_panel(scene, missing):
    link = scene.prove()["link"]
    broken = headers(scene.me) | {
        "csrf": {"X-Fpmeasure-CSRF": "wrong"},
        "session": {"X-Fpmeasure-Session": ""},
        "origin": {"Origin": "https://evil.example"},
    }[missing]
    for path, body in [
        ("/account-links/start", {}),
        ("/account-links/complete", dict(state="s" * 43, binding="b" * 43, code="c")),
        (f"/account-links/{link}", dict(workspace_ids=[scene.shop], grant_ids=[])),
    ]:
        answer = scene.client.post(PREFIX + path, headers=broken, json=body)
        assert answer.status_code in (401, 403)
    assert scene.names(scene.me) == {}
