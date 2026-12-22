"""One assistant connection covering several workspaces of one account."""

import asyncio
import base64
import hashlib
import json
import sqlite3

import pytest
from mcp.server.auth.provider import TokenError
from mcp.server.fastmcp.exceptions import ToolError
from starlette.testclient import TestClient

from fpmeasure.accounts import AccountError, Accounts, PermissionDenied
from fpmeasure.maintenance import cleanup_credentials
from fpmeasure.mcp_server import build_mcp
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants
from fpmeasure.remote import RemoteService
from fpmeasure.server import create_app
from fpmeasure.service import Service

CLIENT = "fixture-client"
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(b"x" * 43).digest()).rstrip(b"=").decode()
)


class Scene:
    def __init__(self, tmp_path):
        self.now = 1_800_000_000
        self.path = tmp_path / "connections.sqlite"
        self.service = Service(self.path, "https://api.example.test")
        self.accounts = Accounts(self.service, clock=lambda: self.now)
        self.grants = OAuthGrants(
            self.accounts, self.service.public_url + "/mcp", clock=lambda: self.now
        )
        self.me = self.account("me")
        self.friend = self.account("friend")
        self.mine = self.accounts.create_workspace(self.me, "Mine")["id"]
        self.shared = self.accounts.create_workspace(self.friend, "Shared")["id"]
        self.private = self.accounts.create_workspace(self.friend, "Private")["id"]
        self.accounts.set_member(self.friend, self.shared, self.me, "editor")
        self.my_app = self.app(self.mine, "orbit")
        self.shared_app = self.app(self.shared, "comet")
        self.private_app = self.app(self.private, "secret")

    def account(self, subject):
        return self.accounts._account_for_verified_identity(
            "https://identity.example.test", subject
        )["id"]

    def app(self, workspace, slug):
        return self.service.create_product(
            workspace, slug, slug.title(), android_package="com.example." + slug
        )["id"]

    def connect(self, workspaces, scopes=(READ, WRITE)):
        code = self.grants.issue_code(
            self.me,
            workspaces,
            CLIENT,
            "https://client.example.test/callback",
            CHALLENGE,
            list(scopes),
        )
        return self.grants.exchange_code(CLIENT, code.code)

    def access(self, tokens):
        return self.grants.load_access(tokens.access_token)

    def covered(self, tokens):
        access = self.access(tokens)
        return None if access is None else {ws.id: ws.role for ws in access.workspaces}


@pytest.fixture
def scene(tmp_path):
    return Scene(tmp_path)


@pytest.fixture
def call(scene):
    with TestClient(
        create_app(scene.service, {"legacy-workspace-key": scene.mine}, oauth_grants=scene.grants),
        base_url=scene.service.public_url,
    ) as client:

        def invoke(tokens, tool, /, **arguments):
            response = client.post(
                "/mcp",
                headers={
                    "Authorization": "Bearer "
                    + (tokens if isinstance(tokens, str) else tokens.access_token),
                    "Accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments},
                },
            )
            assert response.status_code == 200, response.text
            result = response.json()["result"]
            text = "".join(part.get("text", "") for part in result["content"])
            return dict(
                error=bool(result.get("isError")),
                text=text,
                data=(result.get("structuredContent") or {}),
            )

        yield invoke


def listed(answer):
    assert not answer["error"], answer["text"]
    return answer["data"]["result"]


def test_one_connection_covers_every_chosen_workspace_with_its_own_role(scene):
    tokens = scene.connect([scene.mine, scene.shared])
    assert scene.covered(tokens) == {scene.mine: "owner", scene.shared: "editor"}
    assert scene.access(tokens).workspace_id == scene.mine
    assert [ws.name for ws in scene.access(tokens).workspaces] == ["Mine", "Shared"]


@pytest.mark.parametrize("chosen", [[], ["missing"], "private", ["mine", "private"], ["mine", "mine"]])
def test_a_connection_never_starts_with_a_workspace_the_account_cannot_open(scene, chosen):
    ids = {"mine": scene.mine, "private": scene.private}
    chosen = ids[chosen] if isinstance(chosen, str) else [ids.get(c, c) for c in chosen]
    with pytest.raises(TokenError):
        scene.connect(chosen)
    with scene.service.db() as db:
        assert db.execute("SELECT count(*) FROM oauth_grants").fetchone()[0] == 0


