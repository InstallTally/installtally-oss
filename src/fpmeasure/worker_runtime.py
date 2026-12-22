"""Explicit same-volume Google Play scheduling, with observable leased ownership.

Heartbeats describe the worker, not report freshness or provider availability.
No HTTP handler starts work or accepts credentials. One bounded batch runs per
interval; shutdown drains its current attempt without claiming another job.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs
from fpmeasure.sync_worker import ConfigurationError, prepare, run_batch


def read_status(db, product_id, source_id, *, now=None):
    """Read within the caller's already-authorized source transaction; no DDL."""
    empty = {
        "state": "not_configured",
        "last_heartbeat_at": None,
        "next_run_at": None,
        "error_code": None,
    }
    tables = {
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND "
            "name IN ('provider_workers','provider_worker_sources')"
        )
    }
    if len(tables) != 2:
        return empty
    row = db.execute(
        "SELECT w.* FROM provider_workers w JOIN provider_worker_sources s "
        "ON s.worker_name=w.name AND s.owner_hash=w.owner_hash "
        "WHERE s.product_id=? AND s.source_id=?",
        (product_id, source_id),
    ).fetchone()
    if row is None:
        return empty
    state = row["state"]
    if state != "stopped" and row["lease_until"] <= (
        time.time() if now is None else now
    ):
        state = "stale"
    return {
        "state": state,
        "last_heartbeat_at": row["heartbeat_at"],
        "next_run_at": row["next_run_at"] if state in {"waiting", "error"} else None,
        "error_code": row["error_code"],
    }


class OwnershipLost(Exception):
    pass


