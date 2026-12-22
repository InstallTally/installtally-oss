"""Durable Apple instance jobs for explicitly configured, trusted workers.

Discovery is read-only and source-fenced. A job's success and the complete report
import commit in one SQLite transaction; expired attempts cannot write results.
This module does not activate a scheduler or provide customer authorization.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from functools import partial
from uuid import uuid4

import anyio

from fpmeasure.app_store_reports import _day, _json
from fpmeasure.connectors.app_store import ReportError, _identifier
from fpmeasure.connectors.app_store_download import AppleDownloadError
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import _integer

ACTIVE = ("queued", "retry", "running")
ERRORS = {
    "invalid_report",
    "authentication",
    "permission",
    "not_ready",
    "http_response",
    "transport",
    "pagination_limit",
    "credential_configuration",
    "request_unavailable",
    "report_unavailable",
    "instance_unavailable",
    "segments_unavailable",
    "segment_unavailable",
    "integrity",
    "storage",
    "lease_expired",
    "source_disabled",
    "internal",
    "cancelled",
}
RETRYABLE = {
    "not_ready",
    "http_response",
    "transport",
    "instance_unavailable",
    "segments_unavailable",
    "segment_unavailable",
    "storage",
    "lease_expired",
}


class LeaseLost(ServiceError):
    pass


def _summary(result):
    return {
        "status": result["status"],
        "reported_period_count": len(result["reported_periods"]),
        "replaced_period_count": len(result["replaced_periods"]),
        "older_period_count": len(result["older_periods"]),
    }


def _proof(token):
    return (
        hashlib.sha256(token.encode()).hexdigest()
        if isinstance(token, str) and len(token) == 43
        else None
    )


@dataclass(frozen=True)
class AppleLease:
    id: str
    token: str = field(repr=False)
    workspace: str
    product_id: str
    source_id: str
    instance_id: str
    processing_date: str
    cycle: int
    attempt: int
    binding_revision: int
    lease_until: int
    app_id: str
    request_id: str = field(repr=False)
    report_id: str = field(repr=False)
    variant: str
    granularity: str


class _Commit:
    def __init__(self, jobs, lease):
        self.jobs, self.lease = jobs, lease

    def before_write(self, db):
        self.jobs._guard(db)
        self.jobs._require_lease(db, self.lease)

    def after_write(self, db, result):
        self.jobs._guard(db)
        self.jobs._require_lease(db, self.lease)
        now = int(self.jobs.clock())
        db.execute(
            "UPDATE app_store_sync_jobs SET state='succeeded',updated_at=?,"
            "last_finished_at=?,last_success_at=?,result_json=?,error_code=NULL,"
            "lease_hash=NULL,lease_until=NULL WHERE id=?",
            (now, now, now, _json(_summary(result)), self.lease.id),
        )


class AppleJobs:
    LEASE_SECONDS = 180

    def __init__(self, reports, *, clock=time.time, initialize=True, write_guard=None):
        self.reports, self.service, self.clock = reports, reports.service, clock
        self.write_guard = write_guard
        if not initialize:
            return
        with self.service.db() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS app_store_sync_jobs (
                    id TEXT NOT NULL PRIMARY KEY, workspace TEXT NOT NULL,
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                    instance_id TEXT NOT NULL, processing_date TEXT NOT NULL,
                    binding_revision INTEGER NOT NULL CHECK(binding_revision>=1),
                    cycle INTEGER NOT NULL CHECK(cycle>=1),
                    state TEXT NOT NULL CHECK(state IN
                        ('queued','running','retry','succeeded','failed','cancelled')),
                    attempts INTEGER NOT NULL CHECK(attempts>=0),
                    max_attempts INTEGER NOT NULL CHECK(max_attempts BETWEEN 1 AND 5),
                    due_at INTEGER NOT NULL, lease_hash TEXT, lease_until INTEGER,
                    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                    last_started_at INTEGER, last_finished_at INTEGER,
                    last_success_at INTEGER, result_json TEXT, error_code TEXT,
                    UNIQUE(product_id,source_id,instance_id),
                    FOREIGN KEY(product_id,source_id)
                        REFERENCES app_store_sources(product_id,source_id));
                CREATE INDEX IF NOT EXISTS app_store_sync_due ON
                    app_store_sync_jobs(product_id,source_id,state,due_at);
            """)
            self._validate_schema(db)

    def _guard(self, db):
        if self.write_guard is not None:
            self.write_guard(db)

    @staticmethod
    def _validate_schema(db):
        columns = (
            "id workspace product_id source_id instance_id processing_date "
            "binding_revision cycle state attempts max_attempts due_at lease_hash "
            "lease_until created_at updated_at last_started_at last_finished_at "
            "last_success_at result_json error_code"
        ).split()
        integers = {
            "binding_revision",
            "cycle",
            "attempts",
            "max_attempts",
            "due_at",
            "lease_until",
            "created_at",
            "updated_at",
            "last_started_at",
            "last_finished_at",
            "last_success_at",
        }
        nullable = {
            "lease_hash",
            "lease_until",
            "last_started_at",
            "last_finished_at",
            "last_success_at",
            "result_json",
            "error_code",
        }
        info = db.execute("PRAGMA table_info(app_store_sync_jobs)").fetchall()
        kind = db.execute(
            "SELECT type FROM sqlite_master WHERE name='app_store_sync_jobs'"
        ).fetchone()
        foreign = db.execute("PRAGMA foreign_key_list(app_store_sync_jobs)").fetchall()
        unique = set()
        for index in db.execute("PRAGMA index_list(app_store_sync_jobs)"):
            if index[2] and not index[4]:
                unique.add(
                    tuple(
                        row[2]
                        for row in db.execute(
                            "SELECT * FROM pragma_index_info(?)", (index[1],)
                        )
                    )
                )
        if (
            not kind
            or kind[0] != "table"
            or [r[1] for r in info] != columns
            or [r[1] for r in info if r[5]] != ["id"]
            or any(
                r[2] != ("INTEGER" if r[1] in integers else "TEXT")
                or bool(r[3]) != (r[1] not in nullable)
                for r in info
            )
            or unique != {("id",), ("product_id", "source_id", "instance_id")}
            or len(foreign) != 2
            or len({r[0] for r in foreign}) != 1
            or [(r[2], r[3], r[4]) for r in sorted(foreign, key=lambda r: r[1])]
            != [("app_store_sources", k, k) for k in ("product_id", "source_id")]
            or any(tuple(r[5:8]) != ("NO ACTION", "NO ACTION", "NONE") for r in foreign)
        ):
            raise sqlite3.DatabaseError("Incompatible App Store job schema")

    def _public(self, row, source):
        result = {
            k: row[k]
            for k in (
                "id",
                "product_id",
                "source_id",
                "instance_id",
                "processing_date",
                "cycle",
                "state",
                "attempts",
                "max_attempts",
                "due_at",
                "lease_until",
                "created_at",
                "updated_at",
                "last_started_at",
                "last_finished_at",
                "last_success_at",
                "error_code",
            )
        }
        result["result"] = (
            json.loads(row["result_json"]) if row["result_json"] else None
        )
        if row["state"] in ACTIVE and (
            not source["enabled"]
            or row["binding_revision"] != source["binding_revision"]
        ):
            result.update(
                state="cancelled", error_code="source_disabled", lease_until=None
            )
        elif row["state"] == "running" and row["lease_until"] <= int(self.clock()):
            result["state"] = "lease_expired"
        return result

    def enqueue(
        self,
        workspace,
        product_id,
        source_id,
        instances,
        *,
        expected_binding_revision,
        force=False,
        max_attempts=3,
    ):
        _integer(expected_binding_revision, 1)
        _integer(max_attempts, 1, 5)
        if (
            type(force) is not bool
            or not isinstance(instances, (list, tuple))
            or len(instances) > 1000
        ):
            raise ServiceError("Invalid Apple instance selection")
        seen = set()
        for item in instances:
            try:
                if not isinstance(item, dict) or set(item) != {
                    "instance_id",
                    "processing_date",
                    "granularity",
                }:
                    raise ValueError()
                _identifier(item["instance_id"])
                _day(item["processing_date"])
                if item["instance_id"] in seen:
                    raise ValueError()
                seen.add(item["instance_id"])
            except (ValueError, TypeError, KeyError):
                raise ServiceError("Invalid Apple instance selection") from None
        now, result, changed = int(self.clock()), [], False
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db)
            source = self.reports._source(
                db, workspace, product_id, source_id, enabled=True
            )
            if source["binding_revision"] != expected_binding_revision:
                raise ServiceError("Source changed during discovery")
            for item in instances:
                if item["granularity"] != source["granularity"]:
                    raise ServiceError("Report granularity does not match source")
                key = (product_id, source_id, item["instance_id"])
                old = db.execute(
                    "SELECT * FROM app_store_sync_jobs "
                    "WHERE product_id=? AND source_id=? AND instance_id=?",
                    key,
                ).fetchone()
                if old and old["processing_date"] != item["processing_date"]:
                    raise ServiceError(
                        "Conflicting processing date for report instance"
                    )
                if old is None:
                    db.execute(
                        "INSERT INTO app_store_sync_jobs "
                        "(id,workspace,product_id,source_id,instance_id,processing_date,"
                        "binding_revision,cycle,state,attempts,max_attempts,due_at,"
                        "created_at,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,1,'queued',0,?,?,?,?)",
                        (
                            str(uuid4()),
                            workspace,
                            *key,
                            item["processing_date"],
                            expected_binding_revision,
                            max_attempts,
                            now,
                            now,
                            now,
                        ),
                    )
                    changed = True
                elif old["binding_revision"] != expected_binding_revision or (
                    force and old["state"] not in ACTIVE
                ):
                    db.execute(
                        "UPDATE app_store_sync_jobs SET binding_revision=?,"
                        "cycle=cycle+1,state='queued',attempts=0,max_attempts=?,"
                        "due_at=?,updated_at=?,lease_hash=NULL,lease_until=NULL,"
                        "error_code=NULL,result_json=NULL WHERE id=?",
                        (expected_binding_revision, max_attempts, now, now, old["id"]),
                    )
                    changed = True
                result.append(
                    self._public(
                        db.execute(
                            "SELECT * FROM app_store_sync_jobs "
                            "WHERE product_id=? AND source_id=? AND instance_id=?",
                            key,
                        ).fetchone(),
                        source,
                    )
                )
            if changed:
                self.service._audit(
                    db, workspace, product_id, "app_store.jobs_queued:" + source_id
                )
        return result

    def claim(
        self, workspace, product_id, source_id, *, expected_binding_revision=None
    ):
        if expected_binding_revision is not None:
            _integer(expected_binding_revision, 1)
        now = int(self.clock())
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db)
            source = self.reports._source(db, workspace, product_id, source_id)
            if (
                expected_binding_revision is not None
                and source["binding_revision"] != expected_binding_revision
            ):
                raise ServiceError("Source authority changed before job claim")
            db.execute(
                "UPDATE app_store_sync_jobs SET state='cancelled',"
                "error_code='source_disabled',lease_hash=NULL,lease_until=NULL,"
                "updated_at=?,last_finished_at=? WHERE product_id=? AND source_id=? "
                "AND state IN ('queued','retry','running') "
                "AND (binding_revision<>? OR ?=0)",
                (
                    now,
                    now,
                    product_id,
                    source_id,
                    source["binding_revision"],
                    source["enabled"],
                ),
            )
            if not source["enabled"]:
                return None
            db.execute(
                "UPDATE app_store_sync_jobs SET state='failed',"
                "error_code='lease_expired',lease_hash=NULL,lease_until=NULL,"
                "updated_at=?,last_finished_at=? WHERE product_id=? AND source_id=? "
                "AND state='running' AND lease_until<=? AND attempts>=max_attempts",
                (now, now, product_id, source_id, now),
            )
            row = db.execute(
                "SELECT * FROM app_store_sync_jobs WHERE product_id=? AND source_id=? "
                "AND ((state IN ('queued','retry') AND due_at<=?) "
                "OR (state='running' AND lease_until<=?)) "
                "ORDER BY due_at,processing_date,instance_id LIMIT 1",
                (product_id, source_id, now, now),
            ).fetchone()
            if row is None:
                return None
            token, until = secrets.token_urlsafe(32), now + self.LEASE_SECONDS
            db.execute(
                "UPDATE app_store_sync_jobs SET state='running',attempts=attempts+1,"
                "lease_hash=?,lease_until=?,last_started_at=?,updated_at=? WHERE id=?",
                (_proof(token), until, now, now, row["id"]),
            )
            return AppleLease(
                row["id"],
                token,
                workspace,
                product_id,
                source_id,
                row["instance_id"],
                row["processing_date"],
                row["cycle"],
                row["attempts"] + 1,
                source["binding_revision"],
                until,
                source["app_id"],
                source["request_id"],
                source["report_id"],
                source["variant"],
                source["granularity"],
            )

    def _require_lease(self, db, lease):
        row = db.execute(
            "SELECT * FROM app_store_sync_jobs WHERE id=? AND workspace=? "
            "AND product_id=? AND source_id=? AND instance_id=? AND processing_date=? "
            "AND cycle=? AND attempts=? AND binding_revision=? AND state='running' "
            "AND lease_hash=? AND lease_until=? AND lease_until>?",
            (
                lease.id,
                lease.workspace,
                lease.product_id,
                lease.source_id,
                lease.instance_id,
                lease.processing_date,
                lease.cycle,
                lease.attempt,
                lease.binding_revision,
                _proof(lease.token),
                lease.lease_until,
                int(self.clock()),
            ),
        ).fetchone()
        if row is None:
            raise LeaseLost("Job lease lost; result discarded")
        return row

    def complete(self, lease, downloaded):
        with self.service.db() as db:
            db.execute("BEGIN")
            self._guard(db)
            self._require_lease(db, lease)
            source = self.reports._source(
                db, lease.workspace, lease.product_id, lease.source_id, enabled=True
            )
            if any(
                getattr(lease, k) != source[k]
                for k in (
                    "app_id",
                    "request_id",
                    "report_id",
                    "variant",
                    "granularity",
                    "binding_revision",
                )
            ):
                raise LeaseLost("Source authority changed; result discarded")
        report = downloaded.report
        if any(
            getattr(report, k) != getattr(lease, k)
            for k in (
                "app_id",
                "instance_id",
                "processing_date",
                "variant",
                "granularity",
            )
        ):
            raise ServiceError("Downloaded report does not match the job")
        return self.reports.replace_instance(
            lease.workspace,
            lease.product_id,
            lease.source_id,
            segments=downloaded.segments,
            expected_segment_ids=report.segment_ids,
            instance_id=lease.instance_id,
            processing_date=lease.processing_date,
            retrieved_at=downloaded.retrieved_at,
            expected_binding_revision=lease.binding_revision,
            _commit_hook=_Commit(self, lease),
        )

    def fail(self, lease, code, *, retryable=False):
        return self._failure(lease, code, retryable=retryable) is not None

    def _failure(self, lease, code, *, retryable=False):
        if type(retryable) is not bool:
            raise ServiceError("retryable must be a boolean")
        if not isinstance(code, str) or code not in ERRORS:
            code = "internal"
        retryable = retryable and code in RETRYABLE
        now = int(self.clock())
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._guard(db)
            try:
                row = self._require_lease(db, lease)
            except LeaseLost:
                return None
            source = db.execute(
                "SELECT s.enabled,s.binding_revision,p.archived,p.workspace,"
                "p.config,s.app_id FROM app_store_sources s "
                "JOIN products p ON p.id=s.product_id "
                "WHERE s.product_id=? AND s.source_id=?",
                (lease.product_id, lease.source_id),
            ).fetchone()
            due = now
            if (
                not source
                or not source["enabled"]
                or source["archived"]
                or source["workspace"] != lease.workspace
                or source["binding_revision"] != lease.binding_revision
                or json.loads(source["config"]).get("ios_app_id") != source["app_id"]
            ):
                state, code = "cancelled", "source_disabled"
            elif retryable and row["attempts"] < row["max_attempts"]:
                state = "retry"
                due += min(60 * 5 ** (row["attempts"] - 1), 3600)
            else:
                state = "failed"
            db.execute(
                "UPDATE app_store_sync_jobs SET state=?,error_code=?,due_at=?,"
                "updated_at=?,last_finished_at=?,lease_hash=NULL,lease_until=NULL "
                "WHERE id=?",
                (state, code, due, now, now, lease.id),
            )
            return {"status": state, "error_code": code}

    def list_jobs(self, workspace, product_id, source_id, *, limit=100, before=None):
        _integer(limit, 1, 1000)
        params = [product_id, source_id]
        cursor = ""
        if before is not None:
            try:
                if not isinstance(before, dict) or set(before) != {
                    "processing_date",
                    "instance_id",
                }:
                    raise ValueError()
                _day(before["processing_date"])
                _identifier(before["instance_id"])
            except (ValueError, TypeError, KeyError):
                raise ServiceError("Invalid Apple job cursor") from None
            cursor = " AND (processing_date,instance_id)<(?,?)"
            params.extend([before["processing_date"], before["instance_id"]])
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self.reports._source(db, workspace, product_id, source_id)
            rows = db.execute(
                "SELECT * FROM app_store_sync_jobs WHERE product_id=? AND source_id=?"
                + cursor
                + " ORDER BY processing_date DESC,instance_id DESC LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
            return {
                "jobs": [self._public(r, source) for r in rows[:limit]],
                "next_before": {
                    k: rows[limit - 1][k] for k in ("processing_date", "instance_id")
                }
                if len(rows) > limit
                else None,
            }

    def _discovery_source(
        self, workspace, product_id, source_id, expected_binding_revision
    ):
        _integer(expected_binding_revision, 1)
        with self.service.db() as db:
            db.execute("BEGIN")
            source = dict(
                self.reports._source(db, workspace, product_id, source_id, enabled=True)
            )
            if source["binding_revision"] != expected_binding_revision:
                raise ServiceError("Source authority changed before discovery")
            return source

    async def discover(
        self,
        downloader,
        workspace,
        product_id,
        source_id,
        *,
        expected_binding_revision,
        force=False,
        max_attempts=3,
    ):
        source = await anyio.to_thread.run_sync(
            partial(
                self._discovery_source,
                workspace,
                product_id,
                source_id,
                expected_binding_revision,
            )
        )
        instances = await downloader.list_instances(
            **{
                k: source[k]
                for k in ("app_id", "request_id", "report_id", "variant", "granularity")
            }
        )
        return await anyio.to_thread.run_sync(
            partial(
                self.enqueue,
                workspace,
                product_id,
                source_id,
                instances,
                expected_binding_revision=source["binding_revision"],
                force=force,
                max_attempts=max_attempts,
            )
        )

    async def run_one(
        self, downloader, workspace, product_id, source_id, *, expected_binding_revision
    ):
        """Execute one due attempt; no implicit scheduling, polling or sleeps."""
        _integer(expected_binding_revision, 1)
        lease = await anyio.to_thread.run_sync(
            partial(
                self.claim,
                workspace,
                product_id,
                source_id,
                expected_binding_revision=expected_binding_revision,
            )
        )
        if lease is None:
            return None
        try:
            downloaded = await downloader.fetch(
                **{
                    k: getattr(lease, k)
                    for k in (
                        "app_id",
                        "request_id",
                        "report_id",
                        "instance_id",
                        "variant",
                        "granularity",
                    )
                }
            )
            result = await anyio.to_thread.run_sync(
                partial(self.complete, lease, downloaded)
            )
            return {
                "id": lease.id,
                "status": "succeeded",
                "error_code": None,
                "result": _summary(result),
            }
        except LeaseLost:
            return {"id": lease.id, "status": "lease_lost"}
        except AppleDownloadError as error:
            code, retryable = error.code, error.retryable
        except (ReportError, ServiceError):
            code, retryable = "invalid_report", False
        except sqlite3.DatabaseError:
            code, retryable = "storage", True
        except Exception:
            code, retryable = "internal", False
        failure = await anyio.to_thread.run_sync(
            partial(self._failure, lease, code, retryable=retryable)
        )
        return {"id": lease.id} | (failure or {"status": "lease_lost"})
