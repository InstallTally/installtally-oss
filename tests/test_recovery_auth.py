"""Offline restore quarantine: invalidate credentials without changing customer data."""

import json
import sqlite3
import subprocess
import sys

import pytest
from mcp.server.auth.provider import TokenError
from test_maintenance import CLIENT, add_flow, add_link, add_request, dump, issue
from test_maintenance import state as state

from fpmeasure.accounts import AccountError


def recover(state, **kwargs):
    from fpmeasure.recovery_auth import invalidate_restored_auth

    return invalidate_restored_auth(state.path, **({"now": state.clock[0]} | kwargs))


def cli(state, *args):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "fpmeasure.recovery_auth",
            "--db",
            str(state.path),
            *args,
        ],
        capture_output=True,
        text=True,
    )


def test_cli_preview_then_explicit_quarantined_apply(state):
    session = state.accounts._start_session(state.owner)
    tokens = state.store.exchange_code(CLIENT, issue(state).code)
    before = dump(state.path)
    preview = cli(state)
    assert preview.returncode == 0, preview.stderr
    result = json.loads(preview.stdout)
    assert result["applied"] is False
    assert result["counts"]["account_sessions"] == 1
    assert result["counts"]["oauth_grants"] == 1
    assert dump(state.path) == before
    refused = cli(state, "--apply")
    assert refused.returncode != 0
    assert dump(state.path) == before
    applied = cli(state, "--apply", "--quarantined")
    assert applied.returncode == 0, applied.stderr
    assert json.loads(applied.stdout)["applied"] is True
    with pytest.raises(AccountError):
        state.accounts.authenticate(session.token)
    assert state.store.load_access(tokens.access_token) is None
    for secret in [
        session.token,
        tokens.access_token,
        tokens.refresh_token,
        str(state.path),
        state.owner,
    ]:
        assert (
            secret
            not in preview.stdout
            + preview.stderr
            + applied.stdout
            + applied.stderr
            + refused.stderr
        )


def test_all_accounts_workspaces_resources_and_inflight_credentials_are_invalidated(
    state,
):
    accounts = state.accounts
    other = accounts._account_for_verified_identity("https://id.example.test", "other")[
        "id"
    ]
    workspace = accounts.create_workspace(other, "Other workspace")["id"]
    sessions = [accounts._start_session(account) for account in [state.owner, other]]
    pending = [issue(state), issue(state, account=other, workspace=workspace)]
    tokens = [
        state.store.exchange_code(
            CLIENT, issue(state, account=account, workspace=ws).code
        )
        for account, ws in [(state.owner, state.workspace), (other, workspace)]
    ]
    already_revoked = issue(state)
    state.store.revoke_grant(state.owner, already_revoked.grant_id)
    state.clock[0] += 10
    # OAuth resources other than /mcp must not escape a database-wide reset.
    with accounts.service.db() as db:
        db.execute(
            "UPDATE oauth_grants SET resource=? WHERE id=?",
            ("https://other.example.test/mcp", pending[1].grant_id),
        )
    add_flow(state, "pending-login", state.clock[0] + 100)
    add_link(state, "pending-link", state.clock[0] + 100)
    add_request(state, "pending-consent", state.clock[0] + 100)
    before = dump(state.path)
    preview = recover(state)
    assert preview["counts"] == {
        "account_sessions": 2,
        "login_flows": 1,
        "account_links": 1,
        "oauth_requests": 1,
        "oauth_grants": 4,
        "api_keys": 0,
    }
    assert dump(state.path) == before
    result = recover(state, apply=True, quarantined=True)
    assert result["counts"] == preview["counts"]
    for session in sessions:
        with pytest.raises(AccountError):
            accounts.authenticate(session.token)
    for token in tokens:
        assert state.store.load_access(token.access_token) is None
        with pytest.raises(TokenError):
            state.store.refresh(CLIENT, token.refresh_token)
    with pytest.raises(TokenError):
        state.store.exchange_code(CLIENT, pending[0].code)
    with accounts.service.db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM oauth_grants WHERE revoked_at IS NULL"
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT revoked_at FROM oauth_grants WHERE id=?",
                (already_revoked.grant_id,),
            ).fetchone()[0]
            == state.clock[0] - 10
        )
        assert db.execute("SELECT count(*) FROM oauth_codes").fetchone()[0] == 5
        assert db.execute("SELECT count(*) FROM oauth_tokens").fetchone()[0] == 4
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert not any(recover(state, apply=True, quarantined=True)["counts"].values())
    # Reset is a point-in-time invalidation, not a permanent account lockout.
    fresh = accounts._start_session(state.owner)
    assert accounts.authenticate(fresh.token) == state.owner
    new_tokens = state.store.exchange_code(CLIENT, issue(state).code)
    assert state.store.load_access(new_tokens.access_token)


