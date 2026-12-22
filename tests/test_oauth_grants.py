"""Grant-store tests; identity and approved client metadata are trusted fixtures.

SDK HTTP PKCE/redirect validation and actual client/browser flows are separate.
"""

import base64
import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from mcp.server.auth.provider import TokenError

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.oauth_grants import OAuthGrants
from fpmeasure.service import Service

READ = "fpmeasure:read"
WRITE = "fpmeasure:write"
RESOURCE = "https://api.example.test/mcp"
CLIENT = "verified-fixture-client"
REDIRECT = "http://127.0.0.1:4567/callback"
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(b"v" * 43).digest()).rstrip(b"=").decode()
)


@pytest.fixture
def grants(tmp_path):
    clock = [1_800_000_000]
    accounts = Accounts(
        Service(tmp_path / "grants.sqlite", "https://api.example.test"),
        clock=lambda: clock[0],
    )
    store = OAuthGrants(accounts, RESOURCE, clock=lambda: clock[0])
    store.test_clock = clock
    store.owner = accounts._account_for_verified_identity(
        "https://identity.example.test", "owner"
    )["id"]
    store.other = accounts._account_for_verified_identity(
        "https://identity.example.test", "other"
    )["id"]
    store.workspace = accounts.create_workspace(store.owner, "Orbit")["id"]
    return store


def issue(store, *, account=None, scopes=(READ,), **overrides):
    values = dict(
        account_id=account or store.owner,
        workspace_ids=store.workspace,
        client_id=CLIENT,
        redirect_uri=REDIRECT,
        code_challenge=CHALLENGE,
        scopes=list(scopes),
    )
    return store.issue_code(**(values | overrides))


def exchange(store, **kwargs):
    return store.exchange_code(CLIENT, issue(store, **kwargs).code)


def assert_invalid(call):
    with pytest.raises(TokenError) as caught:
        call()
    assert caught.value.error == "invalid_grant"


def test_code_binds_account_workspace_client_resource_and_survives_restart(grants):
    code = issue(grants)
    loaded = OAuthGrants(grants.accounts, RESOURCE, clock=grants.clock).load_code(
        CLIENT, code.code
    )
    assert loaded.subject == grants.owner
    assert loaded.workspace_id == grants.workspace
    assert loaded.resource == RESOURCE
    assert str(loaded.redirect_uri) == REDIRECT
    assert loaded.code_challenge == CHALLENGE
    assert loaded.scopes == [READ]
    assert loaded.expires_at == grants.test_clock[0] + 300
    assert code.code not in repr(code)
    assert grants.load_code("another-client", code.code) is None
    assert_invalid(lambda: grants.exchange_code("another-client", code.code))
    tokens = grants.exchange_code(CLIENT, code.code)
    access = grants.load_access(tokens.access_token)
    assert access.subject == grants.owner
    assert access.workspace_id == grants.workspace
    assert access.resource == RESOURCE
    assert tokens.access_token not in repr(tokens)
    assert tokens.refresh_token not in repr(tokens)
    with grants.accounts.service.db() as db:
        dump = "\n".join(db.iterdump())
    for secret in [code.code, tokens.access_token, tokens.refresh_token]:
        assert secret not in dump


def test_live_grants_never_cross_resource_configuration(grants):
    tokens = exchange(grants)
    changed = OAuthGrants(
        grants.accounts, "https://other.example.test/mcp", clock=grants.clock
    )
    assert changed.load_access(tokens.access_token) is None
    assert_invalid(lambda: changed.refresh(CLIENT, tokens.refresh_token))
    assert grants.load_access(tokens.access_token) is not None


def test_viewer_can_consent_to_read_only_and_foreign_workspace_is_denied(grants):
    assert_invalid(lambda: exchange(grants, account=grants.other))
    grants.accounts.set_member(grants.owner, grants.workspace, grants.other, "viewer")
    tokens = exchange(grants, account=grants.other)
    assert grants.load_access(tokens.access_token).scopes == [READ]
    with pytest.raises(TokenError):
        issue(grants, account=grants.other, scopes=(READ, WRITE))
    second = grants.accounts.create_workspace(grants.other, "Other")["id"]
    assert_invalid(lambda: issue(grants, workspace_ids=second))


