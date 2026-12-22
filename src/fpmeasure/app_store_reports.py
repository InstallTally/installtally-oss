"""Typed Apple report storage for trusted adapters, not a customer import route.

Apple corrections replace complete period partitions by processingDate. These
tables never write generic install totals or combine overlapping report variants.
The calling boundary must verify account roles and authenticated Apple provenance.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from dataclasses import asdict
from datetime import date

from fpmeasure.connectors.app_store import ReportError, parse_download_instance
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import SnapshotNotFound, _integer


def _day(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            raise ValueError()
        date.fromisoformat(value)
    except ValueError:
        raise ServiceError("Invalid report period date") from None


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class AppStoreReports:
    def __init__(self, service, *, clock=time.time, initialize=True):
        self.service, self.clock = service, clock
        if not initialize:
            return
        with service.db() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS app_store_sources (
                    product_id TEXT NOT NULL REFERENCES products(id),
                    source_id TEXT NOT NULL, app_id TEXT NOT NULL,
                    request_id TEXT NOT NULL, report_id TEXT NOT NULL,
                    variant TEXT NOT NULL, granularity TEXT NOT NULL,
                    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                    binding_revision INTEGER NOT NULL CHECK(binding_revision>=1),
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY(product_id,source_id));
                CREATE TABLE IF NOT EXISTS app_store_instances (
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                    instance_id TEXT NOT NULL, processing_date TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL, segment_ids TEXT NOT NULL,
                    reported_periods TEXT NOT NULL, retrieved_at INTEGER NOT NULL,
                    imported_at INTEGER NOT NULL,
                    PRIMARY KEY(product_id,source_id,instance_id),
                    FOREIGN KEY(product_id,source_id)
                        REFERENCES app_store_sources(product_id,source_id));
                CREATE TABLE IF NOT EXISTS app_store_periods (
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                    period_start TEXT NOT NULL, period_end TEXT NOT NULL,
                    processing_date TEXT NOT NULL, instance_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK(revision>=1),
                    content_sha256 TEXT NOT NULL, retrieved_at INTEGER NOT NULL,
                    imported_at INTEGER NOT NULL, row_count INTEGER NOT NULL,
                    PRIMARY KEY(product_id,source_id,period_start),
                    FOREIGN KEY(product_id,source_id,instance_id)
                        REFERENCES app_store_instances(
                            product_id,source_id,instance_id));
                CREATE TABLE IF NOT EXISTS app_store_rows (
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                    period_start TEXT NOT NULL, position INTEGER NOT NULL,
                    dimensions TEXT NOT NULL, count INTEGER,
                    PRIMARY KEY(product_id,source_id,period_start,position),
                    FOREIGN KEY(product_id,source_id,period_start)
                        REFERENCES app_store_periods(
                            product_id,source_id,period_start));
            """)
            layouts = {
                "app_store_sources": "product_id source_id app_id request_id report_id "
                "variant granularity enabled binding_revision created_at",
                "app_store_instances": "product_id source_id instance_id "
                "processing_date content_sha256 segment_ids reported_periods "
                "retrieved_at imported_at",
                "app_store_periods": "product_id source_id period_start period_end "
                "processing_date instance_id revision content_sha256 retrieved_at "
                "imported_at row_count",
                "app_store_rows": "product_id source_id period_start "
                "position dimensions count",
            }
            primary_keys = {
                "app_store_sources": ["product_id", "source_id"],
                "app_store_instances": ["product_id", "source_id", "instance_id"],
                "app_store_periods": ["product_id", "source_id", "period_start"],
                "app_store_rows": [
                    "product_id",
                    "source_id",
                    "period_start",
                    "position",
                ],
            }
            references = {
                "app_store_sources": [("products", "product_id", "id")],
                "app_store_instances": [
                    ("app_store_sources", k, k) for k in ("product_id", "source_id")
                ],
                "app_store_periods": [
                    ("app_store_instances", k, k)
                    for k in ("product_id", "source_id", "instance_id")
                ],
                "app_store_rows": [
                    ("app_store_periods", k, k)
                    for k in ("product_id", "source_id", "period_start")
                ],
            }
            integers = {
                "enabled",
                "binding_revision",
                "created_at",
                "retrieved_at",
                "imported_at",
                "revision",
                "row_count",
                "position",
                "count",
            }
            for table, columns in layouts.items():
                kind = db.execute(
                    "SELECT type FROM sqlite_master WHERE name=?", (table,)
                ).fetchone()
                info = db.execute(f"PRAGMA table_info({table})").fetchall()
                actual = [r[1] for r in info]
                keys = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
                foreign = db.execute(f"PRAGMA foreign_key_list({table})").fetchall()
                if (
                    kind is None
                    or kind[0] != "table"
                    or actual != columns.split()
                    or keys != primary_keys[table]
                    or any(
                        r[2] != ("INTEGER" if r[1] in integers else "TEXT")
                        or bool(r[3]) != (r[1] != "count")
                        for r in info
                    )
                    or len({r[0] for r in foreign}) != 1
                    or [(r[2], r[3], r[4]) for r in sorted(foreign, key=lambda r: r[1])]
                    != references[table]
                    or any(
                        tuple(r[5:8]) != ("NO ACTION", "NO ACTION", "NONE")
                        for r in foreign
                    )
                ):
                    raise sqlite3.DatabaseError("Incompatible App Store report schema")

    def _source(self, db, workspace, product_id, source_id, *, enabled=False):
        product = self.service._product(db, workspace, product_id)
        source = db.execute(
            "SELECT * FROM app_store_sources WHERE product_id=? AND source_id=?",
            (product_id, source_id),
        ).fetchone()
        if source is None:
            raise ServiceError("Data source not found or access denied")
        if source["app_id"] != json.loads(product["config"]).get("ios_app_id"):
            raise ServiceError("Source identity no longer matches product")
        if enabled and not source["enabled"]:
            raise ServiceError("Data source is disabled")
        return source

    @staticmethod
    def _public_source(row):
        return {
            **{
                k: row[k]
                for k in (
                    "source_id",
                    "app_id",
                    "variant",
                    "granularity",
                    "binding_revision",
                    "created_at",
                )
            },
            "enabled": bool(row["enabled"]),
            "provider": "app_store",
            "privacy": "thresholded_and_noised"
            if row["variant"] == "detailed"
            else "standard_aggregate",
        }

    def bind(
        self,
        workspace,
        product_id,
        source_id,
        app_id,
        request_id,
        report_id,
        *,
        variant="standard",
        granularity="DAILY",
    ):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._bind(
                db,
                workspace,
                product_id,
                source_id,
                app_id,
                request_id,
                report_id,
                variant=variant,
                granularity=granularity,
            )

    def _bind(
        self,
        db,
        workspace,
        product_id,
        source_id,
        app_id,
        request_id,
        report_id,
        *,
        variant="standard",
        granularity="DAILY",
    ):
        if not isinstance(source_id, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9_-]{0,62}", source_id
        ):
            raise ServiceError("Invalid source identifier")
        if not isinstance(app_id, str) or not re.fullmatch(r"[1-9][0-9]{4,19}", app_id):
            raise ServiceError("Invalid App Store identifier")
        for value in (request_id, report_id):
            if not isinstance(value, str) or not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", value
            ):
                raise ServiceError("Invalid report resource identifier")
        if (
            variant not in ("standard", "detailed")
            or granularity not in ("DAILY", "WEEKLY", "MONTHLY")
            or (variant == "standard" and granularity != "DAILY")
        ):
            raise ServiceError("Unsupported report variant or granularity")
        product = self.service._product(db, workspace, product_id)
        if app_id != json.loads(product["config"]).get("ios_app_id"):
            raise ServiceError("Source app ID differs from registered product")
        old = db.execute(
            "SELECT * FROM app_store_sources WHERE product_id=? AND source_id=?",
            (product_id, source_id),
        ).fetchone()
        if old is not None:
            if tuple(
                old[k]
                for k in (
                    "app_id",
                    "request_id",
                    "report_id",
                    "variant",
                    "granularity",
                )
            ) != (app_id, request_id, report_id, variant, granularity):
                raise ServiceError(
                    "Source binding already exists with different settings"
                )
        else:
            db.execute(
                "INSERT INTO app_store_sources VALUES (?,?,?,?,?,?,?,1,1,?)",
                (
                    product_id,
                    source_id,
                    app_id,
                    request_id,
                    report_id,
                    variant,
                    granularity,
                    int(self.clock()),
                ),
            )
            self.service._audit(
                db, workspace, product_id, "app_store.bound:" + source_id
            )
        return self._public_source(self._source(db, workspace, product_id, source_id))

    def get_source(self, workspace, product_id, source_id):
        with self.service.db() as db:
            db.execute("BEGIN")
            return self._public_source(
                self._source(db, workspace, product_id, source_id)
            )

    def set_enabled(self, workspace, product_id, source_id, enabled):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._set_enabled(db, workspace, product_id, source_id, enabled)

    def _set_enabled(self, db, workspace, product_id, source_id, enabled):
        if type(enabled) is not bool:
            raise ServiceError("Source enabled must be a boolean")
        source = self._source(db, workspace, product_id, source_id)
        if bool(source["enabled"]) != enabled:
            db.execute(
                "UPDATE app_store_sources SET enabled=?,"
                "binding_revision=binding_revision+1 "
                "WHERE product_id=? AND source_id=?",
                (int(enabled), product_id, source_id),
            )
            self.service._audit(
                db,
                workspace,
                product_id,
                "app_store." + ("enabled:" if enabled else "disabled:") + source_id,
            )
        return self._public_source(self._source(db, workspace, product_id, source_id))

    @staticmethod
    def _period(db, key):
        return db.execute(
            "SELECT * FROM app_store_periods "
            "WHERE product_id=? AND source_id=? AND period_start=?",
            key,
        ).fetchone()

    async def download_instance(
        self, workspace, product_id, source_id, *, instance_id, downloader
    ):
        """Trusted worker entry point; recheck source authority after all I/O.

        The caller owns credential/role authorization. No write transaction is
        held over a network await, and no partial download reaches storage.
        """
        from functools import partial

        import anyio

        with self.service.db() as db:
            db.execute("BEGIN")
            source = dict(
                self._source(db, workspace, product_id, source_id, enabled=True)
            )
        result = await downloader.fetch(
            app_id=source["app_id"],
            request_id=source["request_id"],
            report_id=source["report_id"],
            instance_id=instance_id,
            variant=source["variant"],
            granularity=source["granularity"],
        )
        report = result.report
        if (
            report.app_id != source["app_id"]
            or report.instance_id != instance_id
            or report.variant != source["variant"]
            or report.granularity != source["granularity"]
        ):
            raise ServiceError("Downloaded report does not match the source")
        return await anyio.to_thread.run_sync(
            partial(
                self.replace_instance,
                workspace,
                product_id,
                source_id,
                segments=result.segments,
                expected_segment_ids=report.segment_ids,
                instance_id=instance_id,
                processing_date=report.processing_date,
                retrieved_at=result.retrieved_at,
                expected_binding_revision=source["binding_revision"],
            )
        )

    def replace_instance(
        self,
        workspace,
        product_id,
        source_id,
        *,
        segments,
        expected_segment_ids,
        instance_id,
        processing_date,
        retrieved_at,
        expected_binding_revision,
        _commit_hook=None,
    ):
        _integer(retrieved_at)
        _integer(expected_binding_revision, 1)
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self._source(db, workspace, product_id, source_id, enabled=True)
        try:
            report = parse_download_instance(
                segments,
                app_id=source["app_id"],
                variant=source["variant"],
                granularity=source["granularity"],
                instance_id=instance_id,
                expected_segment_ids=expected_segment_ids,
                processing_date=processing_date,
            )
        except ReportError as exc:
            raise ServiceError(str(exc)) from None
        partitions = {}
        for row in report.rows:
            partitions.setdefault(row.period_start, []).append(asdict(row))
        result = {
            "instance_id": instance_id,
            "processing_date": processing_date,
            "reported_periods": list(report.reported_periods),
            "status": "imported",
            "replaced_periods": [],
            "older_periods": [],
        }
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if _commit_hook is not None:
                _commit_hook.before_write(db)
            current = self._source(db, workspace, product_id, source_id, enabled=True)
            if current["binding_revision"] != expected_binding_revision:
                raise ServiceError(
                    "Source changed during retrieval; retry with current authority"
                )
            receipt = db.execute(
                "SELECT * FROM app_store_instances "
                "WHERE product_id=? AND source_id=? AND instance_id=?",
                (product_id, source_id, instance_id),
            ).fetchone()
            if receipt is not None:
                if receipt["content_sha256"] != report.content_sha256:
                    raise ServiceError(
                        "Conflicting content for an existing report instance"
                    )
                result["status"] = "unchanged"
                if _commit_hook is not None:
                    _commit_hook.after_write(db, result)
                return result
            imported_at = int(self.clock())
            db.execute(
                "INSERT INTO app_store_instances VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    product_id,
                    source_id,
                    instance_id,
                    processing_date,
                    report.content_sha256,
                    _json(report.segment_ids),
                    _json(report.reported_periods),
                    retrieved_at,
                    imported_at,
                ),
            )
            for start, rows in sorted(partitions.items()):
                rows.sort(key=_json)
                digest = hashlib.sha256(_json(rows).encode()).hexdigest()
                key = (product_id, source_id, start)
                old = self._period(db, key)
                if old is not None:
                    if processing_date < old["processing_date"]:
                        result["older_periods"].append(start)
                        continue
                    if processing_date == old["processing_date"]:
                        if digest != old["content_sha256"]:
                            raise ServiceError(
                                "Conflicting content for the same processing date"
                            )
                        continue
                    if retrieved_at < old["retrieved_at"]:
                        raise ServiceError(
                            "Retrieval time would move report freshness backwards"
                        )
                revision = old["revision"] + 1 if old else 1
                db.execute(
                    """INSERT INTO app_store_periods VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(product_id,source_id,period_start) DO UPDATE SET
                    period_end=excluded.period_end,processing_date=excluded.processing_date,
                    instance_id=excluded.instance_id,revision=excluded.revision,
                    content_sha256=excluded.content_sha256,retrieved_at=excluded.retrieved_at,
                    imported_at=excluded.imported_at,row_count=excluded.row_count""",
                    (
                        *key,
                        rows[0]["period_end"],
                        processing_date,
                        instance_id,
                        revision,
                        digest,
                        retrieved_at,
                        imported_at,
                        len(rows),
                    ),
                )
                db.execute(
                    "DELETE FROM app_store_rows WHERE product_id=? AND source_id=? "
                    "AND period_start=?",
                    key,
                )
                for position, row in enumerate(rows):
                    dimensions = {
                        k: v
                        for k, v in row.items()
                        if k not in {"period_start", "period_end", "count"}
                    }
                    db.execute(
                        "INSERT INTO app_store_rows VALUES (?,?,?,?,?,?)",
                        (*key, position, _json(dimensions), row["count"]),
                    )
                result["replaced_periods"].append(start)
            self.service._audit(
                db, workspace, product_id, "app_store.imported:" + source_id
            )
            if _commit_hook is not None:
                _commit_hook.after_write(db, result)
        return result

    @staticmethod
    def _public_period(row):
        return {
            **{
                k: row[k]
                for k in (
                    "period_start",
                    "period_end",
                    "processing_date",
                    "instance_id",
                    "revision",
                    "content_sha256",
                    "retrieved_at",
                    "imported_at",
                    "row_count",
                )
            },
            "metric": "app_store_download_events",
            "date_basis": "event_period_start",
            "completeness": "not_asserted",
            "coverage": "reported_rows",
        }

    def read_period(
        self,
        workspace,
        product_id,
        source_id,
        period_start,
        *,
        offset=0,
        limit=500,
        expected_revision=None,
    ):
        _day(period_start)
        _integer(offset, 0, 100_000)
        _integer(limit, 1, 1000)
        if expected_revision is not None:
            _integer(expected_revision, 1)
        if offset and expected_revision is None:
            raise ServiceError("Pin the report revision before reading another page")
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self._source(db, workspace, product_id, source_id)
            key = (product_id, source_id, period_start)
            snapshot = self._period(db, key)
            if snapshot is None:
                raise SnapshotNotFound("Report period not found")
            if (
                expected_revision is not None
                and expected_revision != snapshot["revision"]
            ):
                raise ServiceError("Report changed; reload the first page")
            rows = [
                {
                    "period_start": period_start,
                    "period_end": snapshot["period_end"],
                    **json.loads(r["dimensions"]),
                    "count": r["count"],
                }
                for r in db.execute(
                    "SELECT dimensions,count FROM app_store_rows WHERE product_id=? "
                    "AND source_id=? AND period_start=? "
                    "ORDER BY position LIMIT ? OFFSET ?",
                    (*key, limit, offset),
                )
            ]
            return {
                "source": self._public_source(source),
                "snapshot": self._public_period(snapshot),
                "rows": rows,
                "offset": offset,
                "next_offset": offset + len(rows)
                if offset + len(rows) < snapshot["row_count"]
                else None,
            }

    def list_periods(self, workspace, product_id, source_id, *, before=None, limit=100):
        _integer(limit, 1, 1000)
        if before is not None:
            _day(before)
        with self.service.db() as db:
            db.execute("BEGIN")
            source = self._source(db, workspace, product_id, source_id)
            rows = db.execute(
                "SELECT * FROM app_store_periods WHERE product_id=? AND source_id=? "
                "AND (? IS NULL OR period_start<?) ORDER BY period_start DESC LIMIT ?",
                (product_id, source_id, before, before, limit + 1),
            ).fetchall()
            return {
                "source": self._public_source(source),
                "periods": [self._public_period(r) for r in rows[:limit]],
                "next_before": rows[limit - 1]["period_start"]
                if len(rows) > limit
                else None,
            }
