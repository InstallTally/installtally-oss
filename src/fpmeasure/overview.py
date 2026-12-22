"""Does data arrive for each app, and through which day?

One read-only line per provider for the customer panel. It reports fixed state
and reason words, never error details. Reading it changes nothing.
"""

import json
import time

# Play re-imports daily, Apple and Meta are checked hourly. Allow half a day of slack.
STALE_SECONDS = 36 * 3600
NOT_READY = {"report_not_ready", "not_ready"}
REASONS = {
    "permission": "access",
    "permission_denied": "access",
    "authentication": "key",
    "credential_configuration": "key",
    "api_disabled": "access",
}


def _one(db, sql, *values):
    return db.execute(sql, values).fetchone()


def _line(provider, state, through=None, reason=None):
    return {"provider": provider, "state": state, "through": through, "reason": reason}


def _worker_stopped(row, now):
    return row is not None and (row["state"] == "stopped" or row["lease_until"] <= now)


def _judge(provider, *, enabled, through, error, stopped, last_success, since, now):
    """The rules shared by every provider, most urgent first."""
    if not enabled:
        return _line(provider, "paused", through)
    if error is not None and error not in NOT_READY:
        return _line(provider, "attention", through, REASONS.get(error, "import"))
    if stopped or now - max(last_success or 0, since) > STALE_SECONDS:
        return _line(provider, "attention", through, "stopped")
    return _line(provider, "ok" if through else "waiting", through)


def _google_play(db, product_id, now):
    sources = db.execute("SELECT * FROM provider_sources WHERE product_id=?", (product_id,)).fetchall()
    if not sources:
        return _line("google_play", "not_connected")
    ids = [s["source_id"] for s in sources if s["enabled"]]
    marks = ",".join("?" * len(ids))
    job = _one(
        db,
        f"SELECT state, error_code FROM provider_sync_jobs WHERE product_id=? AND source_id IN ({marks}) "
        "ORDER BY updated_at DESC LIMIT 1", product_id, *ids)
    worker = _one(
        db,
        "SELECT w.state, w.lease_until FROM provider_workers w JOIN provider_worker_sources s "
        "ON s.worker_name=w.name AND s.owner_hash=w.owner_hash "
        f"WHERE s.product_id=? AND s.source_id IN ({marks}) LIMIT 1", product_id, *ids)
    return _judge(
        "google_play",
        enabled=bool(ids),
        through=_one(db, "SELECT MAX(day) FROM provider_report_rows WHERE product_id=?", product_id)[0],
        error=job["error_code"] if job and job["state"] == "failed" else None,
        stopped=_worker_stopped(worker, now),
        last_success=_one(
            db,
            f"SELECT MAX(last_success_at) FROM provider_sync_jobs WHERE product_id=? AND source_id IN ({marks})",
            product_id, *ids)[0],
        since=max((s["created_at"] for s in sources), default=0),
        now=now,
    )


def _app_store(db, tables, product_id, now):
    sources = db.execute("SELECT * FROM app_store_sources WHERE product_id=?", (product_id,)).fetchall()
    if not sources:
        return _line("app_store", "not_connected")
    # The same day as the report page: the chosen daily source or Apple's own totals.
    daily = _one(
        db,
        "SELECT MAX(p.period_start) FROM app_store_periods p JOIN app_store_sources s USING(product_id, source_id) "
        "WHERE p.product_id=? AND s.granularity='DAILY' GROUP BY p.source_id "
        "ORDER BY s.variant='detailed' DESC, MAX(p.period_start) DESC LIMIT 1", product_id)
    days = [daily[0]] if daily else []
    if "app_store_total_days" in tables:
        days.append(_one(
            db, "SELECT MAX(day) FROM app_store_total_days WHERE product_id=? AND family='downloads_total'",
            product_id)[0])
    ids = [s["source_id"] for s in sources if s["enabled"]]
    marks = ",".join("?" * len(ids))
    checks = db.execute(
        f"SELECT state, error_code, last_success_at FROM app_store_sync_state WHERE product_id=? AND source_id IN ({marks})",
        (product_id, *ids)).fetchall()
    job = _one(
        db,
        f"SELECT state, error_code FROM app_store_sync_jobs WHERE product_id=? AND source_id IN ({marks}) "
        "ORDER BY updated_at DESC LIMIT 1", product_id, *ids)
    errors = [c["error_code"] or "internal" for c in checks if c["state"] == "error"]
    if job and job["state"] == "failed":
        errors.append(job["error_code"] or "internal")
    return _judge(
        "app_store",
        enabled=bool(ids),
        through=max((day for day in days if day), default=None),
        error=next((e for e in errors if e not in NOT_READY), None),
        stopped=_worker_stopped(_one(db, "SELECT state, lease_until FROM app_store_worker WHERE name='app_store'"), now),
        last_success=max((c["last_success_at"] or 0 for c in checks), default=0),
        since=max((s["created_at"] for s in sources), default=0),
        now=now,
    )