def test_write_access_needs_one_workspace_that_allows_it(scene):
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "viewer")
    with pytest.raises(TokenError) as refused:
        scene.connect([scene.shared])
    assert refused.value.error == "invalid_scope"
    tokens = scene.connect([scene.shared, scene.mine])
    assert scene.covered(tokens) == {scene.shared: "viewer", scene.mine: "owner"}
    assert tokens.scope == f"{READ} {WRITE}"


def test_a_workspace_can_join_and_leave_a_working_connection(scene):
    tokens = scene.connect([scene.mine])
    grant = scene.access(tokens).grant_id
    scene.grants.add_workspace(scene.me, grant, scene.shared)
    scene.grants.add_workspace(scene.me, grant, scene.shared)
    assert set(scene.covered(tokens)) == {scene.mine, scene.shared}
    scene.grants.remove_workspace(scene.me, grant, scene.mine)
    assert set(scene.covered(tokens)) == {scene.shared}
    # A release before this one reads only the first workspace from the grant row.
    with scene.service.db() as db:
        row = db.execute("SELECT * FROM oauth_grants WHERE id=?", (grant,)).fetchone()
    assert row["workspace_id"] == scene.shared
    with pytest.raises(AccountError, match="[Rr]evoke"):
        scene.grants.remove_workspace(scene.me, grant, scene.shared)
    assert set(scene.covered(tokens)) == {scene.shared}
    scene.grants.add_workspace(scene.me, grant, scene.mine)
    assert set(scene.covered(tokens)) == {scene.mine, scene.shared}


def test_only_the_account_behind_a_live_connection_changes_it(scene):
    tokens = scene.connect([scene.mine])
    grant = scene.access(tokens).grant_id
    with pytest.raises(PermissionDenied):
        scene.grants.add_workspace(scene.friend, grant, scene.private)
    with pytest.raises(PermissionDenied):
        scene.grants.add_workspace(scene.me, grant, scene.private)
    scene.grants.add_workspace(scene.me, grant, scene.shared)
    with pytest.raises(PermissionDenied):
        scene.grants.remove_workspace(scene.friend, grant, scene.shared)
    assert set(scene.covered(tokens)) == {scene.mine, scene.shared}
    scene.grants.revoke_grant(scene.me, grant)
    for change in (scene.grants.add_workspace, scene.grants.remove_workspace):
        with pytest.raises(PermissionDenied):
            change(scene.me, grant, scene.shared)
    assert scene.covered(tokens) is None


def test_losing_one_workspace_keeps_the_others_and_never_comes_back_alone(scene):
    tokens = scene.connect([scene.shared, scene.mine])
    grant = scene.access(tokens).grant_id
    scene.accounts.remove_member(scene.friend, scene.shared, scene.me)
    assert set(scene.covered(tokens)) == {scene.mine}
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "owner")
    assert set(scene.covered(tokens)) == {scene.mine}
    scene.grants.add_workspace(scene.me, grant, scene.shared)
    assert scene.covered(tokens) == {scene.shared: "owner", scene.mine: "owner"}


def test_a_rejoined_workspace_stays_out_even_when_nobody_called_in_between(scene):
    tokens = scene.connect([scene.shared, scene.mine])
    scene.accounts.remove_member(scene.friend, scene.shared, scene.me)
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "owner")
    assert set(scene.covered(tokens)) == {scene.mine}


def test_losing_the_last_workspace_ends_the_connection_for_good(scene):
    tokens = scene.connect([scene.shared])
    scene.accounts.remove_member(scene.friend, scene.shared, scene.me)
    assert scene.covered(tokens) is None
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "owner")
    assert scene.covered(tokens) is None


def test_adding_a_workspace_back_restores_the_approved_changes(scene):
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "viewer")
    tokens = scene.connect([scene.mine, scene.shared])
    grant = scene.access(tokens).grant_id
    scene.grants.remove_workspace(scene.me, grant, scene.mine)
    tokens = scene.grants.refresh(CLIENT, tokens.refresh_token)
    assert tokens.scope == READ
    # A workspace where this account may only read gives nothing back.
    other = scene.accounts.create_workspace(scene.friend, "Other")["id"]
    scene.accounts.set_member(scene.friend, other, scene.me, "viewer")
    scene.grants.add_workspace(scene.me, grant, other)
    assert scene.access(tokens).scopes == [READ]
    scene.grants.add_workspace(scene.me, grant, scene.mine)
    assert scene.access(tokens).scopes == [READ, WRITE]
    assert scene.grants.refresh(CLIENT, tokens.refresh_token).scope == f"{READ} {WRITE}"


