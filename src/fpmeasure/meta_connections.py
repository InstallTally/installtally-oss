"""Owner-managed Meta Ads connection per app and its daily spend import.

One read-only access token per app, encrypted at rest and never returned. The
import attaches each ad's spend to the campaign link the ad points to; ads that
point elsewhere are ignored. Nothing is ever written to the ad account.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import date, timedelta

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fpmeasure.accounts import PermissionDenied
from fpmeasure.connectors.meta import MetaError, check_account, fetch_link_spend
from fpmeasure.maintenance import _print
from fpmeasure.provider_login import create_requests, erase_expired
from fpmeasure.service import ServiceError

SOURCE = "meta_ads"
PUBLIC = ("ad_account_id", "revision", "currency", "last_sync_at", "last_status", "last_rows")


class MetaConnections:
    MAX_CONNECTIONS = 1000

    def __init__(self, accounts, keys, *, clock=time.time, check=check_account, fetch=fetch_link_spend):
        self.accounts, self.service, self.keys = accounts, accounts.service, keys
        self.clock, self.check, self.fetch = clock, check, fetch
        self.changed = threading.Event()  # wakes the import after a connection is saved
        with self.service.db() as db:
            db.execute("""
            CREATE TABLE IF NOT EXISTS meta_ad_connections (
              product_id TEXT PRIMARY KEY REFERENCES products(id), workspace TEXT NOT NULL,
              ad_account_id TEXT NOT NULL, currency TEXT NOT NULL, revision INTEGER NOT NULL,
              key_id TEXT, nonce BLOB, ciphertext BLOB,
              created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
              last_sync_at INTEGER, last_status TEXT, last_rows INTEGER)""")
            create_requests(db, "meta_login")

    @staticmethod
    def _aad(row, key_id):
        return json.dumps(
            ["fpmeasure-provider-v1", "meta_ads", "access_token", row["workspace"], row["product_id"],
             row["ad_account_id"], row["revision"], key_id],
            separators=(",", ":"),
        ).encode()

    def _open(self, row):
        try:
            return AESGCM(self.keys._keys[row["key_id"]]).decrypt(
                row["nonce"], row["ciphertext"], self._aad(row, row["key_id"])
            ).decode()
        except Exception:  # noqa: BLE001 - any failure means the stored token is unusable
            raise MetaError("credential_configuration") from None

    def _owner(self, db, account_id, workspace, product_id):
        self.accounts._account(db, account_id)
        if self.accounts._authorize(db, account_id, workspace, "members") != "owner":
            raise PermissionDenied("Workspace owner required")
        return self.service._product(db, workspace, product_id)

    @staticmethod
    def _row(db, workspace, product_id):
        return db.execute(
            "SELECT * FROM meta_ad_connections WHERE workspace=? AND product_id=?", (workspace, product_id)
        ).fetchone()

    @staticmethod
    def _public(row):
        if row is None:
            return {"connected": False} | dict.fromkeys(PUBLIC) | {"revision": 0}
        return {"connected": row["ciphertext"] is not None} | {k: row[k] for k in PUBLIC}

    def get(self, account_id, workspace, product_id):
        with self.service.db() as db:
            self._owner(db, account_id, workspace, product_id)
            return self._public(self._row(db, workspace, product_id))

    def connect(self, account_id, workspace, product_id, *, ad_account_id, access_token, expected_revision):
        with self.service.db() as db:
            self._owner(db, account_id, workspace, product_id)
        if (
            not isinstance(ad_account_id, str)
            or not re.fullmatch(r"[1-9][0-9]{4,19}", ad_account_id)
            or not isinstance(access_token, str)
            or not re.fullmatch(r"[A-Za-z0-9_|.-]{30,1000}", access_token)
            or type(expected_revision) is not int
        ):
            raise ServiceError("Invalid Meta ad account ID or access token")
        try:
            currency = self.check(ad_account_id, access_token)
        except MetaError as error:
            raise ServiceError({
                "rate_limited": "Meta is limiting requests for this ad account; try again in an hour",
                "transport": "Meta could not be reached; try again shortly",
            }.get(error.code, "Meta did not accept this token for this ad account")) from None
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if (old["revision"] if old else 0) != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            if (old is None or old["ciphertext"] is None) and db.execute(
                "SELECT count(*) FROM meta_ad_connections WHERE ciphertext IS NOT NULL"
            ).fetchone()[0] >= self.MAX_CONNECTIONS:
                raise ServiceError("Meta connection capacity reached")
            now, revision = int(self.clock()), expected_revision + 1
            row = dict(workspace=workspace, product_id=product_id, ad_account_id=ad_account_id, revision=revision)
            key_id, nonce = self.keys.active_key, secrets.token_bytes(12)
            ciphertext = AESGCM(self.keys._keys[key_id]).encrypt(nonce, access_token.encode(), self._aad(row, key_id))
            db.execute(
                "INSERT INTO meta_ad_connections VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL) "
                "ON CONFLICT(product_id) DO UPDATE SET ad_account_id=excluded.ad_account_id,"
                "currency=excluded.currency,revision=excluded.revision,key_id=excluded.key_id,"
                "nonce=excluded.nonce,ciphertext=excluded.ciphertext,updated_at=excluded.updated_at,"
                "last_sync_at=NULL,last_status=NULL,last_rows=NULL",
                (product_id, workspace, ad_account_id, currency, revision, key_id, nonce, ciphertext,
                 old["created_at"] if old else now, now),
            )
            self.accounts._audit(db, account_id, workspace, product_id,
                                 "meta_ads.replaced" if old else "meta_ads.connected")
            public = self._public(self._row(db, workspace, product_id))
        self.changed.set()
        return public

    def disconnect(self, account_id, workspace, product_id, *, expected_revision):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if old is None or old["revision"] != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            db.execute(
                "UPDATE meta_ad_connections SET revision=revision+1,key_id=NULL,nonce=NULL,ciphertext=NULL,"
                "updated_at=? WHERE product_id=?",
                (int(self.clock()), product_id),
            )
            self.accounts._audit(db, account_id, workspace, product_id, "meta_ads.disconnected")
            return self._public(self._row(db, workspace, product_id))

    def sync_all(self, today):
        """Import the last week of spend for every connected app. One failure never stops the rest."""
        with self.service.db() as db:
            erase_expired(db, "meta_login", self.clock())
            rows = [
                dict(r) for r in db.execute(
                    "SELECT c.* FROM meta_ad_connections c JOIN products p ON p.id=c.product_id AND p.archived=0 "
                    "WHERE c.ciphertext IS NOT NULL ORDER BY c.product_id"
                )
            ]
        result = {"connections": len(rows), "rows": 0, "errors": 0}
        prefix = self.service.public_url + "/r/"
        for row in rows:
            status, imported = "ok", 0
            try:
                spend = self.fetch(row["ad_account_id"], self._open(row), today - timedelta(days=7), today)
                links = {
                    link["slug"]: link for link in self.service.list_links(row["workspace"], row["product_id"])
                    if not link["test_mode"]
                }
                batch = []
                for item in spend:
                    url = item["link_url"]
                    link = links.get(re.split(r"[/?#]", url[len(prefix):], maxsplit=1)[0]) if url.startswith(prefix) else None
                    if link is None:
                        continue  # the ad points somewhere else
                    batch.append({
                        "day": item["day"], "channel": link["channel"], "campaign": link["campaign_token"],
                        "ad": item["ad_id"], "country": link["country"], "currency": item["currency"],
                        "spend": item["spend"], "clicks": item["clicks"], "platform": item["platform"],
                    })
                if batch:
                    self.service.import_spend(row["workspace"], row["product_id"], batch, SOURCE)
                imported = len(batch)
                result["rows"] += imported
            except MetaError as error:
                status = error.code
            except Exception:  # noqa: BLE001 - recorded by kind, never with data
                status = "internal"
            if status != "ok":
                result["errors"] += 1
            with self.service.db() as db:
                db.execute(
                    "UPDATE meta_ad_connections SET last_sync_at=?,last_status=?,last_rows=? "
                    "WHERE product_id=? AND revision=?",
                    (int(self.clock()), status, imported if status == "ok" else None,
                     row["product_id"], row["revision"]),
                )
        return result


class MetaSpendRuntime:
    """Imports Meta spend at start-up, once per interval and right after a connection is saved."""

    EVENT = "meta_spend"

    def __init__(self, connections, interval_seconds, *, log=_print):
        self.connections, self.service, self.log = connections, connections.service, log
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self._thread = None

    def sync(self):
        return self.connections.sync_all(date.fromtimestamp(self.connections.clock()))

    def step(self):
        """One pass; never raises, so neither start-up nor the thread can die."""
        try:
            line = {"event": self.EVENT, "status": "ok"} | self.sync()
        except Exception as error:  # noqa: BLE001 - logged by type, never with data
            line = {"event": self.EVENT, "status": "error", "error": type(error).__name__}
        try:
            self.log(line)
        except Exception:  # noqa: BLE001 - a broken log stream must not stop imports
            pass
        return line

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError(f"{self.EVENT} runtime already started or stopped")
        self._thread = threading.Thread(target=self._run, name="fpmeasure-" + self.EVENT.replace("_", "-"), daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            self.connections.changed.clear()
            self.step()
            self.connections.changed.wait(self.interval_seconds)

    def stop(self, timeout=2):
        self._stop.set()
        self.connections.changed.set()
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True