class RuntimeWorker:
    LEASE_SECONDS = 180
    HEARTBEAT_SECONDS = 30

    @classmethod
    def from_connections(cls, connections, *, interval_seconds=300, max_jobs=12):
        """Explicit trusted composition for customer-owned encrypted sources."""
        if type(interval_seconds) is not int or not 60 <= interval_seconds <= 3600:
            raise ConfigurationError()
        obj = cls(
            connections.service,
            None,
            interval_seconds,
            lambda _: connections.worker_plan(max_jobs=max_jobs),
            connections.clock,
        )
        obj._load()
        return obj

    @classmethod
    def from_config(cls, service, config, *, loader=prepare, clock=time.time):
        if (
            not isinstance(config, dict)
            or set(config) - {"config_file", "interval_seconds"}
            or not isinstance(config.get("config_file"), str)
            or not Path(config["config_file"]).is_absolute()
        ):
            raise ConfigurationError()
        interval = config.get("interval_seconds", 300)
        if type(interval) is not int or not 60 <= interval <= 3600:
            raise ConfigurationError()
        obj = cls(service, Path(config["config_file"]), interval, loader, clock)
        obj._load()  # all credentials and bindings preflight before schema writes
        return obj

    def __init__(self, service, config_file, interval, loader, clock):
        self.service, self.config_file = service, config_file
        self.interval, self.loader, self.clock = interval, loader, clock
        try:
            info = Path(service.db_path).stat()
            self._identity = (info.st_dev, info.st_ino)
        except OSError:
            raise ConfigurationError() from None
        self._owner = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
        self._stop = threading.Event()
        self._cycle = threading.Lock()
        self._thread = None
        self._initialized = False

    def _check_db(self):
        try:
            path = Path(self.service.db_path)
            info = path.stat()
            if path.is_symlink() or (info.st_dev, info.st_ino) != self._identity:
                raise ConfigurationError()
        except OSError:
            raise ConfigurationError() from None

    def _load(self):
        self._check_db()
        plan = self.loader(self.config_file)
        try:
            same = Path(plan.db_path).samefile(self.service.db_path)
        except OSError:
            same = False
        if not same or plan.public_url.rstrip("/") != self.service.public_url.rstrip(
            "/"
        ):
            raise ConfigurationError()
        return plan

    @contextmanager
    def _db(self):
        self._check_db()
        # Keep shutdown/status writes bounded even if another process holds a lock.
        db = sqlite3.connect(self.service.db_path, timeout=0.25)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _initialize(self):
        if self._initialized:
            return
        SyncJobs(StoreReports(self.service))
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS provider_workers (
                name TEXT PRIMARY KEY CHECK(name='google_play'),
                owner_hash TEXT NOT NULL, lease_until INTEGER NOT NULL,
                heartbeat_at INTEGER NOT NULL, state TEXT NOT NULL,
                next_run_at INTEGER, error_code TEXT
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS provider_worker_sources (
                product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                worker_name TEXT NOT NULL REFERENCES provider_workers(name),
                owner_hash TEXT NOT NULL, PRIMARY KEY(product_id,source_id),
                FOREIGN KEY(product_id,source_id)
                    REFERENCES provider_sources(product_id,source_id)
            )""")
        self._initialized = True

    def _claim(self):
        now = int(self.clock())
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM provider_workers WHERE name='google_play'"
            ).fetchone()
            if row and row["owner_hash"] != self._owner and row["lease_until"] > now:
                return False
            db.execute(
                """INSERT INTO provider_workers
                VALUES ('google_play',?,?,?,'running',NULL,NULL)
                ON CONFLICT(name) DO UPDATE SET owner_hash=excluded.owner_hash,
                lease_until=excluded.lease_until, heartbeat_at=excluded.heartbeat_at,
                state='running', next_run_at=NULL, error_code=NULL""",
                (self._owner, now + self.LEASE_SECONDS, now),
            )
        return True

    def _heartbeat(self):
        now = int(self.clock())
        with self._db() as db:
            changed = db.execute(
                "UPDATE provider_workers SET heartbeat_at=?,lease_until=? "
                "WHERE name='google_play' AND owner_hash=? AND lease_until>?",
                (now, now + self.LEASE_SECONDS, self._owner, now),
            ).rowcount
        if not changed:
            raise OwnershipLost()

    def _state(self, state, *, error=None, next_run=None):
        if not self._initialized:
            return
        with self._db() as db:
            # A previous owner may never overwrite a replacement's observations.
            db.execute(
                "UPDATE provider_workers SET state=?,error_code=?,next_run_at=?, "
                "lease_until=CASE WHEN ?='stopped' THEN 0 ELSE lease_until END "
                "WHERE name='google_play' AND owner_hash=?",
                (state, error, next_run, state, self._owner),
            )

    def _source(self, source, status):
        if status["status"] not in {"scheduled", "disabled"}:
            return
        with self._db() as db:
            db.execute(
                "INSERT OR REPLACE INTO provider_worker_sources "
                "SELECT ?,?,name,owner_hash FROM provider_workers "
                "WHERE name='google_play' AND owner_hash=? AND lease_until>?",
                (source.product_id, source.source_id, self._owner, int(self.clock())),
            )

    def _select_sources(self, plan):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM provider_workers WHERE name='google_play' "
                "AND owner_hash=? AND lease_until>?",
                (self._owner, int(self.clock())),
            ).fetchone():
                raise OwnershipLost()
            db.execute(
                "DELETE FROM provider_worker_sources WHERE worker_name='google_play'"
            )
            # Replace the selection atomically. Existing sources must not briefly
            # appear unconfigured while the next batch rechecks bindings/queues.
            for source in plan.sources:
                db.execute(
                    "INSERT INTO provider_worker_sources "
                    "SELECT product_id,source_id,'google_play',? FROM provider_sources "
                    "WHERE product_id=? AND source_id=?",
                    (self._owner, source.product_id, source.source_id),
                )

    def step(self):
        """One non-waiting cycle, also used for deterministic acceptance tests."""
        if self._stop.is_set():
            return {"status": "stopped", "attempted": 0}
        if not self._cycle.acquire(blocking=False):
            return {"status": "busy", "attempted": 0}
        try:
            error = None
            try:
                plan = self._load()
            except ConfigurationError:
                if not self._initialized:
                    raise
                error = "configuration"
            if error is None:
                self._initialize()
            if not self._claim():
                return {"status": "standby", "attempted": 0}
            if error:
                raise ConfigurationError()
            self._select_sources(plan)
            result = run_batch(
                plan,
                clock=self.clock,
                should_stop=self._stop.is_set,
                on_progress=self._heartbeat,
                on_source=self._source,
            )
            self._state(
                "stopping" if self._stop.is_set() else "waiting",
                next_run=None
                if self._stop.is_set()
                else int(self.clock()) + self.interval,
            )
            return result
        except OwnershipLost:
            return {"status": "standby", "attempted": 0}
        except (ConfigurationError, sqlite3.Error) as exc:
            code = "configuration" if isinstance(exc, ConfigurationError) else "storage"
            return self._error(code)
        except Exception:
            # Never propagate provider/config exception text into logs or the UI.
            return self._error("internal")
        finally:
            self._cycle.release()

    def _error(self, code):
        try:
            self._state("error", error=code, next_run=int(self.clock()) + self.interval)
        except (ConfigurationError, sqlite3.Error):
            pass  # persisted heartbeat expires; do not fabricate a healthy state
        return {"status": "error", "error_code": code}

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Worker lifecycle already started or stopped")
        self._load()  # reject a config that changed between construction and startup
        self._thread = threading.Thread(
            target=self._run, name="fpmeasure-play-worker", daemon=True
        )
        self._thread.start()

    def _run(self):
        try:
            while not self._stop.is_set():
                self.step()
                deadline = time.monotonic() + self.interval
                while not self._stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or self._stop.wait(
                        min(remaining, self.HEARTBEAT_SECONDS)
                    ):
                        break
                    try:
                        self._heartbeat()
                    except (OwnershipLost, ConfigurationError, sqlite3.Error):
                        pass
        finally:
            try:
                self._state("stopped")
            except (ConfigurationError, sqlite3.Error):
                pass

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout=2):
        self._stop.set()
        try:
            self._state("stopping" if self.is_alive() else "stopped")
        except (ConfigurationError, sqlite3.Error):
            pass
        if self._thread is not None:
            self._thread.join(timeout)
        if not self.is_alive():
            # The thread may finish between is_alive() and the stopping write.
            try:
                self._state("stopped")
            except (ConfigurationError, sqlite3.Error):
                pass
        return not self.is_alive()