def test_adding_a_workspace_never_allows_more_than_was_approved(scene):
    tokens = scene.connect([scene.shared], scopes=[READ])
    scene.grants.add_workspace(scene.me, scene.access(tokens).grant_id, scene.mine)
    assert scene.access(tokens).scopes == [READ]
    assert scene.grants.refresh(CLIENT, tokens.refresh_token).scope == READ


def test_an_ended_connection_still_names_the_workspace_it_lost(scene):
    server = OAuthServer(
        scene.grants,
        "https://app.example.test",
        [dict(client_id=CLIENT, client_name="Fixture",
              redirect_uris=["https://client.example.test/callback"], scope=READ)],
    )
    tokens = scene.connect([scene.shared])
    scene.accounts.remove_member(scene.friend, scene.shared, scene.me)
    assert scene.access(tokens) is None
    for _ in range(2):
        ended = server.list_grants(scene.me)[0]
        assert ended["status"] == "revoked"
        assert ended["workspaces"] == [{"id": scene.shared, "name": None, "role": None}]


def test_a_connection_made_before_this_release_keeps_its_one_workspace(scene):
    tokens = scene.connect([scene.mine])
    with scene.service.db() as db:
        db.execute("DROP TABLE oauth_grant_workspaces")
    upgraded = OAuthGrants(scene.accounts, scene.grants.resource, clock=lambda: scene.now)
    access = upgraded.load_access(tokens.access_token)
    assert [ws.id for ws in access.workspaces] == [scene.mine]
    upgraded.add_workspace(scene.me, access.grant_id, scene.shared)
    upgraded.remove_workspace(scene.me, access.grant_id, scene.mine)
    # A restart must not bring back a workspace the person removed.
    restarted = OAuthGrants(scene.accounts, scene.grants.resource, clock=lambda: scene.now)
    access = restarted.load_access(tokens.access_token)
    assert [ws.id for ws in access.workspaces] == [scene.shared]


def test_expired_connections_are_still_cleaned_up(scene):
    tokens = scene.connect([scene.mine, scene.shared])
    grant = scene.access(tokens).grant_id
    scene.grants.revoke_grant(scene.me, grant)
    later = scene.now + 40 * 86400
    cleanup_credentials(scene.path, apply=True, now=later)
    with sqlite3.connect(scene.path) as db:
        assert db.execute("SELECT count(*) FROM oauth_grants").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM oauth_grant_workspaces").fetchone()[0] == 0


def test_the_assistant_sees_apps_from_all_chosen_workspaces(scene, call):
    tokens = scene.connect([scene.mine, scene.shared])
    apps = {app["id"]: app["workspace_name"] for app in listed(call(tokens, "list_products"))}
    assert apps == {scene.my_app: "Mine", scene.shared_app: "Shared"}
    assert listed(call(tokens, "list_workspaces")) == [
        {"id": scene.mine, "name": "Mine", "role": "owner", "can_change": True},
        {"id": scene.shared, "name": "Shared", "role": "editor", "can_change": True},
    ]


def test_the_list_says_where_the_connection_cannot_change_anything(scene, call):
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "viewer")
    tokens = scene.connect([scene.mine, scene.shared])
    assert [ws["can_change"] for ws in listed(call(tokens, "list_workspaces"))] == [True, False]
    tokens = scene.connect([scene.mine], scopes=(READ,))
    assert [ws["can_change"] for ws in listed(call(tokens, "list_workspaces"))] == [False]


def test_each_tool_works_in_the_workspace_of_its_app(scene, call):
    tokens = scene.connect([scene.mine, scene.shared])
    for app in (scene.my_app, scene.shared_app):
        link = call(
            tokens, "create_link",
            product_id=app, name="Launch", channel="google", country="PL", ad="one",
        )
        assert not link["error"], link["text"]
        assert len(listed(call(tokens, "list_links", product_id=app))) == 1
        assert not call(tokens, "get_report", product_id=app)["error"]
    for name in ("get_product", "get_report", "archive_product"):
        refused = call(tokens, name, product_id=scene.private_app)
        assert refused["error"]
        assert "not found" in refused["text"]