@pytest.mark.parametrize(
    "scopes", [[], [WRITE], [READ, "account:admin"], [READ, READ], READ, [READ, []]]
)
def test_invalid_scopes_never_issue_a_code(grants, scopes):
    with pytest.raises(TokenError) as caught:
        issue(grants, scopes=scopes) if not isinstance(
            scopes, str
        ) else grants.issue_code(
            grants.owner, grants.workspace, CLIENT, REDIRECT, CHALLENGE, scopes
        )
    assert caught.value.error == "invalid_scope"


def test_live_role_downgrade_narrows_access_and_refresh_without_escalation(grants):
    grants.accounts.set_member(grants.owner, grants.workspace, grants.other, "editor")
    tokens = exchange(grants, account=grants.other, scopes=(READ, WRITE))
    assert grants.load_access(tokens.access_token).scopes == [READ, WRITE]
    grants.accounts.set_member(grants.owner, grants.workspace, grants.other, "viewer")
    assert grants.load_access(tokens.access_token).scopes == [READ]
    with pytest.raises(TokenError) as caught:
        grants.refresh(CLIENT, tokens.refresh_token, [READ, WRITE])
    assert caught.value.error == "invalid_scope"
    narrowed = grants.refresh(CLIENT, tokens.refresh_token)
    assert narrowed.scope == READ
    grants.accounts.set_member(grants.owner, grants.workspace, grants.other, "editor")
    with pytest.raises(TokenError):
        grants.refresh(CLIENT, narrowed.refresh_token, [READ, WRITE])


def test_removal_and_readdition_never_revive_a_previous_grant(grants):
    grants.accounts.set_member(grants.owner, grants.workspace, grants.other, "editor")
    tokens = exchange(grants, account=grants.other)
    grants.accounts.remove_member(grants.owner, grants.workspace, grants.other)
    grants.accounts.set_member(grants.owner, grants.workspace, grants.other, "editor")
    assert grants.load_access(tokens.access_token) is None
    assert_invalid(lambda: grants.refresh(CLIENT, tokens.refresh_token))
    assert grants.load_access(exchange(grants, account=grants.other).access_token)


def test_code_replay_revokes_issued_family_but_wrong_client_does_not(grants):
    code = issue(grants)
    tokens = grants.exchange_code(CLIENT, code.code)
    assert grants.load_code("foreign", code.code) is None
    assert grants.load_access(tokens.access_token)
    assert grants.load_code(CLIENT, code.code) is None
    assert grants.load_access(tokens.access_token) is None
    assert_invalid(lambda: grants.exchange_code(CLIENT, code.code))
    assert_invalid(lambda: grants.refresh(CLIENT, tokens.refresh_token))


def test_expired_code_and_access_and_absolute_refresh_lifetime(grants):
    code = issue(grants)
    grants.test_clock[0] += 300
    assert grants.load_code(CLIENT, code.code) is None
    assert_invalid(lambda: grants.exchange_code(CLIENT, code.code))
    tokens = exchange(grants)
    start = grants.test_clock[0]
    grants.test_clock[0] += 600
    assert grants.load_access(tokens.access_token) is None
    for day in [10, 20, 29]:
        grants.test_clock[0] = start + day * 86400
        tokens = grants.refresh(CLIENT, tokens.refresh_token)
        assert grants.load_access(tokens.access_token)
    grants.test_clock[0] = start + 30 * 86400
    assert grants.load_access(tokens.access_token) is None
    assert_invalid(lambda: grants.refresh(CLIENT, tokens.refresh_token))


def test_refresh_inactivity_expires_and_reads_do_not_extend_it(grants):
    tokens = exchange(grants)
    grants.test_clock[0] += 14 * 86400
    assert grants.load_refresh(CLIENT, tokens.refresh_token) is None
    assert_invalid(lambda: grants.refresh(CLIENT, tokens.refresh_token))


def test_refresh_rotates_both_tokens_and_replay_revocation_is_durable(grants):
    tokens = exchange(grants, scopes=(READ, WRITE))
    rotated = grants.refresh(CLIENT, tokens.refresh_token, [READ])
    assert rotated.access_token != tokens.access_token
    assert rotated.refresh_token != tokens.refresh_token
    assert grants.load_access(tokens.access_token) is None
    assert grants.load_access(rotated.access_token).scopes == [READ]
    assert_invalid(lambda: grants.refresh("foreign-client", tokens.refresh_token))
    assert grants.load_access(rotated.access_token)
    assert_invalid(lambda: grants.refresh(CLIENT, tokens.refresh_token))
    reopened = OAuthGrants(grants.accounts, RESOURCE, clock=grants.clock)
    assert reopened.load_access(rotated.access_token) is None
    assert_invalid(lambda: reopened.refresh(CLIENT, rotated.refresh_token))


