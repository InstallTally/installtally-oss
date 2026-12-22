"""Durable, workspace-bound aggregate report jobs for a trusted local worker.

One job per source/month/breakdown. Network work holds no SQLite transaction.
The report and successful job outcome share a transaction, fenced by a lease.
Public/API role checks and scheduling configuration remain calling boundaries.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from uuid import uuid4

from fpmeasure.connectors.google_play import ReportError
from fpmeasure.connectors.google_play_download import DownloadError
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import _integer, _selection

ACTIVE = ("queued", "retry", "running")
RECOVERABLE = {
    "network",
    "timeout",
    "busy",
    "report_not_ready",
    "source_changed",
    "provider_unavailable",
    "storage",
    "lease_expired",
}
ERRORS = {
    "authentication",
    "permission_denied",
    "configuration",
    "invalid_response",
    "network",
    "timeout",
    "busy",
    "report_not_ready",
    "source_changed",
    "provider_unavailable",
    "integrity",
    "invalid_report",
    "storage",
    "internal",
    "lease_expired",
    "source_disabled",
}


class LeaseLost(ServiceError):
    pass


def _proof(token):
    if not isinstance(token, str) or len(token) != 43:
        return None
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Lease:
    id: str
    token: str = field(repr=False)
    workspace: str
    product_id: str
    source_id: str
    month: str
    breakdown: str
    cycle: int
    attempt: int
    binding_revision: int
    snapshot_revision: int
    lease_until: int
    bucket: str = field(repr=False)
    package_name: str


class _Commit:
    def __init__(self, jobs, lease):
        self.jobs, self.lease = jobs, lease

    def before_write(self, db):
        self.jobs._require_lease(db, self.lease)

    def after_write(self, db, result):
        self.jobs._require_lease(db, self.lease)
        now = int(self.jobs.clock())
        db.execute(
            """UPDATE provider_sync_jobs SET state='succeeded', updated_at=?,
               last_finished_at=?, last_success_at=?, result_revision=?,
               error_code=NULL,
               lease_hash=NULL, lease_until=NULL WHERE id=?""",
            (now, now, now, result["revision"], self.lease.id),
        )


class SyncJobs:
    LEASE_SECONDS = 180

    def __init__(self, reports, *, clock=time.time, initialize=True):
        self.reports = reports
        self.service = reports.service
        self.clock = clock
        if not initialize:
            return
        with self.service.db() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS provider_sync_jobs (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL,
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                    month TEXT NOT NULL, breakdown TEXT NOT NULL,
                    binding_revision INTEGER NOT NULL,
                    cycle INTEGER NOT NULL DEFAULT 1 CHECK(cycle>=1),
                    state TEXT NOT NULL DEFAULT 'queued'
                        CHECK(state IN (
                            'queued','running','retry','succeeded','failed','cancelled')),
                    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts>=0),
                    max_attempts INTEGER NOT NULL CHECK(max_attempts BETWEEN 1 AND 5),
                    due_at INTEGER NOT NULL, lease_hash TEXT, lease_until INTEGER,
                    base_revision INTEGER, created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL, last_started_at INTEGER,
                    last_finished_at INTEGER, last_success_at INTEGER,
                    result_revision INTEGER, error_code TEXT,
                    UNIQUE(product_id,source_id,month,breakdown),
                    FOREIGN KEY(product_id,source_id)
                        REFERENCES provider_sources(product_id,source_id));
                CREATE INDEX IF NOT EXISTS provider_sync_due
                    ON provider_sync_jobs(product_id,source_id,state,due_at);
            """)
            expected = (
                "id workspace product_id source_id month breakdown binding_revision "
                "cycle state attempts max_attempts due_at lease_hash lease_until "
                "base_revision created_at updated_at last_started_at last_finished_at "
                "last_success_at result_revision error_code"
            ).split()
            if [
                row[1] for row in db.execute("PRAGMA table_info(provider_sync_jobs)")
            ] != expected:
                raise sqlite3.DatabaseError("Incompatible sync job schema")

    def _public(self, row, source):
        result = {
            key: row[key]
            for key in (
                "id",
                "product_id",
                "source_id",
                "month",
                "breakdown",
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
                "result_revision",
                "error_code",
            )
        }
        if row["state"] in ACTIVE and (
            not source["enabled"]
            or row["binding_revision"] != source["binding_revision"]
        ):
            result.update(
                state="cancelled", error_code="source_disabled", lease_until=None
            )
        elif row["state"] == "running" and row["lease_until"] <= int(self.clock()):
            result["state"] = "lease_expired"
        if result["state"] == "failed" and result["error_code"] == "permission_denied":
            result["guidance"] = (
                "Google denied report access. Newly granted permissions may take time "
                "to become effective; this is not proof of a bad key or a confirmed delay. "
                "Verify the reader, developer account, report bucket and account-wide "
                "View app information and download bulk reports permission. If access "
                "was just granted, wait before retrying; no completion time is guaranteed. "
                "No automatic retry is scheduled for this failed permission job. "
                "Request request_store_sync with force=true for the same source, month "
                "and breakdown to retry. Do not recreate keys or broaden permissions "
                "solely because of this error. If denial persists, review access again."
            )
        return result

    def enqueue(
        self,
        workspace,
        product_id,
        source_id,
        months,
        breakdowns=("country", "traffic_source"),
        *,
        force=False,
        max_attempts=3,
        refresh_after=86400,
    ):
        if type(force) is not bool:
            raise ServiceError("force must be a boolean")
        _integer(max_attempts, 1, 5)
        _integer(refresh_after, 3600, 31 * 86400)
        if not isinstance(months, (list, tuple)) or not 1 <= len(months) <= 24:
            raise ServiceError("Select one to 24 report months")
        if not isinstance(breakdowns, (list, tuple)) or not 1 <= len(breakdowns) <= 2:
            raise ServiceError("Select supported report breakdowns")
        for month in months:
            for breakdown in breakdowns:
                _selection(month, breakdown)
        if len(set(months)) != len(months) or len(set(breakdowns)) != len(breakdowns):
            raise ServiceError("Duplicate report selection")
        now = int(self.clock())
        result = []
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            source = self.reports._source(
                db, workspace, product_id, source_id, enabled=True
            )
            for month in months:
                for breakdown in breakdowns:
                    key = (product_id, source_id, month, breakdown)
                    old = db.execute(
                        """SELECT * FROM provider_sync_jobs
                           WHERE product_id=? AND source_id=?
                           AND month=? AND breakdown=?""",
                        key,
                    ).fetchone()
                    if old is None:
                        db.execute(
                            """INSERT INTO provider_sync_jobs
                               (id,workspace,product_id,source_id,month,breakdown,binding_revision,
                                max_attempts,due_at,created_at,updated_at)
                               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                str(uuid4()),
                                workspace,
                                *key,
                                source["binding_revision"],
                                max_attempts,
                                now,
                                now,
                                now,
                            ),
                        )
                    elif old["binding_revision"] != source["binding_revision"] or (
                        old["state"] not in ACTIVE
                        and (
                            force
                            or (
                                old["state"] == "succeeded"
                                and now >= old["last_success_at"] + refresh_after
                            )
                            or (
                                old["state"] == "failed"
                                and old["error_code"] in RECOVERABLE
                                and now
                                >= old["last_finished_at"] + max(86400, refresh_after)
                            )
                        )
                    ):
                        db.execute(
                            """UPDATE provider_sync_jobs
                               SET state='queued',cycle=cycle+1,binding_revision=?,
                               attempts=0,max_attempts=?,due_at=?,updated_at=?,
                               lease_hash=NULL,lease_until=NULL,base_revision=NULL,
                               error_code=NULL,
                               last_started_at=NULL,last_finished_at=NULL WHERE id=?""",
                            (
                                source["binding_revision"],
                                max_attempts,
                                now,
                                now,
                                old["id"],
                            ),
                        )
                    row = db.execute(
                        """SELECT * FROM provider_sync_jobs
                           WHERE product_id=? AND source_id=?
                           AND month=? AND breakdown=?""",
                        key,
                    ).fetchone()
                    result.append(self._public(row, source))
        return result

    def claim(self, workspace, product_id, source_id):
        now = int(self.clock())
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            source = self.reports._source(db, workspace, product_id, source_id)
            db.execute(
                """UPDATE provider_sync_jobs
                   SET state='cancelled',error_code='source_disabled',
                   lease_hash=NULL,lease_until=NULL,updated_at=?,last_finished_at=?
                   WHERE product_id=? AND source_id=?
                   AND state IN ('queued','retry','running')
                   AND (binding_revision<>? OR ?=0)""",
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
                """UPDATE provider_sync_jobs
                   SET state='failed',error_code='lease_expired',
                   lease_hash=NULL,lease_until=NULL,updated_at=?,last_finished_at=?
                   WHERE product_id=? AND source_id=? AND state='running'
                     AND lease_until<=? AND attempts>=max_attempts""",
                (now, now, product_id, source_id, now),
            )
            row = db.execute(
                """SELECT * FROM provider_sync_jobs WHERE product_id=? AND source_id=?
                   AND ((state IN ('queued','retry') AND due_at<=?)
                        OR (state='running' AND lease_until<=?))
                   ORDER BY due_at,month,breakdown,id LIMIT 1""",
                (product_id, source_id, now, now),
            ).fetchone()
            if row is None:
                return None
            snapshot = self.reports._snapshot(
                db, (product_id, source_id, row["month"], row["breakdown"])
            )
            revision = snapshot["revision"] if snapshot else 0
            token = secrets.token_urlsafe(32)
            until = now + self.LEASE_SECONDS
            db.execute(
                """UPDATE provider_sync_jobs SET state='running',attempts=attempts+1,
                   lease_hash=?,lease_until=?,base_revision=?,last_started_at=?,updated_at=?
                   WHERE id=?""",
                (_proof(token), until, revision, now, now, row["id"]),
            )
            return Lease(
                row["id"],
                token,
                workspace,
                product_id,
                source_id,
                row["month"],
                row["breakdown"],
                row["cycle"],
                row["attempts"] + 1,
                source["binding_revision"],
                revision,
                until,
                source["bucket"],
                source["package_name"],
            )

    def _require_lease(self, db, lease):
        row = db.execute(
            """SELECT * FROM provider_sync_jobs
               WHERE id=? AND workspace=? AND product_id=?
               AND source_id=? AND month=? AND breakdown=? AND cycle=?
               AND binding_revision=? AND base_revision=? AND attempts=?
               AND state='running' AND lease_hash=?
               AND lease_until=? AND lease_until>?""",
            (
                lease.id,
                lease.workspace,
                lease.product_id,
                lease.source_id,
                lease.month,
                lease.breakdown,
                lease.cycle,
                lease.binding_revision,
                lease.snapshot_revision,
                lease.attempt,
                _proof(lease.token),
                lease.lease_until,
                int(self.clock()),
            ),
        ).fetchone()
        if row is None:
            raise LeaseLost("Job lease lost; result discarded")
        return row

    def complete(self, lease, report):
        return self.reports.replace_google_play(
            lease.workspace,
            lease.product_id,
            lease.source_id,
            lease.month,
            lease.breakdown,
            data=report.data,
            generation=report.generation,
            object_updated_at=report.object_updated_at,
            retrieved_at=report.retrieved_at,
            expected_revision=lease.snapshot_revision,
            expected_binding_revision=lease.binding_revision,
            _commit_hook=_Commit(self, lease),
        )

    def fail(self, lease, code, *, retryable=False):
        return self._record_failure(lease, code, retryable=retryable) is not None

    def _record_failure(self, lease, code, *, retryable=False):
        if type(retryable) is not bool:
            raise ServiceError("retryable must be a boolean")
        if not isinstance(code, str) or code not in ERRORS:
            code, retryable = "internal", False
        now = int(self.clock())
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = self._require_lease(db, lease)
            except LeaseLost:
                return None
            source = db.execute(
                """SELECT s.enabled,s.binding_revision,p.archived,p.workspace
                   FROM provider_sources s JOIN products p ON p.id=s.product_id
                   WHERE s.product_id=? AND s.source_id=?""",
                (lease.product_id, lease.source_id),
            ).fetchone()
            due = now
            if (
                not source
                or not source["enabled"]
                or source["archived"]
                or source["workspace"] != lease.workspace
                or source["binding_revision"] != lease.binding_revision
            ):
                state, code = "cancelled", "source_disabled"
            elif retryable and row["attempts"] < row["max_attempts"]:
                state = "retry"
                due += min(60 * 5 ** (row["attempts"] - 1), 3600)
            else:
                state = "failed"
            db.execute(
                """UPDATE provider_sync_jobs
                   SET state=?,error_code=?,due_at=?,updated_at=?,
                   last_finished_at=?,lease_hash=NULL,lease_until=NULL WHERE id=?""",
                (state, code, due, now, now, lease.id),
            )
            return {"status": state, "error_code": code}

    def list_jobs(self, workspace, product_id, source_id, *, limit=100, offset=0):
        _integer(limit, 1, 1000)
        _integer(offset)
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self.reports._source(db, workspace, product_id, source_id)
            return [
                self._public(row, source)
                for row in db.execute(
                    """SELECT * FROM provider_sync_jobs
                   WHERE product_id=? AND source_id=?
                   ORDER BY month DESC,breakdown LIMIT ? OFFSET ?""",
                    (product_id, source_id, limit, offset),
                )
            ]

    def run_one(self, downloader, workspace, product_id, source_id):
        """One eligible attempt; no sleeps, polling loop, or automatic enrollment."""
        lease = self.claim(workspace, product_id, source_id)
        if lease is None:
            return None
        try:
            report = downloader.fetch(
                bucket=lease.bucket,
                package_name=lease.package_name,
                month=lease.month,
                breakdown=lease.breakdown,
            )
            result = self.complete(lease, report)
            return {
                "id": lease.id,
                "status": "succeeded",
                "error_code": None,
                "result_revision": result["revision"],
            }
        except LeaseLost:
            return {"id": lease.id, "status": "lease_lost"}
        except DownloadError as error:
            code, retryable = error.code, error.retryable
        except ReportError:
            code, retryable = "invalid_report", False
        except sqlite3.DatabaseError:
            code, retryable = "storage", True
        except ServiceError:
            code, retryable = "source_changed", True
        except Exception:
            code, retryable = "internal", False
        failure = self._record_failure(lease, code, retryable=retryable)
        return {"id": lease.id} | (failure or {"status": "lease_lost"})
