"""Public, data-free view of background work for outside monitoring.

Reports only fixed state words: whether the newest scheduled snapshot is fresh,
the lease state of each worker configured in this process, and whether any
source of that store imported a report recently. No error codes,
customer, product, source or provider details leave the service.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

WORKER_TABLES = {"google_play": "provider_workers", "app_store": "app_store_worker"}
IMPORT_TABLES = {"google_play": "provider_sync_jobs", "app_store": "app_store_sync_jobs"}
# Play refreshes every report daily; Apple publishes daily. Allow half a day of slack.
IMPORT_STALE_SECONDS = 36 * 3600
KNOWN_STATES = {"running", "waiting", "stopping", "stopped", "error"}
HEALTHY_STATES = {"running", "waiting"}
BACKUP_SLACK_SECONDS = 2 * 3600  # the runtime checks hourly; allow one missed check


def _worker_state(db, name, now):
    table = WORKER_TABLES[name]
    if not _table_exists(db, table):
        return "missing"
    row = db.execute(
        f"SELECT state, lease_until FROM {table} WHERE name=?", (name,)  # table from a fixed map
    ).fetchone()
    if row is None:
        return "missing"
    state, lease_until = row
    if state not in KNOWN_STATES:
        return "unknown"
    if state != "stopped" and lease_until <= now:
        return "stale"
    return state


def _table_exists(db, table):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _import_state(db, name, now):
    """Systemic signal: stale only when no source of this store imported lately.
    A single customer's provider problem stays in that customer's source status."""
    table = IMPORT_TABLES[name]
    if not _table_exists(db, table):
        return "pending"
    newest = db.execute(f"SELECT MAX(last_success_at) FROM {table}").fetchone()[0]  # fixed map
    if newest is None:
        return "pending"
    return "fresh" if now - newest <= IMPORT_STALE_SECONDS else "stale"


def operations_status(db_path, *, workers, backups, now=None):
    moment = time.time() if now is None else now
    if backups is None:
        backup_state = "not_configured"
    else:
        newest = backups.newest(moment)
        limit = backups.config.interval_seconds + BACKUP_SLACK_SECONDS
        backup_state = "fresh" if newest is not None and moment - newest <= limit else "stale"
    states, imports = {}, {}
    if workers:
        try:
            db = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                for name in workers:
                    states[name] = _worker_state(db, name, moment)
                    imports[name] = _import_state(db, name, moment)
            finally:
                db.close()
        except sqlite3.Error:
            states = {name: "unknown" for name in workers}
            imports = {name: "unknown" for name in workers}
    healthy = (
        backup_state != "stale"
        and all(s in HEALTHY_STATES for s in states.values())
        and all(s in ("fresh", "pending") for s in imports.values())
    )
    return {
        "status": "ok" if healthy else "attention",
        "backups": backup_state,
        "workers": states,
        "imports": imports,
    }
