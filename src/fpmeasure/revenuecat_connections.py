"""Owner-managed RevenueCat proceeds per campaign link, isolated by store.

Google Play does not say which campaign a purchase came from. An app that hands
the campaign of the install to RevenueCat lets RevenueCat split its proceeds by
that campaign. Import Google Play and explicitly authorized App Store proceeds for the
app's own campaign links. The secret key is encrypted at rest, never returned,
and sent only to RevenueCat. Nothing is ever written to RevenueCat.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fpmeasure.accounts import PermissionDenied
from fpmeasure.connectors.revenuecat import PROJECT_ID, RevenueCatError, fetch_proceeds
from fpmeasure.meta_connections import MetaSpendRuntime
from fpmeasure.service import ServiceError

# Refunds and late store notices still change a day for a while after it ends.
CORRECTED_DAYS = 30
# The first import goes back to the oldest link, but never further than this.
MAX_DAYS = 400
SECRET_KEY = re.compile(r"sk_[A-Za-z0-9_-]{20,200}")
PUBLIC_KEY = re.compile(r"(goog|appl|amzn|rcb|strp|test)_\S*")
REFUSED = {
    "auth": "RevenueCat did not accept this key. Use a secret API key (v2) with read access to Charts & Metrics",
    "not_found": "RevenueCat has no project with this ID for this key. Copy the project ID from the project where you created the key",
    "rate_limited": "RevenueCat is limiting requests; try again in a minute",
    "transport": "RevenueCat could not be reached; try again in a minute",
}
UNREADABLE = ("RevenueCat did not send proceeds by campaign for this project. "
              "Try again later, or write to hello@installtally.com if it keeps failing")
DISCONNECT = "UPDATE revenuecat_connections SET revision=revision+1,key_id=NULL,nonce=NULL,ciphertext=NULL,updated_at=? "
PUBLIC = ("project_id", "revision", "last_sync_at", "last_status", "through", "currency")


def _days(first, last):
    while first <= last:
        yield first.isoformat()
        first += timedelta(days=1)


class RevenueCatConnections:
    MAX_CONNECTIONS = 1000

    def __init__(self, accounts, keys, *, clock=time.time, fetch=fetch_proceeds):
        self.accounts, self.service, self.keys = accounts, accounts.service, keys
        self.clock, self.fetch = clock, fetch
        self.changed = threading.Event()  # wakes the import after a connection is saved
        with self.service.db() as db:
            db.execute("""
            CREATE TABLE IF NOT EXISTS revenuecat_connections (
              product_id TEXT PRIMARY KEY REFERENCES products(id), workspace TEXT NOT NULL,
              project_id TEXT NOT NULL, revision INTEGER NOT NULL,
              key_id TEXT, nonce BLOB, ciphertext BLOB,
              created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
              last_sync_at INTEGER, last_status TEXT, through TEXT, currency TEXT, asked TEXT)""")
            # A day with refunds can be below zero.
            db.execute("""
            CREATE TABLE IF NOT EXISTS revenuecat_proceeds (
              product_id TEXT NOT NULL REFERENCES products(id), campaign TEXT NOT NULL, day TEXT NOT NULL,
              currency TEXT NOT NULL, proceeds REAL NOT NULL, PRIMARY KEY(product_id, campaign, day))""")
            db.execute("""
            CREATE TABLE IF NOT EXISTS revenuecat_ios_sync (
              product_id TEXT PRIMARY KEY REFERENCES products(id), revision INTEGER NOT NULL,
              last_sync_at INTEGER, last_status TEXT, through TEXT, currency TEXT, asked TEXT)""")
            db.execute("""
            CREATE TABLE IF NOT EXISTS revenuecat_ios_proceeds (
              product_id TEXT NOT NULL REFERENCES products(id), campaign TEXT NOT NULL, day TEXT NOT NULL,
              currency TEXT NOT NULL, proceeds REAL NOT NULL, PRIMARY KEY(product_id, campaign, day))""")

    @staticmethod
    def _aad(row, key_id):
        return json.dumps(
            ["fpmeasure-provider-v1", "revenuecat", "secret_key", row["workspace"], row["product_id"],
             row["project_id"], row["revision"], key_id],
            separators=(",", ":"),
        ).encode()

    def _open(self, row):
        try:
            return AESGCM(self.keys._keys[row["key_id"]]).decrypt(
                row["nonce"], row["ciphertext"], self._aad(row, row["key_id"])
            ).decode()
        except Exception:  # noqa: BLE001 - any failure means the stored key is unusable
            raise RevenueCatError("credential_configuration") from None

    def _owner(self, db, account_id, workspace, product_id):
        self.accounts._account(db, account_id)
        if self.accounts._authorize(db, account_id, workspace, "members") != "owner":
            raise PermissionDenied("Workspace owner required")
        return self.service._product(db, workspace, product_id)

    @staticmethod
    def _row(db, workspace, product_id):
        return db.execute(
            "SELECT * FROM revenuecat_connections WHERE workspace=? AND product_id=?", (workspace, product_id)
        ).fetchone()

    def _public(self, db, workspace, product_id):
        row = self._row(db, workspace, product_id)
        campaigns = db.execute(
            "SELECT COUNT(DISTINCT campaign) FROM revenuecat_proceeds WHERE product_id=? AND proceeds>0", (product_id,)
        ).fetchone()[0]
        public = {k: row[k] if row else None for k in PUBLIC} | {"revision": row["revision"] if row else 0}
        ios = db.execute(
            "SELECT last_sync_at,last_status,through,currency FROM revenuecat_ios_sync WHERE product_id=? AND revision=?",
            (product_id, public["revision"]),
        ).fetchone()
        if ios:
            public["ios"] = dict(ios) | {"campaigns": db.execute(
                "SELECT COUNT(DISTINCT campaign) FROM revenuecat_ios_proceeds WHERE product_id=? AND proceeds<>0",
                (product_id,),
            ).fetchone()[0]}
        return {"connected": bool(row and row["ciphertext"] is not None)} | public | {"campaigns": campaigns}

    def get(self, account_id, workspace, product_id):
        with self.service.db() as db:
            self._owner(db, account_id, workspace, product_id)
            return self._public(db, workspace, product_id)

    def _yesterday(self):
        return datetime.fromtimestamp(self.clock(), UTC).date() - timedelta(days=1)

    def connect(self, account_id, workspace, product_id, *, project_id, api_key, expected_revision, include_ios=False):
        with self.service.db() as db:
            product = self._owner(db, account_id, workspace, product_id)
            config = json.loads(product["config"])
            if type(include_ios) is not bool or (include_ios and not config.get("ios_app_id")):
                raise ServiceError("An App Store app ID is required for iOS proceeds")
            if not config.get("android_package") and not include_ios:
                raise ServiceError("Select App Store proceeds for this app")
        if not isinstance(api_key, str) or PUBLIC_KEY.fullmatch(api_key.strip()):
            raise ServiceError("This is a public app key. Create a secret API key (v2) in RevenueCat instead")
        if (
            not isinstance(project_id, str)
            or not PROJECT_ID.fullmatch(project_id)
            or not SECRET_KEY.fullmatch(api_key)
            or type(expected_revision) is not int
        ):
            raise ServiceError("Invalid RevenueCat project ID or secret key")
        day = self._yesterday()
        try:
            options = {} if config.get("android_package") else {"store": "app_store"}
            self.fetch(project_id, api_key, day, day, "USD", **options)
        except RevenueCatError as error:
            raise ServiceError(REFUSED.get(error.code, UNREADABLE)) from None
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if (old["revision"] if old else 0) != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            if (old is None or old["ciphertext"] is None) and db.execute(
                "SELECT count(*) FROM revenuecat_connections WHERE ciphertext IS NOT NULL"
            ).fetchone()[0] >= self.MAX_CONNECTIONS:
                raise ServiceError("InstallTally cannot take more RevenueCat connections right now. Write to hello@installtally.com")
            now, revision = int(self.clock()), expected_revision + 1
            row = dict(workspace=workspace, product_id=product_id, project_id=project_id, revision=revision)
            key_id, nonce = self.keys.active_key, secrets.token_bytes(12)
            ciphertext = AESGCM(self.keys._keys[key_id]).encrypt(nonce, api_key.encode(), self._aad(row, key_id))
            # A new key may read another project, so the next import starts over.
            if old and old["project_id"] != project_id:
                db.execute("DELETE FROM revenuecat_proceeds WHERE product_id=?", (product_id,))
                db.execute("DELETE FROM revenuecat_ios_proceeds WHERE product_id=?", (product_id,))
            db.execute("DELETE FROM revenuecat_ios_sync WHERE product_id=?", (product_id,))
            if include_ios:
                db.execute("INSERT INTO revenuecat_ios_sync(product_id,revision) VALUES (?,?)", (product_id, revision))
            db.execute(
                "INSERT INTO revenuecat_connections VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,NULL,NULL) "
                "ON CONFLICT(product_id) DO UPDATE SET project_id=excluded.project_id,revision=excluded.revision,"
                "key_id=excluded.key_id,nonce=excluded.nonce,ciphertext=excluded.ciphertext,updated_at=excluded.updated_at,"
                "last_sync_at=NULL,last_status=NULL,through=NULL,currency=NULL,asked=NULL",
                (product_id, workspace, project_id, revision, key_id, nonce, ciphertext, old["created_at"] if old else now, now),
            )
            self.accounts._audit(db, account_id, workspace, product_id,
                                 "revenuecat.replaced" if old else "revenuecat.connected")
            public = self._public(db, workspace, product_id)
        self.changed.set()
        return public

    def disconnect(self, account_id, workspace, product_id, *, expected_revision):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if old is None or old["revision"] != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            db.execute(DISCONNECT + "WHERE product_id=?", (int(self.clock()), product_id))
            self.accounts._audit(db, account_id, workspace, product_id, "revenuecat.disconnected")
            return self._public(db, workspace, product_id)

    def sync_all(self):
        """Import proceeds for every connected app. One failure never stops the rest."""
        with self.service.db() as db:
            # An archived app cannot come back, and its owner has no page left to delete the key.
            db.execute(DISCONNECT + "WHERE ciphertext IS NOT NULL AND product_id IN (SELECT id FROM products WHERE archived=1)",
                       (int(self.clock()),))
            connections = [dict(r) for r in db.execute(
                "SELECT c.*, p.config FROM revenuecat_connections c JOIN products p ON p.id=c.product_id "
                "WHERE c.ciphertext IS NOT NULL ORDER BY c.product_id")]
            ios = {r["product_id"]: dict(r) for r in db.execute("SELECT * FROM revenuecat_ios_sync")}
        result = {"connections": len(connections), "rows": 0, "errors": 0}
        rows = [row for row in connections if json.loads(row["config"]).get("android_package")]
        rows.extend([row | ios[row["product_id"]] | {"ios": True} for row in connections
                     if ios.get(row["product_id"], {}).get("revision") == row["revision"]])
        for row in rows:
            try:
                result["rows"] += self._sync(row)
                continue
            except RevenueCatError as error:
                status = error.code
            except Exception:  # noqa: BLE001 - recorded by kind, never with data
                status = "internal"
            result["errors"] += 1
            # A failure that cannot be recorded, for example while the database is locked, must not stop the rest.
            with contextlib.suppress(sqlite3.Error), self.service.db() as db:
                table = "revenuecat_ios_sync" if row.get("ios") else "revenuecat_connections"
                db.execute(
                    f"UPDATE {table} SET last_sync_at=?,last_status=? WHERE product_id=? AND revision=?",
                    (int(self.clock()), status, row["product_id"], row["revision"]),
                )
        return result

    def _read(self, row, key, since, until, currency):
        options = {"store": "app_store"} if row.get("ios") else {}
        found = self.fetch(row["project_id"], key, since, until, currency, **options)
        if found["currency"] != currency:
            raise RevenueCatError("currency")  # proceeds in another currency than asked for are treated as a refusal
        return found

    def _sync(self, row):
        ios = row.get("ios", False)
        proceeds_table = "revenuecat_ios_proceeds" if ios else "revenuecat_proceeds"
        status_table = "revenuecat_ios_sync" if ios else "revenuecat_connections"
        until = self._yesterday()
        links = [link for link in self.service.list_links(row["workspace"], row["product_id"]) if not link["test_mode"]]
        started = {link["campaign_token"]: date.fromisoformat(link["created_at"][:10]) for link in links}
        # Links are dated in UTC, and a purchase can come in on the evening before.
        oldest = max(min(started.values(), default=until) - timedelta(days=1), until - timedelta(days=MAX_DAYS))
        with self.service.db() as db:
            # Prefer spend on the current platform, then the latest day and the larger sum.
            spent = db.execute(
                "SELECT currency,platform=? AS preferred FROM spend WHERE product_id=? GROUP BY preferred,currency "
                "ORDER BY preferred DESC, MAX(day) DESC, SUM(spend) DESC, currency LIMIT 1",
                ("ios" if ios else "android", row["product_id"]),
            ).fetchone()
        wanted = spent["currency"] if spent else "USD"
        recent = oldest if row["through"] is None else max(
            oldest, date.fromisoformat(row["through"]) - timedelta(days=CORRECTED_DAYS))
        # Proceeds stored in US dollars because RevenueCat refused the spend currency on an earlier run.
        fell_back = row["through"] is not None and row["asked"] == wanted and row["currency"] != wanted
        # Everything again after a new key, in a new spend currency, or once RevenueCat accepts the refused one.
        everything = row["through"] is None or row["asked"] != wanted or fell_back
        since = oldest if everything else recent
        # Without a read, rows that stay keep the currency they were stored in.
        found = {"currency": wanted if everything else row["currency"], "rows": []}
        if links and since <= until:
            key = self._open(row)
            try:
                found = self._read(row, key, since, until, wanted)
            except RevenueCatError as error:
                if error.code != "currency" or wanted == "USD":
                    raise
                # RevenueCat converts to a fixed list of currencies; it refuses on the first month, so a retry is cheap.
                # Spend in another currency cannot be compared, but the proceeds stay in view.
                everything = not fell_back
                since = oldest if everything else recent
                found = self._read(row, key, since, until, "USD")
        first, last = since.isoformat(), until.isoformat()
        proceeds = defaultdict(float)
        for item in found["rows"]:
            if (item["campaign"] in started and first <= item["day"] <= last
                    and (not ios or (item["proceeds"] and item["day"] >= started[item["campaign"]].isoformat()))):
                proceeds[(item["campaign"], item["day"])] += item["proceeds"]
        with self.service.db() as db:
            kept = None if everything else db.execute(
                f"SELECT MIN(day) FROM {proceeds_table} WHERE product_id=? AND proceeds<>0 AND day<?",
                (row["product_id"], first),
            ).fetchone()[0]
        # Until RevenueCat ties money to one of these links, the app may not pass the campaign on: unknown, not zero.
        # From then on a day without a purchase is zero, so the return covers every day read.
        proven = min([day for (_, day), amount in proceeds.items() if round(amount, 2)] + ([kept] if kept else []),
                     default=None)
        hidden = found.get("partial", [])
        if proven and not ios:
            for token, day in started.items():
                for each in _days(max(since, day, date.fromisoformat(proven)), until):
                    # RevenueCat put smaller campaigns under "Other" on these days; this one may be in there.
                    if not any(p["since"] <= each <= p["until"] and token not in p["campaigns"] for p in hidden):
                        proceeds.setdefault((token, each), 0.0)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._row(db, row["workspace"], row["product_id"])
            if current is None or current["revision"] != row["revision"]:
                return 0  # changed or disconnected while RevenueCat was answering
            if everything:
                db.execute(f"DELETE FROM {proceeds_table} WHERE product_id=?", (row["product_id"],))
            else:
                db.execute(f"DELETE FROM {proceeds_table} WHERE product_id=? AND day BETWEEN ? AND ?",
                           (row["product_id"], first, last))
            db.executemany(f"INSERT INTO {proceeds_table} VALUES (?,?,?,?,?)", [
                (row["product_id"], token, day, found["currency"], round(amount, 2))
                for (token, day), amount in sorted(proceeds.items())])
            db.execute(
                f"UPDATE {status_table} SET last_sync_at=?,last_status='ok',through=?,currency=?,asked=? "
                "WHERE product_id=?",
                (int(self.clock()), last if links else row["through"], found["currency"], wanted, row["product_id"]),
            )
        return len(proceeds)


class RevenueCatRuntime(MetaSpendRuntime):
    """Imports proceeds at start-up, once per interval and right after a connection is saved."""

    EVENT = "revenuecat"

    def sync(self):
        return self.connections.sync_all()
