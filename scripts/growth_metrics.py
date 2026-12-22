"""Read-only growth counts from the production database, no personal data.

Run inside the API container as the service user:
    railway ssh --service attribution -- "echo <b64 of this file> | base64 -d | setpriv --reuid=10001 --regid=10001 --clear-groups python3 -"
Prints one JSON line with counts only.
"""

import json
import sqlite3
import time

db = sqlite3.connect("file:/data/fpmeasure.sqlite?mode=ro", uri=True)
week = int(time.time()) - 7 * 86400


def count(sql, *args):
    try:
        return db.execute(sql, args).fetchone()[0]
    except sqlite3.Error:
        return None


print(json.dumps({
    "accounts": count("SELECT COUNT(*) FROM accounts"),
    "accounts_last_7_days": count("SELECT COUNT(*) FROM accounts WHERE created_at >= ?", week),
    "workspaces": count("SELECT COUNT(*) FROM workspaces"),
    "apps": count("SELECT COUNT(*) FROM products WHERE archived=0"),
    "links": count("SELECT COUNT(*) FROM links WHERE archived=0 AND test_mode=0"),
    "google_play_sources": count("SELECT COUNT(*) FROM provider_sources WHERE enabled=1"),
    "app_store_sources": count("SELECT COUNT(*) FROM app_store_sources WHERE enabled=1"),
    "oauth_grants_by_client": dict(db.execute("SELECT client_id, COUNT(*) FROM oauth_grants GROUP BY client_id").fetchall()),
    "active_oauth_grants": count("SELECT COUNT(*) FROM oauth_grants WHERE revoked_at IS NULL AND expires_at > ?", int(time.time())),
}, sort_keys=True))
