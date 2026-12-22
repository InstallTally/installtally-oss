"""Invalidate restored sessions, OAuth grants and API keys in an offline database.

Operator-only, database-wide and dry-run by default. Stop public traffic and
workers before applying. Reconcile memberships and provider access separately.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path


def invalidate_restored_auth(db_path, *, apply=False, quarantined=False, now=None):
    """Atomically invalidate all restored sessions, grants and API keys, retaining history.

    `quarantined` is an operator assertion, not an automatic traffic/worker check.
    Preview executes the same SQL and rolls back. No schema initialization,
    provider calls, customer-data deletion or legacy bearer rotation occurs.
    """
    if type(apply) is not bool or type(quarantined) is not bool:
        raise ValueError("apply and quarantined must be booleans")
    if apply and not quarantined:
        raise ValueError("Apply requires an explicit quarantine assertion")
    timestamp = int(time.time()) if now is None else now
    if type(timestamp) is not int or not 0 <= timestamp < 2**63:
        raise ValueError("now must be a nonnegative Unix timestamp")

    counts = dict.fromkeys(
        [
            "account_sessions",
            "login_flows",
            "account_links",
            "oauth_requests",
            "oauth_grants",
            "api_keys",
        ],
        0,
    )
    uri = Path(db_path).resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        deadline = time.monotonic() + 5
        db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
        try:
            objects = dict(
                db.execute(
                    "SELECT name,type FROM sqlite_master WHERE type IN ('table','view')"
                )
            )
            tables = {name for name, kind in objects.items() if kind == "table"}
            core = {
                "accounts",
                "account_identities",
                "workspaces",
                "memberships",
                "account_sessions",
                "account_audit",
            }
            oauth = {"oauth_grants", "oauth_codes", "oauth_tokens"}
            if not core <= tables:
                raise ValueError("Existing complete account schema required")
            if (tables & (oauth | {"oauth_requests"})) and not oauth <= tables:
                raise ValueError("Incomplete OAuth schema")
            # Validate the credential structures even when they contain no rows.
            columns = {
                "account_sessions": {
                    "token_hash",
                    "csrf_hash",
                    "account_id",
                    "created_at",
                    "expires_at",
                    "last_seen_at",
                },
                "login_flows": {
                    "state_hash",
                    "binding_hash",
                    "provider_key",
                    "nonce",
                    "verifier",
                    "expires_at",
                },
                "account_links": {"key_hash", "actor_id", "owner_id", "expires_at"},
                "oauth_requests": {
                    "request_hash",
                    "issuer",
                    "app_origin",
                    "client_id",
                    "client_fingerprint",
                    "redirect_uri",
                    "state",
                    "scopes",
                    "challenge",
                    "expires_at",
                    "binding_hash",
                    "account_id",
                    "consumed_at",
                },
                "oauth_grants": {
                    "id",
                    "account_id",
                    "workspace_id",
                    "client_id",
                    "resource",
                    "scopes",
                    "membership_epoch",
                    "created_at",
                    "expires_at",
                    "revoked_at",
                },
                "oauth_grant_workspaces": {
                    "grant_id",
                    "workspace_id",
                    "membership_epoch",
                    "added_at",
                    "removed_at",
                },
                "oauth_codes": {
                    "code_hash",
                    "grant_id",
                    "redirect_uri",
                    "challenge",
                    "expires_at",
                    "consumed_at",
                },
                "oauth_tokens": {
                    "token_hash",
                    "grant_id",
                    "kind",
                    "scopes",
                    "expires_at",
                    "consumed_at",
                },
                "api_keys": {
                    "id",
                    "account_id",
                    "workspace_id",
                    "access",
                    "key_hash",
                    "membership_epoch",
                    "expires_at",
                    "revoked_at",
                },
            }
            for table, required in columns.items():
                if table in objects and objects[table] != "table":
                    raise ValueError("Credential structures must be tables")
                if table in tables and not required <= {
                    row[1] for row in db.execute(f"PRAGMA table_info({table})")
                }:
                    raise ValueError("Unsupported credential schema")
            for table in [
                "account_sessions",
                "login_flows",
                "account_links",
                "oauth_requests",
            ]:
                if table in tables:
                    counts[table] = db.execute(f"DELETE FROM {table}").rowcount
            revocable = ("oauth_grants", "api_keys")
            for table in revocable:
                if table in tables:
                    counts[table] = db.execute(
                        f"UPDATE {table} SET revoked_at=? WHERE revoked_at IS NULL",
                        (timestamp,),
                    ).rowcount
            # A trigger must not silently skip/reset an intended invalidation.
            for table in counts:
                if table not in tables:
                    continue
                predicate = (
                    " WHERE revoked_at IS NULL" if table in revocable else ""
                )
                if db.execute(f"SELECT 1 FROM {table}{predicate} LIMIT 1").fetchone():
                    raise ValueError("Credential invalidation incomplete")
            if apply:
                db.commit()
            else:
                db.rollback()
        except BaseException:
            db.set_progress_handler(None, 0)
            db.rollback()
            raise
        finally:
            db.set_progress_handler(None, 0)
    return {"applied": apply, "scope": "all_accounts", "counts": counts}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Existing restored SQLite database")
    parser.add_argument(
        "--apply", action="store_true", help="Commit; default is dry-run"
    )
    parser.add_argument(
        "--quarantined",
        action="store_true",
        help="Assert public traffic and workers are stopped; required with --apply",
    )
    args = parser.parse_args(argv)
    try:
        result = invalidate_restored_auth(
            args.db, apply=args.apply, quarantined=args.quarantined
        )
    except (OSError, sqlite3.Error, ValueError):
        parser.exit(
            1,
            "Restored-auth invalidation failed; no changes committed. "
            "Check the existing database/schema and options; --apply requires "
            "--quarantined after stopping traffic and workers.\n",
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