def test_customer_rows_schema_audit_and_provider_material_are_preserved(state):
    state.accounts._start_session(state.owner)
    state.store.exchange_code(CLIENT, issue(state).code)
    service = state.accounts.service
    service.create_product(
        state.workspace,
        "recovery-app",
        "Recovery app",
        android_package="com.example.recovery",
    )
    with service.db() as db:
        db.execute(
            "CREATE TABLE fixture_provider_vault (id TEXT PRIMARY KEY, ciphertext BLOB)"
        )
        db.execute(
            "INSERT INTO fixture_provider_vault VALUES ('fixture', ?)",
            (b"encrypted-material",),
        )

    def retained():
        with service.db() as db:
            tables = [
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
                if row[0]
                not in {
                    "account_sessions",
                    "login_flows",
                    "oauth_requests",
                    "oauth_grants",
                }
            ]
            return {
                "schema": list(db.execute("SELECT * FROM sqlite_master ORDER BY name")),
                "rows": {
                    table: list(db.execute(f'SELECT * FROM "{table}" ORDER BY rowid'))
                    for table in tables
                },
            }

    before = retained()
    recover(state, apply=True, quarantined=True)
    assert retained() == before


def test_failure_rolls_back_every_invalidation(state):
    state.accounts._start_session(state.owner)
    issue(state)
    add_flow(state, "pending", state.clock[0] + 10)
    with state.accounts.service.db() as db:
        db.execute("""CREATE TRIGGER reject_recovery BEFORE UPDATE ON oauth_grants
                      BEGIN SELECT RAISE(ABORT, 'private-trigger-secret'); END""")
    before = dump(state.path)
    with pytest.raises(sqlite3.DatabaseError):
        recover(state, apply=True, quarantined=True)
    assert dump(state.path) == before
    failed = cli(state, "--apply", "--quarantined")
    assert failed.returncode == 1
    assert not failed.stdout
    assert "private-trigger-secret" not in failed.stderr
    assert str(state.path) not in failed.stderr
    assert dump(state.path) == before


@pytest.mark.parametrize(
    "table",
    ["accounts", "account_sessions", "oauth_codes", "oauth_tokens", "oauth_grants"],
)
def test_partial_schema_is_refused_without_changes(state, table):
    with sqlite3.connect(state.path) as db:
        db.execute(f"DROP TABLE {table}")
    before = dump(state.path)
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        recover(state, apply=True, quarantined=True)
    assert dump(state.path) == before


def test_lock_failure_does_not_partially_reset(state):
    state.accounts._start_session(state.owner)
    before = dump(state.path)
    with sqlite3.connect(state.path) as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            recover(state, apply=True, quarantined=True)
    assert dump(state.path) == before