def _meta_ads(db, product_id, now):
    row = _one(db, "SELECT * FROM meta_ad_connections WHERE product_id=?", product_id)
    if row is None:
        return _line("meta_ads", "not_connected")
    status = row["last_status"]
    return _judge(
        "meta_ads",
        enabled=True,
        through=_one(db, "SELECT MAX(day) FROM spend WHERE product_id=? AND source='meta_ads'", product_id)[0],
        error=None if status in (None, "ok") else status,
        stopped=False,
        last_success=row["last_sync_at"],
        since=row["updated_at"],
        now=now,
    )


def _google_analytics(db, tables, product_id, now):
    """An optional source: an app without it lacks nothing, so it has no line."""
    row = _one(db, "SELECT * FROM analytics_connections WHERE product_id=? AND connected=1", product_id) \
        if "analytics_connections" in tables else None
    if row is None:
        return []
    found = _one(db, "SELECT 1 FROM analytics_first_opens WHERE product_id=? AND users>0", product_id)
    return [_judge(
        "google_analytics",
        enabled=True,
        through=row["through"] if found else None,
        error=None if row["last_status"] in (None, "ok") else row["last_status"],
        stopped=False,
        last_success=row["last_sync_at"],
        since=row["updated_at"],
        now=now,
    )]


def _revenuecat(db, tables, product_id, now, config):
    """An optional source like Google Analytics: listed only once it is connected."""
    row = _one(db, "SELECT * FROM revenuecat_connections WHERE product_id=? AND ciphertext IS NOT NULL", product_id) \
        if {"revenuecat_connections", "revenuecat_proceeds"} <= tables else None
    if row is None:
        return []
    found = _one(db, "SELECT 1 FROM revenuecat_proceeds WHERE product_id=? AND proceeds>0", product_id)
    if {"revenuecat_ios_sync", "revenuecat_ios_proceeds"} <= tables:
        ios = _one(db, "SELECT * FROM revenuecat_ios_sync WHERE product_id=? AND revision=?", product_id, row["revision"])
        if ios:
            ios_found = _one(db, "SELECT 1 FROM revenuecat_ios_proceeds WHERE product_id=? AND proceeds<>0", product_id)
            if not config.get("android_package") or ios["last_status"] not in (None, "ok") or (
                row["last_status"] in (None, "ok") and ios_found and (not found or (ios["through"] or "") < (row["through"] or ""))
            ):
                row = dict(row) | dict(ios)
                found = ios_found
    status = {"auth": "authentication", "not_found": "permission"}.get(row["last_status"], row["last_status"])
    return [_judge(
        "revenuecat",
        enabled=True,
        through=row["through"] if found else None,
        error=None if status in (None, "ok") else status,
        stopped=False,
        last_success=row["last_sync_at"],
        since=row["updated_at"],
        now=now,
    )]


def _connections(db, tables, product_id, config, meta_ads, now):
    """A feature that was never used has no tables yet, so it is not connected."""
    wanted = [
        ("google_play", config.get("android_package"),
         {"provider_sources", "provider_report_rows", "provider_sync_jobs", "provider_workers", "provider_worker_sources"},
         lambda: _google_play(db, product_id, now)),
        ("app_store", config.get("ios_app_id"),
         {"app_store_sources", "app_store_periods", "app_store_sync_jobs", "app_store_worker", "app_store_sync_state"},
         lambda: _app_store(db, tables, product_id, now)),
        ("meta_ads", meta_ads, {"meta_ad_connections"}, lambda: _meta_ads(db, product_id, now)),
    ]
    return [
        read() if needed <= tables else _line(provider, "not_connected")
        for provider, shown, needed, read in wanted
        if shown
    ] + _google_analytics(db, tables, product_id, now) + _revenuecat(db, tables, product_id, now, config)


def overview(accounts, account_id, *, meta_ads=False, now=None):
    """Every workspace of this account with its apps and their data sources."""
    now = int(time.time() if now is None else now)
    workspaces = accounts.list_workspaces(account_id)
    with accounts.service.db() as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {
            "workspaces": [
                {
                    "id": workspace["id"],
                    "name": workspace["name"],
                    "role": workspace["role"],
                    "products": [
                        {
                            "id": product["id"],
                            "name": product["name"],
                            "links": product["links"],
                            "connections": _connections(
                                db, tables, product["id"], json.loads(product["config"]), meta_ads, now),
                        }
                        for product in db.execute(
                            "SELECT p.id, p.name, p.config, (SELECT COUNT(*) FROM links l WHERE l.product_id=p.id "
                            "AND l.archived=0 AND l.test_mode=0) links FROM products p "
                            "WHERE p.workspace=? AND p.archived=0 ORDER BY p.created_at, p.id",
                            (workspace["id"],),
                        ).fetchall()
                    ],
                }
                for workspace in workspaces
            ]
        }
