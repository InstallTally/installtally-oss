"""Opt-in same-volume Apple discovery/import with durable status and ownership."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import anyio

from fpmeasure.app_store_connections import AppleConnections, AppleCredentialKeys
from fpmeasure.app_store_jobs import ERRORS, AppleJobs, LeaseLost
from fpmeasure.connectors.app_store_download import AppleDownloadError
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import _integer


@dataclass(frozen=True)
class AppleWorkerConfig:
    keys: AppleCredentialKeys = field(repr=False)
    interval_seconds: int = 300
    discovery_seconds: int = 3600
    max_sources: int = 10
    max_jobs: int = 12

    @classmethod
    def from_config(cls, config):
        try:
            if not isinstance(config, dict) or set(config) - {
                "encryption",
                "interval_seconds",
                "discovery_seconds",
                "max_sources",
                "max_jobs",
            }:
                raise ValueError()
            keys = AppleCredentialKeys.from_config(config.get("encryption"))
            return cls(
                keys,
                _integer(config.get("interval_seconds", 300), 60, 3600),
                _integer(config.get("discovery_seconds", 3600), 60, 86400),
                _integer(config.get("max_sources", 10), 1, 100),
                _integer(config.get("max_jobs", 12), 1, 100),
            )
        except (ValueError, TypeError):
            raise ValueError("Invalid customer App Store configuration") from None


class OwnershipLost(LeaseLost):
    pass


def read_status(db, product_id, source_id, *, now=None):
    """No DDL; the caller must already have authorized this source/product."""
    empty = dict(
        worker=dict(
            state="not_configured",
            last_heartbeat_at=None,
            next_run_at=None,
            error_code=None,
        ),
        discovery=dict(
            state="not_configured",
            last_started_at=None,
            last_finished_at=None,
            last_success_at=None,
            next_discovery_at=None,
            instance_count=None,
            error_code=None,
        ),
    )
    tables = {
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
            "('app_store_worker','app_store_sync_state')"
        )
    }
    if len(tables) != 2:
        return empty
    worker = db.execute(
        "SELECT * FROM app_store_worker WHERE name='app_store'"
    ).fetchone()
    if worker is None:
        return empty
    now = time.time() if now is None else now
    worker_state = worker["state"]
    if worker_state != "stopped" and worker["lease_until"] <= now:
        worker_state = "stale"
    result = empty | {
        "worker": dict(
            state=worker_state,
            last_heartbeat_at=worker["heartbeat_at"],
            next_run_at=worker["next_run_at"]
            if worker_state in {"waiting", "error"}
            else None,
            error_code=worker["error_code"],
        )
    }
    source = db.execute(
        "SELECT s.enabled,s.binding_revision,c.ciphertext FROM app_store_sources s "
        "LEFT JOIN app_store_credentials c USING(product_id,source_id) "
        "WHERE s.product_id=? AND s.source_id=?",
        (product_id, source_id),
    ).fetchone()
    row = db.execute(
        "SELECT * FROM app_store_sync_state WHERE product_id=? AND source_id=?",
        (product_id, source_id),
    ).fetchone()
    if source is None:
        return empty
    state = (
        "disconnected"
        if source["ciphertext"] is None
        else "paused"
        if not source["enabled"]
        else "pending"
    )
    if (
        state != "pending"
        or row is None
        or row["binding_revision"] != source["binding_revision"]
    ):
        result["discovery"] = empty["discovery"] | {"state": state}
        return result
    discovery = {
        k: row[k]
        for k in (
            "state",
            "last_started_at",
            "last_finished_at",
            "last_success_at",
            "next_discovery_at",
            "instance_count",
            "error_code",
        )
    }
    if row["state"] == "discovering" and (
        row["discovery_owner"] != worker["owner_hash"]
        or worker_state in {"stale", "stopped"}
    ):
        discovery["state"] = "interrupted"
    result["discovery"] = discovery
    return result


class AppleRuntime:
    LEASE_SECONDS = 180
    HEARTBEAT_SECONDS = 30
    CYCLE_SECONDS = 120

    @classmethod
    def from_connections(
        cls,
        connections,
        *,
        interval_seconds=300,
        discovery_seconds=3600,
        max_sources=10,
        max_jobs=12,
    ):
        if not isinstance(connections, AppleConnections):
            raise ValueError("Apple runtime requires customer credential custody")
        return cls(
            connections,
            _integer(interval_seconds, 60, 3600),
            _integer(discovery_seconds, 60, 86400),
            _integer(max_sources, 1, 100),
            _integer(max_jobs, 1, 100),
        )

    def __init__(self, connections, interval, discovery_seconds, max_sources, max_jobs):
        self.connections, self.service, self.clock = (
            connections,
            connections.service,
            connections.clock,
        )
        self.interval, self.discovery_seconds = interval, discovery_seconds
        self.max_sources, self.max_jobs = max_sources, max_jobs
        info = Path(self.service.db_path).stat()
        self._identity = (info.st_dev, info.st_ino)
        self._owner = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
        self._stop, self._cycle = threading.Event(), threading.Lock()
        self._thread, self._initialized = None, False
        self.jobs = AppleJobs(
            connections.reports,
            clock=self.clock,
            initialize=False,
            write_guard=self._require_owner,
        )
        self._check_db()

    def _check_db(self):
        try:
            path = Path(self.service.db_path)
            info = path.stat()
            if path.is_symlink() or (info.st_dev, info.st_ino) != self._identity:
                raise ValueError()
        except (OSError, ValueError):
            raise ValueError("Invalid Apple worker database") from None

    @contextmanager
    def _db(self):
        self._check_db()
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
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS app_store_worker (
                name TEXT NOT NULL PRIMARY KEY CHECK(name='app_store'),
                owner_hash TEXT NOT NULL, lease_until INTEGER NOT NULL,
                heartbeat_at INTEGER NOT NULL, state TEXT NOT NULL,
                next_run_at INTEGER, error_code TEXT, sequence INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS app_store_sync_state (
                product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                binding_revision INTEGER NOT NULL,
                last_selected_seq INTEGER NOT NULL, last_job_seq INTEGER NOT NULL,
                state TEXT NOT NULL, discovery_owner TEXT,
                last_started_at INTEGER, last_finished_at INTEGER,
                last_success_at INTEGER, next_discovery_at INTEGER NOT NULL,
                instance_count INTEGER, error_code TEXT,
                PRIMARY KEY(product_id,source_id),
                FOREIGN KEY(product_id,source_id)
                    REFERENCES app_store_sources(product_id,source_id)
            )""")
            layouts = {
                "app_store_worker": (
                    "name owner_hash lease_until heartbeat_at state "
                    "next_run_at error_code sequence"
                ),
                "app_store_sync_state": (
                    "product_id source_id binding_revision last_selected_seq "
                    "last_job_seq state discovery_owner last_started_at "
                    "last_finished_at last_success_at next_discovery_at "
                    "instance_count error_code"
                ),
            }
            nullable = {
                "next_run_at",
                "error_code",
                "discovery_owner",
                "last_started_at",
                "last_finished_at",
                "last_success_at",
                "instance_count",
            }
            text_columns = {
                "name",
                "owner_hash",
                "state",
                "error_code",
                "product_id",
                "source_id",
                "discovery_owner",
            }
            for table, layout in layouts.items():
                info = db.execute(f"PRAGMA table_info({table})").fetchall()
                expected_pk = (
                    ["name"]
                    if table == "app_store_worker"
                    else ["product_id", "source_id"]
                )
                if (
                    [r[1] for r in info] != layout.split()
                    or [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
                    != expected_pk
                    or any(
                        r[2] != ("TEXT" if r[1] in text_columns else "INTEGER")
                        or bool(r[3]) != (r[1] not in nullable)
                        for r in info
                    )
                ):
                    raise sqlite3.DatabaseError("Incompatible Apple runtime schema")
            foreign = db.execute(
                "PRAGMA foreign_key_list(app_store_sync_state)"
            ).fetchall()
            if (
                len(foreign) != 2
                or len({r[0] for r in foreign}) != 1
                or [(r[2], r[3], r[4]) for r in sorted(foreign, key=lambda r: r[1])]
                != [("app_store_sources", k, k) for k in ("product_id", "source_id")]
                or any(
                    tuple(r[5:8]) != ("NO ACTION", "NO ACTION", "NONE") for r in foreign
                )
            ):
                raise sqlite3.DatabaseError("Incompatible Apple runtime schema")
        self._initialized = True

    def _require_owner(self, db):
        self._check_db()
        if not db.execute(
            "SELECT 1 FROM app_store_worker WHERE name='app_store' "
            "AND owner_hash=? AND lease_until>?",
            (self._owner, int(self.clock())),
        ).fetchone():
            raise OwnershipLost("Apple worker ownership lost")

    def _claim(self):
        now = int(self.clock())
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM app_store_worker WHERE name='app_store'"
            ).fetchone()
            if row and row["owner_hash"] != self._owner and row["lease_until"] > now:
                return False
            db.execute(
                "INSERT INTO app_store_worker VALUES "
                "('app_store',?,?,?,'running',NULL,NULL,0) ON CONFLICT(name) "
                "DO UPDATE SET owner_hash=excluded.owner_hash,"
                "lease_until=excluded.lease_until,heartbeat_at=excluded.heartbeat_at,"
                "state='running',next_run_at=NULL,error_code=NULL",
                (self._owner, now + self.LEASE_SECONDS, now),
            )
            return True

    def _heartbeat(self):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_owner(db)
            now = int(self.clock())
            db.execute(
                "UPDATE app_store_worker SET heartbeat_at=?,lease_until=? "
                "WHERE name='app_store'",
                (now, now + self.LEASE_SECONDS),
            )

    def _state(self, state, error=None):
        if not self._initialized:
            return
        with self._db() as db:
            db.execute(
                "UPDATE app_store_worker SET state=?,error_code=?,next_run_at=?,"
                "lease_until=CASE WHEN ?='stopped' THEN 0 ELSE lease_until END "
                "WHERE name='app_store' AND owner_hash=?",
                (
                    state,
                    error,
                    int(self.clock()) + self.interval
                    if state in {"waiting", "error"}
                    else None,
                    state,
                    self._owner,
                ),
            )

    def _register(self):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_owner(db)
            rows = db.execute(
                "SELECT s.product_id,s.source_id,s.binding_revision "
                "FROM app_store_sources s "
                "JOIN app_store_credentials c USING(product_id,source_id) "
                "JOIN products p ON p.id=s.product_id AND p.workspace=c.workspace "
                "WHERE s.enabled=1 AND c.ciphertext IS NOT NULL AND p.archived=0 "
                "ORDER BY s.product_id,s.source_id LIMIT ?",
                (self.connections.MAX_CONNECTIONS + 1,),
            ).fetchall()
            if len(rows) > self.connections.MAX_CONNECTIONS:
                raise ValueError("Apple source capacity exceeded")
            for row in rows:
                db.execute(
                    "INSERT INTO app_store_sync_state VALUES "
                    "(?,?,?,0,0,'pending',NULL,NULL,NULL,NULL,0,NULL,NULL) "
                    "ON CONFLICT(product_id,source_id) DO UPDATE SET "
                    "binding_revision=excluded.binding_revision,state='pending',"
                    "discovery_owner=NULL,last_started_at=NULL,last_finished_at=NULL,"
                    "last_success_at=NULL,next_discovery_at=0,instance_count=NULL,"
                    "error_code=NULL WHERE "
                    "app_store_sync_state.binding_revision<>excluded.binding_revision",
                    tuple(row),
                )

    def _sequence(self, db):
        db.execute(
            "UPDATE app_store_worker SET sequence=sequence+1 WHERE name='app_store'"
        )
        return db.execute(
            "SELECT sequence FROM app_store_worker WHERE name='app_store'"
        ).fetchone()[0]

    def _next(self, visited):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_owner(db)
            rows = db.execute(
                "SELECT c.workspace,s.product_id,s.source_id,t.last_job_seq "
                "FROM app_store_sources s "
                "JOIN app_store_credentials c USING(product_id,source_id) "
                "JOIN app_store_sync_state t USING(product_id,source_id) "
                "JOIN products p ON p.id=s.product_id AND p.workspace=c.workspace "
                "WHERE s.enabled=1 AND c.ciphertext IS NOT NULL AND p.archived=0 "
                "ORDER BY t.last_selected_seq,s.product_id,s.source_id LIMIT ?",
                (self.connections.MAX_CONNECTIONS,),
            ).fetchall()
            row = next((r for r in rows if (r[1], r[2]) not in visited), None)
            if row is None:
                return None
            db.execute(
                "UPDATE app_store_sync_state SET last_selected_seq=? "
                "WHERE product_id=? AND source_id=?",
                (self._sequence(db), row[1], row[2]),
            )
            return dict(row)

    def _begin_discovery(self, authority):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_owner(db)
            self.connections._current(
                authority.workspace,
                authority.product_id,
                authority.source_id,
                authority.credential_revision,
                authority.binding_revision,
            )
            row = db.execute(
                "SELECT * FROM app_store_sync_state WHERE product_id=? AND source_id=?",
                (authority.product_id, authority.source_id),
            ).fetchone()
            if row is None or row["binding_revision"] != authority.binding_revision:
                raise ServiceError("Apple source authority changed")
            now = int(self.clock())
            if row["state"] != "discovering" and row["next_discovery_at"] > now:
                return False
            db.execute(
                "UPDATE app_store_sync_state SET state='discovering',"
                "discovery_owner=?,last_started_at=?,next_discovery_at=?,"
                "error_code=NULL WHERE product_id=? AND source_id=?",
                (
                    self._owner,
                    now,
                    now + self.discovery_seconds,
                    authority.product_id,
                    authority.source_id,
                ),
            )
            return True

    def _finish_discovery(self, authority, *, count=None, error=None):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_owner(db)
            source = db.execute(
                "SELECT enabled,binding_revision FROM app_store_sources "
                "WHERE product_id=? AND source_id=?",
                (authority.product_id, authority.source_id),
            ).fetchone()
            if (
                not source
                or not source["enabled"]
                or source["binding_revision"] != authority.binding_revision
            ):
                return
            now = int(self.clock())
            db.execute(
                "UPDATE app_store_sync_state SET state=?,last_finished_at=?,"
                "last_success_at=CASE WHEN ? IS NULL THEN ? ELSE last_success_at END,"
                "next_discovery_at=?,"
                "instance_count=CASE WHEN ? IS NULL THEN ? ELSE instance_count END,"
                "error_code=? WHERE product_id=? AND source_id=? "
                "AND binding_revision=? AND discovery_owner=?",
                (
                    "error" if error else "ready",
                    now,
                    error,
                    now,
                    now + self.discovery_seconds,
                    error,
                    count,
                    error,
                    authority.product_id,
                    authority.source_id,
                    authority.binding_revision,
                    self._owner,
                ),
            )

    def _touch_job(self, authority):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_owner(db)
            db.execute(
                "UPDATE app_store_sync_state SET last_job_seq=? "
                "WHERE product_id=? AND source_id=?",
                (self._sequence(db), authority.product_id, authority.source_id),
            )

    async def _batch(self):
        self._register()
        result = dict(
            status="batch_finished", selected=0, discovered=0, attempted=0, results=[]
        )
        started = time.monotonic()
        deadline = started + self.CYCLE_SECONDS
        # Leave time for queued imports even when discovery is slow. Deadlines
        # prevent starting another operation; an in-flight bounded read drains.
        discovery_deadline = started + self.CYCLE_SECONDS / 2
        visited, active = set(), []

        def stopped():
            return self._stop.is_set() or time.monotonic() >= deadline

        for _ in range(self.max_sources):
            if stopped() or time.monotonic() >= discovery_deadline:
                break
            self._heartbeat()
            selected = self._next(visited)
            if selected is None:
                break
            visited.add((selected["product_id"], selected["source_id"]))
            result["selected"] += 1
            authority = None
            try:
                authority = self.connections.worker_source(
                    selected["workspace"], selected["product_id"], selected["source_id"]
                )
                due = self._begin_discovery(authority)
                # Known instances can progress while a new listing is unavailable.
                # Fetch still validates the complete provider chain and authority.
                active.append((selected["last_job_seq"], authority))
                if due:
                    jobs = await self.jobs.discover(
                        authority.downloader,
                        authority.workspace,
                        authority.product_id,
                        authority.source_id,
                        expected_binding_revision=authority.binding_revision,
                    )
                    self._heartbeat()
                    self._finish_discovery(authority, count=len(jobs))
                    result["discovered"] += 1
            except (OwnershipLost, sqlite3.Error):
                raise
            except Exception as exc:
                code = (
                    exc.code
                    if isinstance(exc, AppleDownloadError) and exc.code in ERRORS
                    else "source_changed"
                    if isinstance(exc, ServiceError)
                    else "storage"
                    if isinstance(exc, sqlite3.Error)
                    else "internal"
                )
                if authority is not None:
                    self._finish_discovery(authority, error=code)
                elif not isinstance(exc, ServiceError):
                    raise
        active.sort(key=lambda item: (item[0], item[1].product_id, item[1].source_id))
        while active and result["attempted"] < self.max_jobs and not stopped():
            for entry in list(active):
                if stopped() or result["attempted"] >= self.max_jobs:
                    break
                authority = entry[1]
                self._heartbeat()
                self._touch_job(authority)
                try:
                    outcome = await self.jobs.run_one(
                        authority.downloader,
                        authority.workspace,
                        authority.product_id,
                        authority.source_id,
                        expected_binding_revision=authority.binding_revision,
                    )
                except OwnershipLost:
                    raise
                except ServiceError:
                    active.remove(entry)
                    continue
                self._heartbeat()
                if outcome is None:
                    active.remove(entry)
                else:
                    result["attempted"] += 1
                    result["results"].append(
                        outcome
                        | dict(
                            product_id=authority.product_id,
                            source_id=authority.source_id,
                        )
                    )
        if self._stop.is_set():
            result["status"] = "stopped"
        elif time.monotonic() >= deadline:
            result["status"] = "budget_reached"
        return result

    def step(self):
        if self._stop.is_set():
            return dict(status="stopped", attempted=0)
        if not self._cycle.acquire(blocking=False):
            return dict(status="busy", attempted=0)
        try:
            self._check_db()
            self._initialize()
            if not self._claim():
                return dict(status="standby", attempted=0)
            result = anyio.run(self._batch)
            self._state("stopping" if self._stop.is_set() else "waiting")
            return result
        except OwnershipLost:
            return dict(status="standby", attempted=0)
        except Exception as exc:
            code = (
                "configuration"
                if isinstance(exc, ValueError)
                else "storage"
                if isinstance(exc, sqlite3.Error)
                else "internal"
            )
            try:
                self._state("error", code)
            except (ValueError, sqlite3.Error):
                pass
            return dict(status="error", error_code=code)
        finally:
            self._cycle.release()

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Apple worker already started or stopped")
        self._check_db()
        self._thread = threading.Thread(
            target=self._run, name="fpmeasure-apple-worker", daemon=True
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
                    except (OwnershipLost, ValueError, sqlite3.Error):
                        pass
        finally:
            try:
                self._state("stopped")
            except (ValueError, sqlite3.Error):
                pass

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout=2):
        self._stop.set()
        try:
            self._state("stopping" if self.is_alive() else "stopped")
        except (ValueError, sqlite3.Error):
            pass
        if self._thread is not None:
            self._thread.join(timeout)
        if not self.is_alive():
            try:
                self._state("stopped")
            except (ValueError, sqlite3.Error):
                pass
        return not self.is_alive()