def test_refresh_load_is_repeatable_but_a_consumed_token_is_detected(grants):
    tokens = exchange(grants)
    assert grants.load_refresh(CLIENT, tokens.refresh_token)
    assert grants.load_refresh(CLIENT, tokens.refresh_token)
    rotated = grants.refresh(CLIENT, tokens.refresh_token)
    assert grants.load_refresh(CLIENT, tokens.refresh_token) is None
    assert grants.load_access(rotated.access_token) is None


def test_account_can_list_and_revoke_only_its_own_grants(grants):
    first = exchange(grants)
    second = exchange(grants)
    listed = grants.list_grants(grants.owner)
    assert len(listed) == 2
    assert all(row["workspace_id"] == grants.workspace for row in listed)
    assert first.access_token not in str(listed) and first.refresh_token not in str(
        listed
    )
    assert grants.list_grants(grants.other) == []
    grant_id = grants.load_access(first.access_token).grant_id
    with pytest.raises(PermissionDenied):
        grants.revoke_grant(grants.other, grant_id)
    grants.revoke_grant(grants.owner, grant_id)
    grants.revoke_grant(grants.owner, grant_id)  # idempotent for its owner
    assert grants.load_access(first.access_token) is None
    assert_invalid(lambda: grants.refresh(CLIENT, first.refresh_token))
    assert grants.load_access(second.access_token)


@pytest.mark.parametrize("kind", ["access_token", "refresh_token"])
def test_client_revocation_invalidates_the_family_only_for_correct_client(grants, kind):
    tokens = exchange(grants)
    grants.revoke_token("foreign", getattr(tokens, kind))
    assert grants.load_access(tokens.access_token)
    grants.revoke_token(CLIENT, getattr(tokens, kind))
    assert grants.load_access(tokens.access_token) is None
    assert_invalid(lambda: grants.refresh(CLIENT, tokens.refresh_token))
    grants.revoke_token(CLIENT, "unknown")


@pytest.mark.parametrize("operation", ["code", "refresh"])
def test_simultaneous_exchanges_mint_at_most_one_pair(grants, operation):
    raw = issue(grants).code if operation == "code" else exchange(grants).refresh_token
    barrier = Barrier(2)

    def run():
        barrier.wait()
        try:
            return (grants.exchange_code if operation == "code" else grants.refresh)(
                CLIENT, raw
            )
        except TokenError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert sum(result is not None for result in results) == 1
    # A replay revokes the winner as well; the client must obtain fresh consent.
    winner = next(result for result in results if result is not None)
    assert grants.load_access(winner.access_token) is None


@pytest.mark.parametrize("token", [None, "", "x" * 43, "é" * 43, [], "x" * 10000])
def test_untrusted_token_values_fail_closed(grants, token):
    assert grants.load_access(token) is None
    assert grants.load_code(CLIENT, token) is None
    assert grants.load_refresh(CLIENT, token) is None
    assert_invalid(lambda: grants.refresh(CLIENT, token))


def test_failed_token_insert_does_not_consume_the_code(grants):
    import sqlite3

    code = issue(grants)
    with grants.accounts.service.db() as db:
        db.execute("""CREATE TRIGGER reject_refresh BEFORE INSERT ON oauth_tokens
            WHEN NEW.kind='refresh' BEGIN
              SELECT RAISE(ABORT, 'fixture failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        grants.exchange_code(CLIENT, code.code)
    assert grants.load_code(CLIENT, code.code)
    with grants.accounts.service.db() as db:
        assert db.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0] == 0
        db.execute("DROP TRIGGER reject_refresh")
    assert grants.load_access(grants.exchange_code(CLIENT, code.code).access_token)


def test_revocation_between_code_validation_and_exchange_is_enforced(grants):
    code = issue(grants)
    assert grants.load_code(CLIENT, code.code)
    grants.revoke_grant(grants.owner, code.grant_id)
    assert_invalid(lambda: grants.exchange_code(CLIENT, code.code))


def test_access_refresh_and_browser_session_credentials_are_not_interchangeable(grants):
    session = grants.accounts._start_session(grants.owner)
    tokens = exchange(grants)
    assert grants.load_access(session.token) is None
    assert grants.load_access(tokens.refresh_token) is None
    assert_invalid(lambda: grants.refresh(CLIENT, tokens.access_token))
    assert_invalid(lambda: grants.exchange_code(CLIENT, tokens.refresh_token))
