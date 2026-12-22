"""Local credential maintenance against real stores; no hosted retention claim."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest
from mcp.server.auth.provider import TokenError

from fpmeasure import maintenance
from fpmeasure.account_links import AccountLinks
from fpmeasure.accounts import Accounts
from fpmeasure.maintenance import cleanup_credentials
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import READ, OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.service import Service

ORIGIN = "https://api.example.test"
APP = "https://app.example.test"
CLIENT = "maintenance-fixture"
CALLBACK = "http://127.0.0.1:4567/callback"
DAY = 86400


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "credentials.sqlite"
    clock = [1_800_000_000]
    accounts = Accounts(Service(path, ORIGIN), clock=lambda: clock[0])
    owner = accounts._account_for_verified_identity("https://id.example.test", "owner")[
        "id"
    ]
    workspace = accounts.create_workspace(owner, "Synthetic workspace")["id"]
    store = OAuthGrants(accounts, ORIGIN + "/mcp", clock=lambda: clock[0])
    OAuthServer(
        store,
        APP,
        [
            {
                "client_id": CLIENT,
                "client_name": "Fixture",
                "redirect_uris": [CALLBACK],
                "scope": READ,
            }
        ],
    )
    AccountLinks(
        OidcLogin(accounts, OidcConfig("https://id.example.test", "client", "secret", APP))
    )
    return SimpleNamespace(
        path=path,
        clock=clock,
        accounts=accounts,
        store=store,
        owner=owner,
        workspace=workspace,
    )


def issue(state, *, account=None, workspace=None):
    return state.store.issue_code(
        account or state.owner,
        workspace or state.workspace,
        CLIENT,
        CALLBACK,
        "v" * 43,
        [READ],
    )


def clean(state, **kwargs):
    return cleanup_credentials(state.path, now=state.clock[0], **kwargs)


def dump(path):
    with sqlite3.connect(path) as db:
        return "\n".join(db.iterdump())


def count(state, table):
    with state.accounts.service.db() as db:
        return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def add_flow(state, name, expires_at):
    with state.accounts.service.db() as db:
        db.execute(
            "INSERT INTO login_flows VALUES (?, ?, ?, ?, ?, ?)",
            (name, "binding", "provider", "nonce", "verifier", expires_at),
        )


def add_link(state, name, expires_at):
    with state.accounts.service.db() as db:
        db.execute(
            "INSERT INTO account_links VALUES (?, ?, NULL, ?)", (name, state.owner, expires_at)
        )


def add_request(state, name, expires_at, consumed_at=None):
    with state.accounts.service.db() as db:
        db.execute(
            "INSERT INTO oauth_requests VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name,
                ORIGIN,
                APP,
                CLIENT,
                "fingerprint",
                CALLBACK,
                "state",
                READ,
                "challenge",
                expires_at,
                "binding",
                state.owner,
                consumed_at,
            ),
        )


def test_default_dry_run_rolls_back_and_apply_removes_only_dead_browser_credentials(
    state,
):
    now = state.clock[0]
    sessions = [state.accounts._start_session(state.owner) for _ in range(3)]
    with state.accounts.service.db() as db:
        db.execute(
            "UPDATE account_sessions SET expires_at=? WHERE token_hash=?",
            (now, hashlib.sha256(sessions[0].token.encode()).hexdigest()),
        )
        db.execute(
            "UPDATE account_sessions SET last_seen_at=? WHERE token_hash=?",
            (
                now - Accounts.IDLE_LIFETIME,
                hashlib.sha256(sessions[1].token.encode()).hexdigest(),
            ),
        )
    add_flow(state, "expired", now)
    add_flow(state, "active", now + 1)
    add_link(state, "expired", now)
    add_link(state, "active", now + 1)
    add_request(state, "expired", now)
    add_request(state, "consumed", now + 100, now)
    add_request(state, "active", now + 1)
    before = dump(state.path)
    preview = clean(state)
    assert preview["applied"] is False
    assert preview["counts"] == {
        "login_flows": 1,
        "account_links": 1,
        "account_sessions": 2,
        "oauth_requests": 2,
        "oauth_codes": 0,
        "oauth_tokens": 0,
        "oauth_grants": 0,
        "api_keys": 0,
    }
    assert preview["affected_rows"] == 6
    assert dump(state.path) == before
    result = clean(state, apply=True)
    assert result["applied"] is True
    assert result["counts"] == preview["counts"]
    assert state.accounts.authenticate(sessions[2].token) == state.owner
    assert count(state, "login_flows") == count(state, "oauth_requests") == 1
    assert clean(state, apply=True)["affected_rows"] == 0
    assert "binding" not in json.dumps(result)
    assert state.owner not in json.dumps(result)


def test_active_authorization_code_and_token_family_survive_cleanup(state):
    pending = issue(state)
    tokens = state.store.exchange_code(CLIENT, issue(state).code)
    assert clean(state, apply=True)["affected_rows"] == 0
    assert state.store.load_code(CLIENT, pending.code)
    assert state.store.load_access(tokens.access_token)
    assert state.store.refresh(CLIENT, tokens.refresh_token)


def test_expired_consumed_code_is_retained_for_replay_revocation(state):
    code = issue(state)
    tokens = state.store.exchange_code(CLIENT, code.code)
    state.clock[0] += OAuthGrants.ACCESS_LIFETIME + 1
    current = state.store.refresh(CLIENT, tokens.refresh_token)
    assert clean(state, apply=True)["counts"]["oauth_codes"] == 0
    assert state.store.load_access(current.access_token)
    with pytest.raises(TokenError):
        state.store.exchange_code(CLIENT, code.code)
    assert state.store.load_access(current.access_token) is None
    with pytest.raises(TokenError):
        state.store.refresh(CLIENT, current.refresh_token)


def test_expired_consumed_refresh_is_retained_for_replay_revocation(state):
    tokens = state.store.exchange_code(CLIENT, issue(state).code)
    state.clock[0] += 13 * DAY
    current = state.store.refresh(CLIENT, tokens.refresh_token)
    state.clock[0] += 2 * DAY
    assert clean(state, apply=True)["counts"]["oauth_tokens"] == 2  # access tokens only
    current = state.store.refresh(CLIENT, current.refresh_token)
    assert state.store.load_access(current.access_token)
    with pytest.raises(TokenError):
        state.store.refresh(CLIENT, tokens.refresh_token)
    assert state.store.load_access(current.access_token) is None


def test_unused_expired_code_and_refresh_are_removed_without_deleting_grant_history(
    state,
):
    issue(state)
    state.store.exchange_code(CLIENT, issue(state).code)
    state.clock[0] += OAuthGrants.REFRESH_LIFETIME
    result = clean(state, apply=True)
    assert result["counts"]["oauth_codes"] == 1  # consumed code stays for replay
    assert result["counts"]["oauth_tokens"] == 2
    assert result["counts"]["oauth_grants"] == 0


@pytest.mark.parametrize("inactive", ["revoked", "expired"])
def test_dead_family_removed_before_grant_metadata_retention_expires(state, inactive):
    code = issue(state)
    state.store.exchange_code(CLIENT, code.code)
    if inactive == "revoked":
        state.store.revoke_grant(state.owner, code.grant_id)
    else:
        state.clock[0] += OAuthGrants.GRANT_LIFETIME
    result = clean(state, apply=True)
    assert result["counts"]["oauth_codes"] == 1
    assert result["counts"]["oauth_tokens"] == 2
    assert result["counts"]["oauth_grants"] == 0
    state.clock[0] += 30 * DAY - 1
    assert clean(state, apply=True)["affected_rows"] == 0
    state.clock[0] += 1
    assert clean(state, apply=True)["counts"]["oauth_grants"] == 1
    with state.accounts.service.db() as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_one_global_batch_limit_includes_children_and_grants(state):
    now = state.clock[0]
    add_flow(state, "expired", now)
    add_request(state, "expired", now)
    code = issue(state)
    state.store.exchange_code(CLIENT, code.code)
    state.store.revoke_grant(state.owner, code.grant_id)
    batches = []
    for _ in range(4):
        result = clean(state, apply=True, limit=2, retain_grants_days=0)
        batches.append(result["affected_rows"])
        assert result["batch_full"] is (result["affected_rows"] == 2)
        with state.accounts.service.db() as db:
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert batches == [2, 2, 2, 0]
    assert count(state, "oauth_grants") == 0


def test_membership_removal_epoch_and_customer_data_survive(state):
    member = state.accounts._account_for_verified_identity(
        "https://id.example.test", "member"
    )["id"]
    state.accounts.set_member(state.owner, state.workspace, member, "viewer")
    tokens = state.store.exchange_code(CLIENT, issue(state, account=member).code)
    state.accounts.remove_member(state.owner, state.workspace, member)
    state.accounts.set_member(state.owner, state.workspace, member, "viewer")
    other = state.accounts.create_workspace(state.owner, "Second workspace")["id"]
    other_tokens = state.store.exchange_code(CLIENT, issue(state, workspace=other).code)
    with state.accounts.service.db() as db:
        tables = [
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            if row[0] not in ("oauth_grants", "oauth_codes", "oauth_tokens")
        ]
        before = {
            table: [tuple(row) for row in db.execute(f"SELECT * FROM {table}")]
            for table in tables
        }
    clean(state, apply=True, retain_grants_days=0)
    with state.accounts.service.db() as db:
        assert before == {
            table: [tuple(row) for row in db.execute(f"SELECT * FROM {table}")]
            for table in tables
        }
    assert state.store.load_access(tokens.access_token) is None
    assert state.store.load_access(other_tokens.access_token)


def test_delete_failure_rolls_back_entire_batch(state):
    add_flow(state, "expired", state.clock[0])
    add_request(state, "expired", state.clock[0])
    with state.accounts.service.db() as db:
        db.execute("""CREATE TRIGGER reject_cleanup BEFORE DELETE ON oauth_requests
                      BEGIN SELECT RAISE(ABORT, 'fixture failure'); END""")
    before = dump(state.path)
    with pytest.raises(sqlite3.DatabaseError):
        clean(state, apply=True)
    assert dump(state.path) == before


def test_sql_work_budget_interrupts_and_rolls_back_slow_batch(state, monkeypatch):
    # An expensive provider-independent fixture trigger represents slow SQL work.
    # The deadline is advanced deterministically; the test itself never sleeps.
    add_flow(state, "expired", state.clock[0])
    add_request(state, "expired", state.clock[0])
    with state.accounts.service.db() as db:
        db.execute("""CREATE TRIGGER slow_cleanup BEFORE DELETE ON oauth_requests
            BEGIN SELECT sum(n) FROM (
                WITH RECURSIVE counter(n) AS (
                    SELECT 1 UNION ALL SELECT n+1 FROM counter WHERE n<10000
                ) SELECT n FROM counter
            ); END""")
    before = dump(state.path)
    ticks = iter([0, 6])
    monkeypatch.setattr(maintenance.time, "monotonic", lambda: next(ticks, 6))
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        clean(state, apply=True)
    assert dump(state.path) == before


def test_legacy_database_is_not_migrated_and_missing_path_is_not_created(tmp_path):
    path = tmp_path / "legacy.sqlite"
    Service(path, ORIGIN)
    before = dump(path)
    assert cleanup_credentials(path, apply=True)["affected_rows"] == 0
    assert dump(path) == before
    missing = tmp_path / "missing.sqlite"
    with pytest.raises((OSError, sqlite3.DatabaseError)):
        cleanup_credentials(missing, apply=True)
    assert not missing.exists()


def test_partial_oauth_schema_fails_without_committing_other_deletions(state):
    add_flow(state, "expired", state.clock[0])
    with state.accounts.service.db() as db:
        db.execute("DROP TABLE oauth_tokens")
    before = dump(state.path)
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        clean(state, apply=True)
    assert dump(state.path) == before


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 0},
        {"limit": 5001},
        {"limit": True},
        {"limit": 1.5},
        {"retain_grants_days": -1},
        {"retain_grants_days": 366},
        {"retain_grants_days": False},
        {"apply": "yes"},
    ],
)
def test_invalid_options_fail_before_writing(state, options):
    before = dump(state.path)
    with pytest.raises(ValueError):
        clean(state, **options)
    assert dump(state.path) == before


def test_cli_defaults_to_preview_then_applies_one_batch_without_disclosing_credentials(
    state,
):
    add_flow(state, "fixture-private-state", 1)
    cmd = [sys.executable, "-m", "fpmeasure.maintenance", "--db", str(state.path)]
    before = dump(state.path)
    preview = subprocess.run(cmd, capture_output=True, text=True, check=True)
    assert json.loads(preview.stdout)["applied"] is False
    assert json.loads(preview.stdout)["counts"]["login_flows"] == 1
    assert "fixture-private-state" not in preview.stdout + preview.stderr
    assert dump(state.path) == before
    applied = subprocess.run(
        cmd + ["--apply"], capture_output=True, text=True, check=True
    )
    assert json.loads(applied.stdout)["applied"] is True
    assert count(state, "login_flows") == 0
    rejected = subprocess.run(cmd + ["--limit", "0"], capture_output=True, text=True)
    assert rejected.returncode != 0


# Scheduled cleanup: dead credentials must not wait for an operator.

def test_cleanup_config_validation():
    config = maintenance.CleanupConfig.from_config({})
    assert (config.interval_seconds, config.retain_grants_days, config.limit) == (86400, 30, 500)
    for bad in (None, {"interval_seconds": 60}, {"retain_grants_days": 400}, {"limit": 0},
                {"limit": True}, {"extra": 1}):
        with pytest.raises(ValueError, match="cleanup"):
            maintenance.CleanupConfig.from_config(bad)


def test_cleanup_runtime_applies_one_batch_and_logs_counts_only(state):
    issue(state)
    state.store.exchange_code(CLIENT, issue(state).code)
    state.clock[0] += OAuthGrants.REFRESH_LIFETIME
    lines = []
    runtime = maintenance.CleanupRuntime(
        state.accounts.service, maintenance.CleanupConfig.from_config({}),
        clock=lambda: state.clock[0], log=lines.append)
    line = runtime.step()
    assert line == {"event": "credential_cleanup", "status": "ok", "deleted": 3, "batch_full": False}
    assert lines == [line]
    assert clean(state)["affected_rows"] == 0  # committed, nothing left


def test_cleanup_runtime_never_raises(state, monkeypatch):
    def explode(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(maintenance, "cleanup_credentials", explode)
    lines = []
    runtime = maintenance.CleanupRuntime(
        state.accounts.service, maintenance.CleanupConfig.from_config({}), log=lines.append)
    runtime.start()
    assert runtime.stop(timeout=5) is True
    assert lines == [{"event": "credential_cleanup", "status": "error", "error": "OperationalError"}]


def test_service_main_runs_configured_cleanup_during_the_app_lifespan(state, monkeypatch):
    import uvicorn
    from starlette.testclient import TestClient

    from fpmeasure.server import main

    issue(state)
    state.store.exchange_code(CLIENT, issue(state).code)
    state.clock[0] += OAuthGrants.REFRESH_LIFETIME
    real_now = state.clock[0]
    monkeypatch.setattr(maintenance.time, "time", lambda: real_now)
    seen = []

    def serve(app, **kwargs):
        with TestClient(app):
            seen.append(clean(state)["affected_rows"])

    monkeypatch.setattr(uvicorn, "run", serve)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-service"])
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps({
        "db_path": str(state.path),
        "public_url": ORIGIN,
        "credentials": {"fixture-bearer-key": state.workspace},
        "credential_cleanup": {},
    }))
    main()
    assert seen == [0]
