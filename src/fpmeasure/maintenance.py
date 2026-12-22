"""Credential retention for the host's existing database.

One bounded transaction per invocation; the CLI is dry-run by default. The
optional `CleanupRuntime` applies one batch per interval inside the service so
dead sessions, codes and tokens do not wait for an operator. No customer
endpoint, automatic schema initialization, audit pruning, VACUUM or backup
deletion.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
import threading
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from fpmeasure.accounts import Accounts

DAY = 86400


def cleanup_credentials(
    db_path, *, apply=False, limit=500, retain_grants_days=30, now=None
):
    """Preview or delete at most `limit` rows, including children and parents.

    Consumed codes and refresh tokens are replay evidence until the grant dies.
    Membership-removal audit records are never touched. Retain inactive grant
    and API key metadata for the configured number of days after revocation or expiry.
    Dry-run performs the same deletes under a write lock, then rolls them back.
    """
    if type(apply) is not bool:
        raise ValueError("apply must be a boolean")
    if type(limit) is not int or not 1 <= limit <= 5000:
        raise ValueError("limit must be an integer from 1 to 5000")
    if type(retain_grants_days) is not int or not 0 <= retain_grants_days <= 365:
        raise ValueError("retain_grants_days must be an integer from 0 to 365")
    timestamp = int(time.time()) if now is None else now
    if type(timestamp) is not int or not 0 <= timestamp < 2**63:
        raise ValueError("now must be a nonnegative Unix timestamp")

    dead_grant = """grant_id IN (
        SELECT id FROM oauth_grants WHERE revoked_at IS NOT NULL OR expires_at<=?
    )"""
    cutoff = timestamp - retain_grants_days * DAY
    # Table names and predicates are internal constants, never caller SQL.
    operations = [
        ("login_flows", "expires_at<=?", (timestamp,)),
        ("account_links", "expires_at<=?", (timestamp,)),
        (
            "account_sessions",
            "expires_at<=? OR last_seen_at<=?",
            (timestamp, timestamp - Accounts.IDLE_LIFETIME),
        ),
        ("oauth_requests", "expires_at<=? OR consumed_at IS NOT NULL", (timestamp,)),
        (
            "oauth_codes",
            f"(consumed_at IS NULL AND expires_at<=?) OR {dead_grant}",
            (timestamp, timestamp),
        ),
        (
            "oauth_tokens",
            f"""(kind='access' AND (expires_at<=? OR consumed_at IS NOT NULL))
            OR (kind='refresh' AND consumed_at IS NULL AND expires_at<=?)
            OR {dead_grant}""",
            (timestamp, timestamp, timestamp),
        ),
        (
            "oauth_grants",
            """(revoked_at<=? OR expires_at<=?)
            AND NOT EXISTS (SELECT 1 FROM oauth_codes WHERE grant_id=oauth_grants.id)
            AND NOT EXISTS (
                SELECT 1 FROM oauth_tokens WHERE grant_id=oauth_grants.id)""",
            (cutoff, cutoff),
        ),
        ("api_keys", "revoked_at<=? OR expires_at<=?", (cutoff, cutoff)),
    ]
    counts = {table: 0 for table, _, _ in operations}
    # mode=rw prevents typo paths from creating an empty, apparently successful DB.
    uri = Path(db_path).resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        deadline = time.monotonic() + 5
        db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
        try:
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            oauth = {"oauth_grants", "oauth_codes", "oauth_tokens"}
            if tables & oauth and not oauth <= tables:
                raise ValueError("Incomplete OAuth schema; no cleanup applied")
            remaining = limit
            for table, predicate, values in operations:
                if table not in tables or remaining == 0:
                    continue
                result = db.execute(
                    f"DELETE FROM {table} WHERE rowid IN ("
                    f"SELECT rowid FROM {table} WHERE {predicate} "
                    "ORDER BY rowid LIMIT ?)",
                    (*values, remaining),
                )
                counts[table] = result.rowcount
                remaining -= result.rowcount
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
    return {
        "applied": apply,
        "counts": counts,
        "affected_rows": limit - remaining,
        "limit": limit,
        # Conservative hint: an exactly full batch need not mean more work exists.
        "batch_full": remaining == 0,
        "retain_grants_days": retain_grants_days,
    }


def _bounded(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError()
    return value


@dataclass(frozen=True)
class CleanupConfig:
    interval_seconds: int = 86400
    retain_grants_days: int = 30
    limit: int = 500

    @classmethod
    def from_config(cls, config):
        try:
            if not isinstance(config, dict) or set(config) - {
                "interval_seconds", "retain_grants_days", "limit"
            }:
                raise ValueError()
            return cls(
                _bounded(config.get("interval_seconds", 86400), 3600, 7 * DAY),
                _bounded(config.get("retain_grants_days", 30), 0, 365),
                _bounded(config.get("limit", 500), 1, 5000),
            )
        except (ValueError, TypeError):
            raise ValueError("Invalid credential cleanup configuration") from None


def _print(line):
    print(json.dumps(line, separators=(",", ":")), flush=True)


class CleanupRuntime:
    """Applies one bounded cleanup batch at start-up and then once per interval."""

    def __init__(self, service, config, *, clock=None, log=_print):
        self.service, self.config, self.log = service, config, log
        self.clock = clock
        self._stop = threading.Event()
        self._thread = None

    def step(self):
        """One batch; never raises, so neither start-up nor the thread can die."""
        try:
            now = int(self.clock()) if self.clock is not None else int(time.time())
            result = cleanup_credentials(
                self.service.db_path,
                apply=True,
                limit=self.config.limit,
                retain_grants_days=self.config.retain_grants_days,
                now=now,
            )
            line = {
                "event": "credential_cleanup",
                "status": "ok",
                "deleted": result["affected_rows"],
                "batch_full": result["batch_full"],
            }
        except Exception as error:  # noqa: BLE001 - logged by type, never with data
            line = {"event": "credential_cleanup", "status": "error", "error": type(error).__name__}
        try:
            self.log(line)
        except Exception:  # noqa: BLE001 - a broken log stream must not stop cleanup
            pass
        return line

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Cleanup runtime already started or stopped")
        self.step()
        self._thread = threading.Thread(target=self._run, name="fpmeasure-credential-cleanup", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.wait(self.config.interval_seconds):
            self.step()

    def stop(self, timeout=2):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Existing local SQLite database")
    parser.add_argument(
        "--apply", action="store_true", help="Commit; default is dry-run"
    )
    parser.add_argument("--limit", type=int, default=500, help="Total rows, 1–5000")
    parser.add_argument("--retain-grants-days", type=int, default=30, help="0–365 days")
    args = parser.parse_args(argv)
    try:
        result = cleanup_credentials(
            args.db,
            apply=args.apply,
            limit=args.limit,
            retain_grants_days=args.retain_grants_days,
        )
    except (OSError, sqlite3.Error, ValueError):
        # Do not echo paths, SQL rows or database-trigger messages into job logs.
        parser.exit(
            1,
            "Credential cleanup failed; no batch was committed. "
            "Check the database, schema and options.\n",
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