def test_a_viewer_role_in_one_workspace_stays_read_only(scene, call):
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "viewer")
    tokens = scene.connect([scene.mine, scene.shared])
    assert not call(tokens, "get_product", product_id=scene.shared_app)["error"]
    refused = call(tokens, "archive_product", product_id=scene.shared_app)
    assert refused["error"] and "permission" in refused["text"].lower()
    assert not call(tokens, "archive_product", product_id=scene.my_app)["error"]


def test_a_new_app_asks_which_workspace_when_there_are_several(scene, call):
    app = dict(slug="nova", name="Nova", android_package="com.example.nova")
    tokens = scene.connect([scene.mine, scene.shared])
    question = call(tokens, "create_product", **app)
    assert question["error"]
    assert "workspace_id" in question["text"]
    for part in (scene.mine, "Mine", scene.shared, "Shared"):
        assert part in question["text"]
    assert "Private" not in question["text"]
    made = call(tokens, "create_product", **app, workspace_id=scene.shared)
    assert not made["error"], made["text"]
    assert [p["slug"] for p in scene.service.list_products(scene.shared)] == ["comet", "nova"]
    refused = call(tokens, "create_product", **app, workspace_id=scene.private)
    assert refused["error"]
    assert len(scene.service.list_products(scene.private)) == 1


def test_a_new_app_needs_no_answer_when_one_workspace_can_take_it(scene, call):
    scene.accounts.set_member(scene.friend, scene.shared, scene.me, "viewer")
    tokens = scene.connect([scene.shared, scene.mine])
    made = call(
        tokens, "create_product", slug="nova", name="Nova", android_package="com.example.nova"
    )
    assert not made["error"], made["text"]
    assert [p["slug"] for p in scene.service.list_products(scene.mine)] == ["orbit", "nova"]


def test_a_workspace_key_still_means_one_workspace(scene, call):
    assert [p["id"] for p in listed(call("legacy-workspace-key", "list_products"))] == [scene.my_app]
    assert [ws["id"] for ws in listed(call("legacy-workspace-key", "list_workspaces"))] == [scene.mine]
    app = dict(slug="nova", name="Nova", android_package="com.example.nova")
    assert call("legacy-workspace-key", "create_product", **app, workspace_id=scene.shared)["error"]
    assert not call("legacy-workspace-key", "create_product", **app)["error"]
    assert len(scene.service.list_products(scene.shared)) == 1


def test_the_local_bridge_never_invents_a_workspace_id():
    """It knows only a label from its configuration, not the workspace of its key."""
    service = RemoteService("https://api.example.test", "private-fixture-key")
    sent = []
    service.call = lambda method, path, data=None, params=None: sent.append(path) or {"id": "app"}
    bridge = build_mcp(service, workspace="connection")

    def run(tool, **arguments):
        return asyncio.run(bridge.call_tool(tool, arguments))

    found = json.loads(run("list_workspaces")[0][0].text)
    assert found == {"id": None, "name": None, "role": None, "can_change": None}
    app = dict(slug="nova", name="Nova", android_package="com.example.nova")
    with pytest.raises(ToolError, match="Leave workspace_id out"):
        run("create_product", **app, workspace_id="real-workspace-id")
    assert sent == []
    run("create_product", **app)
    assert sent == ["/v1/products"]


def test_grant_rows_never_store_a_workspace_twice(scene):
    tokens = scene.connect([scene.mine, scene.shared])
    grant = scene.access(tokens).grant_id
    scene.grants.remove_workspace(scene.me, grant, scene.shared)
    scene.grants.add_workspace(scene.me, grant, scene.shared)
    with scene.service.db() as db:
        rows = db.execute(
            "SELECT workspace_id, removed_at FROM oauth_grant_workspaces WHERE grant_id=?",
            (grant,),
        ).fetchall()
    assert sorted(map(tuple, rows)) == sorted([(scene.mine, None), (scene.shared, None)])
