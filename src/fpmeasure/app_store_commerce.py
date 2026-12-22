"""Store App Store purchases and subscription events per campaign, and whole-app daily totals.

Separate from the download-report pipeline: these rows are summed aggregates
used for campaign revenue and trial starts. A period is replaced only by an
instance with the same or a later processing date.
"""

from __future__ import annotations

import threading
import time
from datetime import date, timedelta

import anyio

from fpmeasure.connectors.app_store import ReportError
from fpmeasure.connectors.app_store_commerce import parse_commerce, parse_totals
from fpmeasure.maintenance import _print

REPORTS = {
    "downloads": frozenset({"App Downloads Detailed", "App Store Downloads Detailed"}),
    "purchases": frozenset({"App Store Purchases Detailed"}),
    "subscription_events": frozenset({"App Store Subscription Event Report Detailed"}),
    # Names a campaign within days, long before its downloads appear in any report.
    "engagement": frozenset({"App Store Discovery and Engagement Detailed"}),
}
# Daily downloads come from the customer's report source. A week of engagement only repeats its days.
NOT_READ = {("downloads", "DAILY"), ("engagement", "WEEKLY")}
# Standard reports: the whole app, without campaigns. Apple offers the downloads one daily only.
TOTALS = {
    "downloads_total": frozenset({"App Downloads Standard", "App Store Downloads Standard"}),
    "purchases_total": frozenset({"App Store Purchases Standard"}),
}
GRANULARITIES = ("DAILY", "WEEKLY", "MONTHLY")
BATCH = 20