def test_sql_budget_failure_rolls_back(state, monkeypatch):
    from fpmeasure import recovery_auth

    state.accounts._start_session(state.owner)
    issue(state)
    with state.accounts.service.db() as db:
        db.execute("""CREATE TRIGGER slow_recovery BEFORE UPDATE ON oauth_grants
            BEGIN SELECT sum(n) FROM (
                WITH RECURSIVE counter(n) AS (
                    SELECT 1 UNION ALL SELECT n+1 FROM counter WHERE n<10000
                ) SELECT n FROM counter
            ); END""")
    before = dump(state.path)
    ticks = iter([0, 6])
    monkeypatch.setattr(recovery_auth.time, "monotonic", lambda: next(ticks, 6))
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        recover(state, apply=True, quarantined=True)
    assert dump(state.path) == before


def test_accounts_without_optional_oidc_oauth_can_be_reset(state):
    session = state.accounts._start_session(state.owner)
    with sqlite3.connect(state.path) as db:
        for table in [
            "oauth_requests",
            "oauth_tokens",
            "oauth_codes",
            "oauth_grants",
            "login_flows",
            "account_links",
        ]:
            db.execute(f"DROP TABLE {table}")
    assert recover(state, apply=True, quarantined=True)["counts"] == {
        "account_sessions": 1,
        "login_flows": 0,
        "account_links": 0,
        "oauth_requests": 0,
        "oauth_grants": 0,
        "api_keys": 0,
    }
    with pytest.raises(AccountError):
        state.accounts.authenticate(session.token)


def test_optional_credential_view_is_refused_rather_than_silently_skipped(state):
    add_flow(state, "pending-login", state.clock[0] + 100)
    with sqlite3.connect(state.path) as db:
        db.execute("ALTER TABLE login_flows RENAME TO restored_flows")
        db.execute("CREATE VIEW login_flows AS SELECT * FROM restored_flows")
    before = dump(state.path)
    with pytest.raises(ValueError):
        recover(state, apply=True, quarantined=True)
    assert dump(state.path) == before


@pytest.mark.parametrize("table", ["account_sessions", "oauth_grants"])
def test_trigger_cannot_silently_leave_old_credentials_usable(state, table):
    state.accounts._start_session(state.owner)
    issue(state)
    operation = "UPDATE" if table == "oauth_grants" else "DELETE"
    with sqlite3.connect(state.path) as db:
        db.execute(f"""CREATE TRIGGER skip_recovery BEFORE {operation} ON {table}
                       BEGIN SELECT RAISE(IGNORE); END""")
    before = dump(state.path)
    with pytest.raises(ValueError):
        recover(state, apply=True, quarantined=True)
    assert dump(state.path) == before


def test_empty_but_incompatible_credential_schema_is_refused(state):
    with sqlite3.connect(state.path) as db:
        db.execute("ALTER TABLE oauth_codes RENAME COLUMN consumed_at TO incompatible")
    before = dump(state.path)
    with pytest.raises(ValueError):
        recover(state, apply=True, quarantined=True)
    assert dump(state.path) == before


def test_missing_or_legacy_database_is_not_created_or_migrated(tmp_path):
    from fpmeasure.recovery_auth import invalidate_restored_auth
    from fpmeasure.service import Service

    missing = tmp_path / "missing.sqlite"
    with pytest.raises((OSError, sqlite3.DatabaseError)):
        invalidate_restored_auth(missing, apply=True, quarantined=True)
    assert not missing.exists()
    legacy = tmp_path / "legacy.sqlite"
    Service(legacy, "https://api.example.test")
    before = dump(legacy)
    with pytest.raises(ValueError):
        invalidate_restored_auth(legacy, apply=True, quarantined=True)
    assert dump(legacy) == before


@pytest.mark.parametrize(
    "options",
    [
        {"apply": True},
        {"apply": "yes"},
        {"quarantined": "yes"},
        {"now": -1},
        {"now": True},
        {"now": 1.5},
        {"now": 2**63},
    ],
)
def test_invalid_options_do_not_change_database(state, options):
    before = dump(state.path)
    with pytest.raises(ValueError):
        recover(state, **options)
    assert dump(state.path) == before
