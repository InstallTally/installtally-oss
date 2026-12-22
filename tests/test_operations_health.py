"""Background work must be visible from outside without exposing any data."""

import sqlite3
from datetime import datetime, timezone

from starlette.testclient import TestClient

from fpmeasure.backups import BackupConfig, BackupRuntime
from fpmeasure.operations_status import operations_status
from fpmeasure.server import create_app
from fpmeasure.service import Service

ORIGIN = "https://api.example.test"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc).timestamp()


def service_at(tmp_path):
    return Service(tmp_path / "service.sqlite", ORIGIN)


def backups_for(service, tmp_path, *stamps):
    directory = tmp_path / "backups"
    directory.mkdir(exist_ok=True)
    for stamp in stamps:
        (directory / f"fpmeasure-{stamp}.sqlite").write_bytes(b"x")
    return BackupRuntime(service, BackupConfig.from_config({"dir": str(directory)}), log=lambda line: None)


def add_worker(service, table, state, lease_until):
    db = sqlite3.connect(service.db_path)
    if table == "provider_workers":
        db.execute("CREATE TABLE IF NOT EXISTS provider_workers (name TEXT PRIMARY KEY, owner_hash TEXT NOT NULL, "
                   "lease_until INTEGER NOT NULL, heartbeat_at INTEGER NOT NULL, state TEXT NOT NULL, "
                   "next_run_at INTEGER, error_code TEXT)")
        db.execute("INSERT INTO provider_workers VALUES ('google_play','h',?,?,?,NULL,'internal')",
                   (lease_until, NOW - 10, state))
    else:
        db.execute("CREATE TABLE IF NOT EXISTS app_store_worker (name TEXT PRIMARY KEY, owner_hash TEXT NOT NULL, "
                   "lease_until INTEGER NOT NULL, heartbeat_at INTEGER NOT NULL, state TEXT NOT NULL, "
                   "next_run_at INTEGER, error_code TEXT, sequence INTEGER NOT NULL)")
        db.execute("INSERT INTO app_store_worker VALUES ('app_store','h',?,?,?,NULL,'internal',0)",
                   (lease_until, NOW - 10, state))
    db.commit()
    db.close()


def test_nothing_configured_is_ok(tmp_path):
    service = service_at(tmp_path)
    assert operations_status(service.db_path, workers=(), backups=None, now=NOW) == {
        "status": "ok", "backups": "not_configured", "workers": {}, "imports": {},
    }


def test_backup_freshness_follows_the_configured_interval(tmp_path):
    service = service_at(tmp_path)
    fresh = backups_for(service, tmp_path, "20261128T130000Z")  # 23 hours old
    assert operations_status(service.db_path, workers=(), backups=fresh, now=NOW)["backups"] == "fresh"
    late = operations_status(service.db_path, workers=(), backups=fresh, now=NOW + 4 * 3600)
    assert late == {"status": "attention", "backups": "stale", "workers": {}, "imports": {}}


def test_no_snapshot_yet_is_stale(tmp_path):
    service = service_at(tmp_path)
    empty = backups_for(service, tmp_path)
    assert operations_status(service.db_path, workers=(), backups=empty, now=NOW)["backups"] == "stale"


def test_worker_states_and_expired_leases(tmp_path):
    service = service_at(tmp_path)
    add_worker(service, "provider_workers", "waiting", NOW + 120)
    add_worker(service, "app_store_worker", "waiting", NOW - 1)
    result = operations_status(service.db_path, workers=("google_play", "app_store"), backups=None, now=NOW)
    assert result["status"] == "attention"
    assert result["backups"] == "not_configured"
    assert result["workers"] == {"google_play": "waiting", "app_store": "stale"}


def test_worker_error_and_missing_rows_need_attention(tmp_path):
    service = service_at(tmp_path)
    add_worker(service, "provider_workers", "error", NOW + 120)
    result = operations_status(service.db_path, workers=("google_play", "app_store"), backups=None, now=NOW)
    assert result["workers"] == {"google_play": "error", "app_store": "missing"}
    assert result["status"] == "attention"


def test_unknown_states_are_not_echoed(tmp_path):
    service = service_at(tmp_path)
    add_worker(service, "provider_workers", "<script>", NOW + 120)
    result = operations_status(service.db_path, workers=("google_play",), backups=None, now=NOW)
    assert result["workers"] == {"google_play": "unknown"}


def test_route_reports_configured_background_work_without_sign_in(tmp_path):
    service = service_at(tmp_path)
    runtime = backups_for(service, tmp_path)
    app = create_app(service, {"synthetic-test-token": "owner"}, workers=[runtime])
    client = TestClient(app, base_url=ORIGIN)
    response = client.get("/health/operations")
    assert response.status_code == 200
    body = response.json()
    assert body["backups"] == "stale"  # no snapshot yet; lifespan did not run
    assert body["workers"] == {}
    assert set(body) == {"status", "backups", "workers", "imports"}


def add_import(service, table, last_success_at):
    db = sqlite3.connect(service.db_path)
    db.execute(f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY, last_success_at INTEGER)")
    db.execute(f"INSERT INTO {table}(last_success_at) VALUES (?)", (last_success_at,))
    db.commit()
    db.close()


def test_imports_are_fresh_while_any_source_succeeded_recently(tmp_path):
    service = service_at(tmp_path)
    add_worker(service, "provider_workers", "waiting", NOW + 120)
    add_worker(service, "app_store_worker", "waiting", NOW + 120)
    add_import(service, "provider_sync_jobs", NOW - 40 * 3600)  # one old source
    add_import(service, "provider_sync_jobs", NOW - 20 * 3600)  # another recent
    add_import(service, "app_store_sync_jobs", None)  # pending first report
    result = operations_status(service.db_path, workers=("google_play", "app_store"), backups=None, now=NOW)
    assert result["imports"] == {"google_play": "fresh", "app_store": "pending"}
    assert result["status"] == "ok"


def test_imports_stop_is_attention(tmp_path):
    service = service_at(tmp_path)
    add_worker(service, "provider_workers", "waiting", NOW + 120)
    add_import(service, "provider_sync_jobs", NOW - 37 * 3600)
    result = operations_status(service.db_path, workers=("google_play",), backups=None, now=NOW)
    assert result["imports"] == {"google_play": "stale"}
    assert result["status"] == "attention"


def test_imports_without_any_job_table_are_pending(tmp_path):
    service = service_at(tmp_path)
    add_worker(service, "provider_workers", "waiting", NOW + 120)
    result = operations_status(service.db_path, workers=("google_play",), backups=None, now=NOW)
    assert result["imports"] == {"google_play": "pending"}
    assert result["status"] == "ok"