class AppStoreCommerce:
    def __init__(self, service, *, clock=time.time):
        self.service, self.clock = service, clock
        with service.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS app_store_commerce_instances (
              product_id TEXT NOT NULL REFERENCES products(id), family TEXT NOT NULL,
              granularity TEXT NOT NULL, instance_id TEXT NOT NULL, processing_date TEXT NOT NULL,
              status TEXT NOT NULL, imported_at INTEGER NOT NULL,
              PRIMARY KEY(product_id,family,granularity,instance_id));
            CREATE TABLE IF NOT EXISTS app_store_commerce_periods (
              product_id TEXT NOT NULL REFERENCES products(id), family TEXT NOT NULL,
              granularity TEXT NOT NULL, period_start TEXT NOT NULL, period_end TEXT NOT NULL,
              processing_date TEXT NOT NULL,
              PRIMARY KEY(product_id,family,granularity,period_start));
            CREATE TABLE IF NOT EXISTS app_store_commerce_rows (
              product_id TEXT NOT NULL REFERENCES products(id), family TEXT NOT NULL,
              granularity TEXT NOT NULL, period_start TEXT NOT NULL, campaign TEXT NOT NULL,
              territory TEXT NOT NULL, item TEXT NOT NULL, count INTEGER,
              proceeds_usd REAL, sales_usd REAL, paying_users INTEGER,
              PRIMARY KEY(product_id,family,granularity,period_start,campaign,territory,item));
            CREATE TABLE IF NOT EXISTS app_store_total_days (
              product_id TEXT NOT NULL REFERENCES products(id), family TEXT NOT NULL, day TEXT NOT NULL,
              processing_date TEXT NOT NULL, PRIMARY KEY(product_id,family,day));
            CREATE TABLE IF NOT EXISTS app_store_totals (
              product_id TEXT NOT NULL REFERENCES products(id), family TEXT NOT NULL, day TEXT NOT NULL,
              item TEXT NOT NULL, source_type TEXT NOT NULL, count INTEGER, proceeds_usd REAL,
              PRIMARY KEY(product_id,family,day,item,source_type));
            """)

    def known(self, product_id, family, granularity):
        with self.service.db() as db:
            return {
                r[0] for r in db.execute(
                    "SELECT instance_id FROM app_store_commerce_instances "
                    "WHERE product_id=? AND family=? AND granularity=?",
                    (product_id, family, granularity),
                )
            }

    def _mark(self, db, product_id, family, granularity, instance_id, processing_date, status):
        db.execute(
            "INSERT OR REPLACE INTO app_store_commerce_instances VALUES (?,?,?,?,?,?,?)",
            (product_id, family, granularity, instance_id, processing_date, status, int(self.clock())),
        )

    def store(self, product_id, family, granularity, instance_id, processing_date, rows):
        periods = {}
        for row in rows:
            periods.setdefault(row["period_start"], row["period_end"])
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            scope = (product_id, family, granularity)
            for start, end in periods.items():
                current = db.execute(
                    "SELECT processing_date FROM app_store_commerce_periods "
                    "WHERE product_id=? AND family=? AND granularity=? AND period_start=?",
                    (*scope, start),
                ).fetchone()
                if current is not None and current[0] > processing_date:
                    continue  # a later instance already describes this period
                db.execute(
                    "DELETE FROM app_store_commerce_rows "
                    "WHERE product_id=? AND family=? AND granularity=? AND period_start=?",
                    (*scope, start),
                )
                db.execute(
                    "INSERT OR REPLACE INTO app_store_commerce_periods VALUES (?,?,?,?,?,?)",
                    (*scope, start, end, processing_date),
                )
                db.executemany(
                    "INSERT INTO app_store_commerce_rows VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    [
                        (*scope, start, r["campaign"], r["territory"], r["item"], r["count"],
                         r["proceeds_usd"], r["sales_usd"], r["paying_users"])
                        for r in rows if r["period_start"] == start
                    ],
                )
            self._mark(db, *scope, instance_id, processing_date, "imported")

    def store_totals(self, product_id, family, instance_id, processing_date, rows):
        """Replace each reported day as a whole, unless a later instance already described it."""
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            for day in sorted({r["day"] for r in rows}):
                current = db.execute(
                    "SELECT processing_date FROM app_store_total_days WHERE product_id=? AND family=? AND day=?",
                    (product_id, family, day),
                ).fetchone()
                if current is not None and current[0] > processing_date:
                    continue
                db.execute("DELETE FROM app_store_totals WHERE product_id=? AND family=? AND day=?",
                           (product_id, family, day))
                db.execute("INSERT OR REPLACE INTO app_store_total_days VALUES (?,?,?,?)",
                           (product_id, family, day, processing_date))
                db.executemany(
                    "INSERT INTO app_store_totals VALUES (?,?,?,?,?,?,?)",
                    [(product_id, family, day, r["item"], r["source_type"], r["count"], r["proceeds_usd"])
                     for r in rows if r["day"] == day],
                )
            self._mark(db, product_id, family, "DAILY", instance_id, processing_date, "imported")

    def _import(self, product_id, app_id, family, granularity, instance):
        processed = instance["processing_date"]
        if family in TOTALS:
            rows = parse_totals(instance["segments"], family=family, app_id=app_id, processing_date=processed)
            self.store_totals(product_id, family, instance["instance_id"], processed, rows)
        else:
            rows = parse_commerce(instance["segments"], family=family, app_id=app_id,
                                  granularity=granularity, processing_date=processed)
            self.store(product_id, family, granularity, instance["instance_id"], processed, rows)

    async def sync(self, provider, product_id, app_id, request_id):
        """Import report instances not seen before. One bad report never blocks the rest."""
        result = {"imported": 0, "failed": 0, "errors": 0}
        wanted = [(family, names, granularity) for family, names in REPORTS.items() for granularity in GRANULARITIES
                  if (family, granularity) not in NOT_READ]
        wanted += [(family, names, "DAILY") for family, names in TOTALS.items()]
        for family, names, granularity in wanted:
            skip = await anyio.to_thread.run_sync(self.known, product_id, family, granularity)
            try:
                instances = await provider.fetch_report_segments(
                    app_id=app_id, request_id=request_id, names=names,
                    granularity=granularity, skip=skip, limit=BATCH,
                )
            except Exception:  # noqa: BLE001 - provider errors carry no report data here
                result["errors"] += 1
                continue
            for instance in instances:
                try:
                    await anyio.to_thread.run_sync(
                        self._import, product_id, app_id, family, granularity, instance)
                    result["imported"] += 1
                except ReportError:  # an unreadable report is recorded, not retried
                    result["failed"] += 1
                    await anyio.to_thread.run_sync(self._failed, product_id, family, granularity, instance)
                except Exception:  # noqa: BLE001 - a busy database, for example: the next pass retries
                    result["errors"] += 1
        return result

    def _failed(self, product_id, family, granularity, instance):
        with self.service.db() as db:
            self._mark(db, product_id, family, granularity, instance["instance_id"],
                       str(instance.get("processing_date", ""))[:10], "failed")


def _nbp_rates(since, until):
    from fpmeasure.connectors.nbp import fetch_usd_pln

    return fetch_usd_pln(since, until)


class CommerceRuntime:
    """Imports purchases, subscription events and exchange rates at start-up and once per interval."""

    def __init__(self, connections, commerce, interval_seconds, *, log=_print, rates=_nbp_rates):
        self.connections, self.commerce, self.log, self.rates = connections, commerce, log, rates
        self.service = commerce.service
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self._thread = None

    def step(self):
        """One pass; never raises, so neither start-up nor the thread can die."""
        try:
            line = {"event": "app_store_commerce", "status": "ok", "products": 0,
                    "imported": 0, "failed": 0, "errors": 0, "rates": 0}
            try:
                today = date.fromtimestamp(self.commerce.clock())
                rows = self.rates(today - timedelta(days=45), today)
                self.commerce.service.import_exchange_rates(rows, "nbp")
                line["rates"] = len(rows)
            except Exception:  # noqa: BLE001 - rates are optional; reports still import
                line["rates"] = None
            for reader in self.connections.commerce_readers():
                if self._stop.is_set():
                    break
                result = anyio.run(
                    self.commerce.sync, reader["provider"], reader["product_id"],
                    reader["app_id"], reader["request_id"],
                )
                line["products"] += 1
                for key in ("imported", "failed", "errors"):
                    line[key] += result[key]
        except Exception as error:  # noqa: BLE001 - logged by type, never with data
            line = {"event": "app_store_commerce", "status": "error", "error": type(error).__name__}
        try:
            self.log(line)
        except Exception:  # noqa: BLE001 - a broken log stream must not stop imports
            pass
        return line

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Commerce runtime already started or stopped")
        self._thread = threading.Thread(target=self._run, name="fpmeasure-app-store-commerce", daemon=True)
        self._thread.start()

    def _run(self):
        self.step()
        while not self._stop.wait(self.interval_seconds):
            self.step()

    def stop(self, timeout=2):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True
