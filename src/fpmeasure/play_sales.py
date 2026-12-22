"""Optional Google Play sales per app, turned on by its owner.

Google's estimated sales report covers the whole developer account, lists single
orders and needs a financial permission. Nothing is requested before the owner
turns this on, only daily sums of the one app are stored, and turning it off
deletes them.

The sums are prices without tax, before Google's fee, from all customers. The
report does not say when a buyer installed the app, so this is never a return on
ad spend.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from datetime import UTC, date, datetime, timedelta

from fpmeasure.accounts import PermissionDenied
from fpmeasure.connectors.google_play import ReportError
from fpmeasure.connectors.google_play_download import DownloadError, GooglePlayDownloader
from fpmeasure.connectors.google_play_sales import parse_sales
from fpmeasure.maintenance import _print
from fpmeasure.meta_connections import MetaSpendRuntime
from fpmeasure.overall_economics import final_sales_day
from fpmeasure.service import ServiceError

FIRST_MONTHS = 3
# Raise this when the parser learns to read a report differently, for example a new order status:
# months imported with older rules are then read again.
RULES = 1
PERMISSION = "View financial data, orders, and cancellation data survey responses"


def _month(day, back=0):
    number = day.year * 12 + day.month - 1 - back
    return f"{number // 12:04d}-{number % 12 + 1:02d}"


def _months(first, last):
    """Every month from one "YYYY-MM" to another."""
    count = (int(last[:4]) - int(first[:4])) * 12 + int(last[5:]) - int(first[5:])
    return [_month(date.fromisoformat(last + "-01"), back) for back in range(count, -1, -1)]


class PlaySales:
    def __init__(self, accounts, play, *, clock=time.time, downloader_factory=GooglePlayDownloader):
        self.accounts, self.service, self.play = accounts, accounts.service, play
        self.clock, self.downloader_factory = clock, downloader_factory
        self.changed = threading.Event()  # wakes the import after it is turned on
        with self.service.db() as db:
            db.execute("""
            CREATE TABLE IF NOT EXISTS google_play_sales_connections (
              product_id TEXT PRIMARY KEY REFERENCES products(id), workspace TEXT NOT NULL,
              connected INTEGER NOT NULL, revision INTEGER NOT NULL,
              created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
              last_sync_at INTEGER, last_status TEXT,
              bucket TEXT NOT NULL, checked_at INTEGER, built_at INTEGER, first_day TEXT)""")
            db.execute("""
            CREATE TABLE IF NOT EXISTS google_play_sales_months (
              product_id TEXT NOT NULL REFERENCES products(id), month TEXT NOT NULL,
              generation TEXT NOT NULL, rules INTEGER NOT NULL, PRIMARY KEY(product_id, month))""")
            db.execute("""
            CREATE TABLE IF NOT EXISTS google_play_sales (
              product_id TEXT NOT NULL REFERENCES products(id), month TEXT NOT NULL, day TEXT NOT NULL,
              currency TEXT NOT NULL, orders INTEGER NOT NULL, refunds INTEGER NOT NULL, unknown INTEGER NOT NULL,
              sales TEXT NOT NULL, refunded TEXT NOT NULL, PRIMARY KEY(product_id, month, day, currency))""")

    def _owner(self, db, account_id, workspace, product_id):
        self.accounts._account(db, account_id)
        if self.accounts._authorize(db, account_id, workspace, "members") != "owner":
            raise PermissionDenied("Workspace owner required")
        # An archived app too: its owner must still be able to delete its sales.
        if db.execute("SELECT 1 FROM products WHERE id=? AND workspace=?", (product_id, workspace)).fetchone() is None:
            raise ServiceError("Product not found or access denied")

    @staticmethod
    def _row(db, workspace, product_id):
        return db.execute(
            "SELECT * FROM google_play_sales_connections WHERE workspace=? AND product_id=?", (workspace, product_id)
        ).fetchone()

    def _reader(self, workspace, product_id):
        """Email, downloader and saved row of the Google Play reader, or None without one."""
        try:
            found = self.play.saved_source(workspace, product_id)
            if found is None:
                return None
            (email, _, make), saved = found
            return email, make(self.downloader_factory), saved
        except Exception:  # noqa: BLE001 - never repeat what was wrong with a key
            raise DownloadError("credential_configuration") from None

    def get(self, account_id, workspace, product_id):
        with self.service.db() as db:
            self._owner(db, account_id, workspace, product_id)
        return self._shown(workspace, product_id)

    def _shown(self, workspace, product_id):
        with self.service.db() as db:
            row = self._row(db, workspace, product_id)
            unknown = db.execute(
                "SELECT COALESCE(SUM(unknown),0) FROM google_play_sales WHERE product_id=?", (product_id,)).fetchone()[0]
        try:
            reader = self._reader(workspace, product_id)
        except DownloadError:
            reader = None
        return {
            "connected": bool(row and row["connected"]), "revision": row["revision"] if row else 0,
            "reader_email": reader[0] if reader else None,
            "last_sync_at": row["last_sync_at"] if row else None, "last_status": row["last_status"] if row else None,
            "from": row["first_day"] if row else None, "through": final_sales_day(row["built_at"]) if row else None,
            "unknown_orders": unknown,
        }

    def _check_access(self, reader):
        """Ask Google for the newest archive. An account without sales yet has none."""
        email, downloader, saved = reader
        today = datetime.fromtimestamp(self.clock(), UTC).date()
        for back in (0, 1):
            try:
                downloader.fetch_sales(bucket=saved["bucket"], month=_month(today, back))
                return
            except DownloadError as error:
                if error.code == "permission_denied":
                    raise ServiceError(
                        f'Google Play did not let {email} read sales. If it already has the account permission "{PERMISSION}", '
                        "try again later. A new permission may not work right away."
                    ) from None
                if error.code != "report_not_ready":
                    raise ServiceError("Google Play sales could not be read; try again shortly") from None

    def connect(self, account_id, workspace, product_id, *, expected_revision):
        with self.service.db() as db:
            self._owner(db, account_id, workspace, product_id)
        if type(expected_revision) is not int:
            raise ServiceError("The connection changed; reload before retrying")
        try:
            reader = self._reader(workspace, product_id)
        except DownloadError:
            reader = None
        if reader is None:
            raise ServiceError("Connect Google Play reports first")
        if not reader[2]["enabled"]:
            raise ServiceError("Turn on Google Play imports first")
        with self.service.db() as db:
            self.service._product(db, workspace, product_id)
        self._check_access(reader)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if (old["revision"] if old else 0) != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            now = int(self.clock())
            self._forget(db, product_id)
            db.execute(
                "INSERT OR REPLACE INTO google_play_sales_connections VALUES (?,?,1,?,?,?,NULL,NULL,?,NULL,NULL,NULL)",
                (product_id, workspace, expected_revision + 1, old["created_at"] if old else now, now, reader[2]["bucket"]),
            )
            self.accounts._audit(db, account_id, workspace, product_id, "google_play_sales.connected")
        self.changed.set()
        return self._shown(workspace, product_id)

    @staticmethod
    def _forget(db, product_id):
        for name in ("google_play_sales", "google_play_sales_months"):
            db.execute(f"DELETE FROM {name} WHERE product_id=?", (product_id,))

    def disconnect(self, account_id, workspace, product_id, *, expected_revision):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if old is None or old["revision"] != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            self._forget(db, product_id)
            db.execute(
                "UPDATE google_play_sales_connections SET revision=revision+1,connected=0,updated_at=?,last_sync_at=NULL,"
                "last_status=NULL,checked_at=NULL,built_at=NULL,first_day=NULL WHERE product_id=?",
                (int(self.clock()), product_id),
            )
            self.accounts._audit(db, account_id, workspace, product_id, "google_play_sales.disconnected")
        return self._shown(workspace, product_id)

    def sync_all(self):
        """Import sales for every app that uses them. One failure never stops the rest."""
        with self.service.db() as db:
            rows = [
                dict(r) for r in db.execute(
                    "SELECT c.* FROM google_play_sales_connections c JOIN products p ON p.id=c.product_id AND p.archived=0 "
                    "WHERE c.connected=1 ORDER BY c.product_id"
                )
            ]
        result = {"connections": len(rows), "rows": 0, "errors": 0}
        for row in rows:
            try:
                result["rows"] += self._sync(row)
                continue
            except DownloadError as error:
                status = error.code
            except ReportError:
                status = "invalid_report"
            except Exception:  # noqa: BLE001 - recorded by kind, never with data
                status = "internal"
            result["errors"] += 1
            # A failure that cannot be recorded, for example while the database is locked, must not stop the rest.
            with contextlib.suppress(sqlite3.Error), self.service.db() as db:
                db.execute(
                    "UPDATE google_play_sales_connections SET last_sync_at=?,last_status=? WHERE product_id=? AND revision=?",
                    (int(self.clock()), status, row["product_id"], row["revision"]),
                )
        return result

    @staticmethod
    def _same_reader(saved, current):
        fields = ("source_id", "revision", "binding_revision", "enabled", "bucket")
        return current is not None and all(saved[field] == current[field] for field in fields)

    def _sync(self, row):
        reader = self._reader(row["workspace"], row["product_id"])
        if reader is None:
            raise DownloadError("credential_configuration")
        _, downloader, saved = reader
        if not saved["enabled"]:
            raise DownloadError("source_disabled")
        with self.service.db() as db:
            stored = {r["month"]: r["generation"] if r["rules"] == RULES else None for r in db.execute(
                "SELECT * FROM google_play_sales_months WHERE product_id=?", (row["product_id"],))}
        # Another bucket is another developer account: its numbers must not mix with the old ones.
        moved = saved["bucket"] != row["bucket"]
        if moved:
            stored = {}
        now = int(self.clock())
        today = datetime.fromtimestamp(now, UTC).date()
        if moved or row["checked_at"] is None:
            first = _month(today, FIRST_MONTHS - 1)
        else:  # the month before may still get late orders and refunds
            first = _month(datetime.fromtimestamp(row["checked_at"], UTC).date(), 1)
            first = min([first, *(month for month, generation in stored.items() if generation is None)])
        # Read everything first, so a failure leaves the earlier sums and their last day as they were.
        reports, built = [], []
        for month in _months(first, _month(today)):
            try:
                found = downloader.fetch_sales(bucket=saved["bucket"], month=month, known_generation=stored.get(month))
            except DownloadError as error:
                if error.code != "report_not_ready" or month in stored:
                    raise
                continue  # the account has no file for this month
            built.append(int(datetime.fromisoformat(found.object_updated_at.replace("Z", "+00:00")).timestamp()))
            if found.data is not None:
                reports.append((month, found.generation, parse_sales(found.data, package_name=saved["package_name"], month=month)))
        if not built:
            raise DownloadError("report_not_ready")  # no file at all says nothing about sales
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._row(db, row["workspace"], row["product_id"])
            if current is None or not current["connected"] or current["revision"] != row["revision"]:
                return 0  # turned off while Google was answering
            if not self._same_reader(saved, self.play.saved_row(db, row["workspace"], row["product_id"])):
                return 0  # the Google Play reader changed meanwhile; the next pass uses the new one
            if moved:
                self._forget(db, row["product_id"])
            for month, generation, report in reports:
                db.execute("DELETE FROM google_play_sales WHERE product_id=? AND month=?", (row["product_id"], month))
                db.executemany("INSERT INTO google_play_sales VALUES (?,?,?,?,?,?,?,?,?)", [
                    (row["product_id"], month, r.day, r.currency, r.orders, r.refunds, r.unknown, str(r.sales), str(r.refunded))
                    for r in report.rows])
                db.execute("INSERT OR REPLACE INTO google_play_sales_months VALUES (?,?,?,?)",
                           (row["product_id"], month, generation, RULES))
            db.execute(
                "UPDATE google_play_sales_connections SET last_sync_at=?,last_status='ok',bucket=?,checked_at=?,built_at=?,first_day=? "
                "WHERE product_id=?",
                (now, saved["bucket"], now, min(now, max(built)),
                 first + "-01" if moved or not row["first_day"] else min(row["first_day"], first + "-01"), row["product_id"]),
            )
        return sum(len(report.rows) for _, _, report in reports)


def _bank_rates(since, until):
    from fpmeasure.connectors.nbp import fetch_pln_rates

    return fetch_pln_rates(since, until)


class PlaySalesRuntime(MetaSpendRuntime):
    """Imports exchange rates and sales at start-up, once per interval and right after they are turned on."""

    EVENT = "google_play_sales"

    def __init__(self, connections, interval_seconds, *, log=_print, rates=_bank_rates):
        super().__init__(connections, interval_seconds, log=log)
        self.rates = rates

    def sync(self):
        result = self.connections.sync_all()
        return result | {"rates": self._import_rates() if result["connections"] else 0}

    def _import_rates(self):
        """Rates for the months a first import reads and a week before them, in ranges the bank allows."""
        today, count = datetime.fromtimestamp(self.connections.clock(), UTC).date(), 0
        try:
            for since, until in ((today - timedelta(days=110), today - timedelta(days=94)), (today - timedelta(days=93), today)):
                rows = self.rates(since, until)
                self.service.import_exchange_rates(rows, "nbp")
                count += len(rows)
        except Exception:  # noqa: BLE001 - sales still import, and the report names the currencies without a rate
            return None
        return count
