"""Workspace-bound provider snapshots for trusted adapters, not public enrollment.

Transport and role authorization belong to the calling boundary. This store
rechecks product/source identity inside each transaction and never exposes bucket
configuration. A local revision, not numeric GCS generation order, fences writers.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from datetime import date, datetime

from fpmeasure.connectors.google_play import parse_store_performance
from fpmeasure.service import ServiceError


class SnapshotNotFound(ServiceError):
    pass


def _integer(value, minimum=0, maximum=2**63 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ServiceError("Invalid report integer option")
    return value


def _selection(month, breakdown):
    try:
        if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            raise ValueError()
        date.fromisoformat(month + "-01")
    except ValueError:
        raise ServiceError("Invalid report month") from None
    if breakdown not in ("country", "traffic_source"):
        raise ServiceError("Select one supported report breakdown")


def _timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-5][0-9])",
        value,
    ):
        raise ServiceError("Invalid provider timestamp")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ServiceError("Invalid provider timestamp") from None
    return value


class StoreReports:
    def __init__(self, service, *, clock=time.time, initialize=True):
        self.service = service
        self.clock = clock
        if not initialize:
            return
        with service.db() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS provider_sources (
                    product_id TEXT NOT NULL REFERENCES products(id),
                    source_id TEXT NOT NULL, provider TEXT NOT NULL,
                    package_name TEXT NOT NULL, bucket TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                    binding_revision INTEGER NOT NULL CHECK(binding_revision>=1),
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY(product_id,source_id));
                CREATE TABLE IF NOT EXISTS provider_report_snapshots (
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                    month TEXT NOT NULL, breakdown TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK(revision>=1),
                    generation TEXT NOT NULL, content_sha256 TEXT NOT NULL,
                    object_updated_at TEXT NOT NULL, retrieved_at INTEGER NOT NULL,
                    imported_at INTEGER NOT NULL, metric TEXT NOT NULL,
                    date_basis TEXT NOT NULL, row_count INTEGER NOT NULL,
                    reported_days TEXT NOT NULL,
                    PRIMARY KEY(product_id,source_id,month,breakdown),
                    FOREIGN KEY(product_id,source_id)
                        REFERENCES provider_sources(product_id,source_id));
                CREATE TABLE IF NOT EXISTS provider_report_rows (
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                    month TEXT NOT NULL, breakdown TEXT NOT NULL,
                    position INTEGER NOT NULL, day TEXT NOT NULL,
                    country TEXT, traffic_source TEXT, search_term TEXT,
                    utm_source TEXT, utm_campaign TEXT,
                    acquisitions INTEGER CHECK(acquisitions>=0),
                    visitors INTEGER CHECK(visitors>=0), conversion_rate TEXT,
                    PRIMARY KEY(product_id,source_id,month,breakdown,position),
                    FOREIGN KEY(product_id,source_id,month,breakdown)
                        REFERENCES provider_report_snapshots(
                            product_id,source_id,month,breakdown));
            """)
            expected_columns = {
                "provider_sources": (
                    "product_id source_id provider package_name bucket "
                    "enabled binding_revision created_at"
                ),
                "provider_report_snapshots": (
                    "product_id source_id month breakdown revision generation "
                    "content_sha256 object_updated_at retrieved_at imported_at "
                    "metric date_basis row_count reported_days"
                ),
                "provider_report_rows": (
                    "product_id source_id month breakdown position day country "
                    "traffic_source search_term utm_source utm_campaign "
                    "acquisitions visitors conversion_rate"
                ),
            }
            for table, columns in expected_columns.items():
                kind = db.execute(
                    "SELECT type FROM sqlite_master WHERE name=?", (table,)
                ).fetchone()
                if kind is None or kind[0] != "table":
                    raise sqlite3.DatabaseError("Incompatible provider report schema")
                actual = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
                if actual != columns.split():
                    raise sqlite3.DatabaseError("Incompatible provider report schema")

    @staticmethod
    def _public_source(source):
        return {
            "source_id": source["source_id"],
            "provider": source["provider"],
            "package_name": source["package_name"],
            "enabled": bool(source["enabled"]),
            "binding_revision": source["binding_revision"],
        }

    def _source(self, db, workspace, product_id, source_id, *, enabled=False):
        product = self.service._product(db, workspace, product_id)
        source = db.execute(
            "SELECT * FROM provider_sources WHERE product_id=? AND source_id=?",
            (product_id, source_id),
        ).fetchone()
        if source is None:
            raise ServiceError("Data source not found or access denied")
        if source["provider"] != "google_play" or (
            json.loads(product["config"]).get("android_package")
            != source["package_name"]
        ):
            raise ServiceError("Source identity no longer matches product")
        if enabled and not source["enabled"]:
            raise ServiceError("Data source is disabled")
        return source

    def bind_google_play(self, workspace, product_id, source_id, package_name, bucket):
        """Trusted operator binding; never accepts credentials or changes a binding."""
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._bind_google_play(
                db, workspace, product_id, source_id, package_name, bucket
            )

    def _bind_google_play(
        self, db, workspace, product_id, source_id, package_name, bucket
    ):
        """Share the credential caller's atomic transaction."""
        if not isinstance(source_id, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9_-]{0,62}", source_id
        ):
            raise ServiceError("Invalid source identifier")
        if not isinstance(bucket, str) or not re.fullmatch(
            r"pubsite_prod_(?:rev_)?[0-9]{1,40}", bucket
        ):
            raise ServiceError("Invalid Play report bucket")
        product = self.service._product(db, workspace, product_id)
        if (
            not isinstance(package_name, str)
            or not package_name
            or json.loads(product["config"]).get("android_package") != package_name
        ):
            raise ServiceError("Source app ID differs from registered product")
        old = db.execute(
            "SELECT * FROM provider_sources WHERE product_id=? AND source_id=?",
            (product_id, source_id),
        ).fetchone()
        if old:
            if (old["provider"], old["package_name"], old["bucket"]) != (
                "google_play",
                package_name,
                bucket,
            ):
                raise ServiceError(
                    "Source binding already exists with different settings"
                )
            return self._public_source(old)
        db.execute(
            "INSERT INTO provider_sources VALUES (?,?,'google_play',?,?,1,1,?)",
            (product_id, source_id, package_name, bucket, int(self.clock())),
        )
        self.service._audit(db, workspace, product_id, "provider_source.bound")
        return self._public_source(self._source(db, workspace, product_id, source_id))

    def set_enabled(self, workspace, product_id, source_id, enabled):
        if type(enabled) is not bool:
            raise ServiceError("Source enabled must be a boolean")
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            source = self._source(db, workspace, product_id, source_id)
            if bool(source["enabled"]) != enabled:
                db.execute(
                    """UPDATE provider_sources
                       SET enabled=?, binding_revision=binding_revision+1
                       WHERE product_id=? AND source_id=?""",
                    (int(enabled), product_id, source_id),
                )
                self.service._audit(
                    db,
                    workspace,
                    product_id,
                    "provider_source.enabled"
                    if enabled
                    else "provider_source.disabled",
                )
            return self._public_source(
                self._source(db, workspace, product_id, source_id)
            )

    @staticmethod
    def _snapshot(db, key):
        return db.execute(
            """SELECT * FROM provider_report_snapshots
               WHERE product_id=? AND source_id=? AND month=? AND breakdown=?""",
            key,
        ).fetchone()

    def checkpoint(self, workspace, product_id, source_id, month, breakdown):
        """Read before fetching; carry both revisions into the eventual commit."""
        _selection(month, breakdown)
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self._source(db, workspace, product_id, source_id, enabled=True)
            old = self._snapshot(db, (product_id, source_id, month, breakdown))
            return {
                "revision": old["revision"] if old else 0,
                "binding_revision": source["binding_revision"],
                "generation": old["generation"] if old else None,
                "content_sha256": old["content_sha256"] if old else None,
            }

    def _fetch_context(self, workspace, product_id, source_id, month, breakdown):
        """Trusted downloader only: contains private binding, never return to tools."""
        _selection(month, breakdown)
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self._source(db, workspace, product_id, source_id, enabled=True)
            old = self._snapshot(db, (product_id, source_id, month, breakdown))
            return {
                "bucket": source["bucket"],
                "package_name": source["package_name"],
                "revision": old["revision"] if old else 0,
                "binding_revision": source["binding_revision"],
            }

    def replace_google_play(
        self,
        workspace,
        product_id,
        source_id,
        month,
        breakdown,
        *,
        data,
        generation,
        object_updated_at,
        retrieved_at,
        expected_revision,
        expected_binding_revision,
        _commit_hook=None,
    ):
        _selection(month, breakdown)
        _integer(expected_revision)
        _integer(expected_binding_revision, 1)
        timestamp = int(self.clock())
        _integer(retrieved_at, 0, timestamp)
        _timestamp(object_updated_at)
        if (
            not isinstance(generation, str)
            or not re.fullmatch(r"[1-9][0-9]{0,18}", generation)
            or int(generation) >= 2**63
        ):
            raise ServiceError("Invalid object generation")
        with self.service.db() as db:
            source = self._source(db, workspace, product_id, source_id, enabled=True)
            package_name = source["package_name"]
        # Parse all bytes before obtaining the write lock. Recheck source and
        # product inside that lock, including disable/re-enable fencing.
        report = parse_store_performance(
            data, package_name=package_name, month=month, breakdown=breakdown
        )
        digest = hashlib.sha256(data).hexdigest()
        key = (product_id, source_id, month, breakdown)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if _commit_hook is not None:
                _commit_hook.before_write(db)
            source = self._source(db, workspace, product_id, source_id, enabled=True)
            if source["binding_revision"] != expected_binding_revision:
                raise ServiceError("Source binding changed; start a new fetch")
            old = self._snapshot(db, key)
            if old and old["generation"] == generation:
                if old["content_sha256"] != digest:
                    raise ServiceError(
                        "Object generation returned inconsistent content"
                    )
                if retrieved_at >= old["retrieved_at"]:
                    db.execute(
                        """UPDATE provider_report_snapshots
                           SET retrieved_at=?,object_updated_at=?
                           WHERE product_id=? AND source_id=?
                             AND month=? AND breakdown=?""",
                        (retrieved_at, object_updated_at, *key),
                    )
                result = {"status": "unchanged", "revision": old["revision"]}
                if _commit_hook is not None:
                    _commit_hook.after_write(db, result)
                return result
            revision = old["revision"] if old else 0
            if expected_revision != revision or (
                old and retrieved_at < old["retrieved_at"]
            ):
                raise ServiceError("Report changed; start a new fetch")
            revision += 1
            days = sorted({row.day for row in report.rows})
            db.execute(
                """INSERT INTO provider_report_snapshots
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(product_id,source_id,month,breakdown) DO UPDATE SET
                   revision=excluded.revision, generation=excluded.generation,
                   content_sha256=excluded.content_sha256,
                   object_updated_at=excluded.object_updated_at,
                   retrieved_at=excluded.retrieved_at,
                   imported_at=excluded.imported_at, metric=excluded.metric,
                   date_basis=excluded.date_basis, row_count=excluded.row_count,
                   reported_days=excluded.reported_days""",
                (
                    *key,
                    revision,
                    generation,
                    digest,
                    object_updated_at,
                    retrieved_at,
                    timestamp,
                    report.metric,
                    report.date_basis,
                    len(report.rows),
                    json.dumps(days),
                ),
            )
            db.execute(
                """DELETE FROM provider_report_rows
                   WHERE product_id=? AND source_id=? AND month=? AND breakdown=?""",
                key,
            )
            db.executemany(
                "INSERT INTO provider_report_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        *key,
                        position,
                        row.day,
                        row.country,
                        row.traffic_source,
                        row.search_term,
                        row.utm_source,
                        row.utm_campaign,
                        row.acquisitions,
                        row.visitors,
                        str(row.conversion_rate)
                        if row.conversion_rate is not None
                        else None,
                    )
                    for position, row in enumerate(report.rows)
                ],
            )
            self.service._audit(
                db,
                workspace,
                product_id,
                "provider_report.replaced" if old else "provider_report.created",
            )
            result = {"status": "replaced" if old else "created", "revision": revision}
            if _commit_hook is not None:
                _commit_hook.after_write(db, result)
            return result

    @staticmethod
    def _public_snapshot(row):
        result = {
            key: row[key]
            for key in (
                "source_id",
                "month",
                "breakdown",
                "revision",
                "generation",
                "content_sha256",
                "object_updated_at",
                "retrieved_at",
                "imported_at",
                "metric",
                "date_basis",
                "row_count",
            )
        }
        result.update(
            reported_days=json.loads(row["reported_days"]),
            coverage="reported_rows" if row["row_count"] else "empty",
            completeness="not_asserted",
        )
        return result

    def read_snapshot(
        self,
        workspace,
        product_id,
        source_id,
        month,
        breakdown,
        *,
        limit=500,
        offset=0,
        revision=None,
    ):
        _selection(month, breakdown)
        _integer(limit, 1, 1000)
        _integer(offset, 0, 100_000)
        if revision is not None:
            _integer(revision, 1)
        if offset and revision is None:
            raise ServiceError("Pin the report revision before reading another page")
        key = (product_id, source_id, month, breakdown)
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self._source(db, workspace, product_id, source_id)
            snapshot = self._snapshot(db, key)
            if snapshot is None:
                raise SnapshotNotFound("Report snapshot not found")
            if revision is not None and revision != snapshot["revision"]:
                raise ServiceError("Report changed; reload the first page")
            rows = [
                dict(row)
                for row in db.execute(
                    """SELECT day,country,traffic_source,search_term,
                          utm_source,utm_campaign,acquisitions,visitors,conversion_rate
                   FROM provider_report_rows
                   WHERE product_id=? AND source_id=? AND month=? AND breakdown=?
                   ORDER BY position LIMIT ? OFFSET ?""",
                    (*key, limit, offset),
                )
            ]
            next_offset = offset + len(rows)
            return {
                "source": self._public_source(source),
                "snapshot": self._public_snapshot(snapshot),
                "rows": rows,
                "next_offset": next_offset
                if next_offset < snapshot["row_count"]
                else None,
            }

    def list_snapshots(self, workspace, product_id, source_id, *, limit=100, offset=0):
        _integer(limit, 1, 1000)
        _integer(offset)
        with self.service.db() as db:
            db.execute("BEGIN")
            self._source(db, workspace, product_id, source_id)
            return [
                self._public_snapshot(row)
                for row in db.execute(
                    """SELECT * FROM provider_report_snapshots
                   WHERE product_id=? AND source_id=?
                   ORDER BY month DESC, breakdown LIMIT ? OFFSET ?""",
                    (product_id, source_id, limit, offset),
                )
            ]
