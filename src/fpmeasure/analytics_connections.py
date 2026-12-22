"""Optional, owner-managed Google Analytics connection per app.

Google Play reports arrive days late. An app that already uses Google Analytics
records the campaign of the same link at the first open, usually by the next
day. This imports only that: Android first opens per day for the app's own
campaign links. It is an early count next to Google Play's, never added to it.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import sqlite3
import threading
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fpmeasure.accounts import PermissionDenied
from fpmeasure.connectors.google_analytics import PROPERTY_ID, AnalyticsError, GoogleAnalyticsReader
from fpmeasure.connectors.google_play_download import DownloadError
from fpmeasure.meta_connections import MetaSpendRuntime
from fpmeasure.provider_login import create_requests, erase_expired
from fpmeasure.service import ServiceError

# Google may still correct a day for two days after it ends.
CORRECTED_DAYS = 3
REFUSED = {
    "api_disabled": "Turn on the Google Analytics Data API in the Google Cloud project of this service account, then try again",
    "permission_denied": "Google Analytics did not let this service account in. Check the property ID and that its email "
                         "is added to the property as a Viewer",
    "authentication": "Google rejected the key of this service account",
    "credential_configuration": "Google rejected the key of this service account",
}
LOGIN_REFUSED = {
    "permission_denied": "This Google account cannot read that property. Choose another property or continue with "
                         "another Google account",
    "authentication": "Google ended this connection; continue with Google again",
}
DISCONNECT = ("UPDATE analytics_connections SET revision=revision+1,connected=0,key_id=NULL,nonce=NULL,ciphertext=NULL,"
              "updated_at=? ")
# reader: the Google Play identity is used by reference; an own key or a Google sign-in is stored here, encrypted.
TABLE = """(
  product_id TEXT PRIMARY KEY REFERENCES products(id), workspace TEXT NOT NULL,
  property_id TEXT NOT NULL, time_zone TEXT NOT NULL,
  reader TEXT NOT NULL CHECK(reader IN ('google_play','own_key','google_login')), reader_email TEXT NOT NULL,
  connected INTEGER NOT NULL, revision INTEGER NOT NULL,
  key_id TEXT, nonce BLOB, ciphertext BLOB,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
  last_sync_at INTEGER, last_status TEXT, through TEXT)"""


class AnalyticsConnections:
    MAX_CONNECTIONS = 1000

    def __init__(self, accounts, keys, *, play=None, clock=time.time, reader_factory=GoogleAnalyticsReader,
                 login_config=None):
        self.accounts, self.service, self.keys, self.play = accounts, accounts.service, keys, play
        self.clock, self.reader_factory, self.login_config = clock, reader_factory, login_config
        self.changed = threading.Event()  # wakes the import after a connection is saved
        with self.service.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS analytics_connections " + TABLE)
            if "google_login" not in db.execute(
                "SELECT sql FROM sqlite_master WHERE name='analytics_connections'"
            ).fetchone()[0]:
                # The first release allowed two kinds of reader. SQLite cannot change a check, so the table is rebuilt once.
                db.executescript(f"""
                BEGIN IMMEDIATE;
                CREATE TABLE analytics_connections_rebuilt {TABLE};
                INSERT INTO analytics_connections_rebuilt SELECT * FROM analytics_connections;
                DROP TABLE analytics_connections;
                ALTER TABLE analytics_connections_rebuilt RENAME TO analytics_connections;
                COMMIT;
                """)
            create_requests(db, "analytics_login")
            db.execute("""
            CREATE TABLE IF NOT EXISTS analytics_first_opens (
              product_id TEXT NOT NULL REFERENCES products(id), campaign TEXT NOT NULL, day TEXT NOT NULL,
              users INTEGER NOT NULL CHECK(users>=0), PRIMARY KEY(product_id, campaign, day))""")

    @staticmethod
    def _aad(row, key_id):
        secret = "refresh_token" if row["reader"] == "google_login" else "service_account"
        return json.dumps(
            ["fpmeasure-provider-v1", "google_analytics", secret, row["workspace"], row["product_id"],
             row["property_id"], row["revision"], key_id],
            separators=(",", ":"),
        ).encode()

    def _owner(self, db, account_id, workspace, product_id):
        self.accounts._account(db, account_id)
        if self.accounts._authorize(db, account_id, workspace, "members") != "owner":
            raise PermissionDenied("Workspace owner required")
        return self.service._product(db, workspace, product_id)

    @staticmethod
    def _row(db, workspace, product_id):
        return db.execute(
            "SELECT * FROM analytics_connections WHERE workspace=? AND product_id=?", (workspace, product_id)
        ).fetchone()

    def _play_reader(self, workspace, product_id):
        try:
            return self.play.saved_reader(workspace, product_id) if self.play is not None else None
        except DownloadError:
            return None

    def _public(self, db, workspace, product_id):
        row = self._row(db, workspace, product_id)
        fields = ("property_id", "reader", "reader_email", "revision", "last_sync_at", "last_status", "through")
        first_opens, campaigns = db.execute(
            "SELECT COALESCE(SUM(users),0),COUNT(DISTINCT campaign) FROM analytics_first_opens WHERE product_id=? AND users>0",
            (product_id,),
        ).fetchone()
        return {
            "connected": bool(row and row["connected"]),
            **{k: row[k] if row else None for k in fields}, "revision": row["revision"] if row else 0,
            "first_opens": first_opens, "campaigns": campaigns,
        }

    def _shown(self, workspace, product_id):
        with self.service.db() as db:
            public = self._public(db, workspace, product_id)
        play = self._play_reader(workspace, product_id)
        if play and public["reader"] == "google_play":
            public["reader_email"] = play[0]  # it is used by reference, so a new Play key changes who reads
        public["reader_email"] = public["reader_email"] or None  # a Google sign-in is kept without its address
        return public | {"google_play_reader": {"email": play[0], "managed": play[1]} if play else None}

    def get(self, account_id, workspace, product_id):
        with self.service.db() as db:
            self._owner(db, account_id, workspace, product_id)
        return self._shown(workspace, product_id)

    def _secret(self, row):
        return json.loads(AESGCM(self.keys._keys[row["key_id"]]).decrypt(
            row["nonce"], row["ciphertext"], self._aad(row, row["key_id"])))

    def login_reader(self, refresh_token):
        """Reads as the person who continued with Google."""
        return self.reader_factory({
            "type": "authorized_user", "client_id": self.login_config.client_id,
            "client_secret": self.login_config.client_secret, "refresh_token": refresh_token})

    def _reader(self, row):
        """The reader of a saved connection; any failure means its key is unusable."""
        try:
            if row["reader"] == "google_play":
                return self._play_reader(row["workspace"], row["product_id"])[2](self.reader_factory)
            secret = self._secret(row)
            return self.login_reader(**secret) if row["reader"] == "google_login" else self.reader_factory(secret)
        except Exception:  # noqa: BLE001 - never repeat what was wrong with a key
            raise AnalyticsError("credential_configuration") from None

    def _yesterday(self, time_zone):
        """The last whole day where the property counts. A wrong guess only shifts the import by some hours."""
        try:
            zone = ZoneInfo(time_zone)
        except Exception:  # noqa: BLE001 - unknown name or no time zone data on this host
            zone = UTC
        return datetime.fromtimestamp(self.clock(), zone).date() - timedelta(days=1)

    def connect(self, account_id, workspace, product_id, *, property_id, credentials, expected_revision,
                login_token=None):
        """Save a property and the identity that reads it.

        `login_token` comes only from a finished Google sign-in. Without it and without credentials, a key uploaded for
        this connection stays in use; otherwise the Google Play one is used.
        """
        with self.service.db() as db:
            self._owner(db, account_id, workspace, product_id)
            saved = self._row(db, workspace, product_id)
        if (
            not isinstance(property_id, str)
            or not re.fullmatch(PROPERTY_ID, property_id)
            or type(expected_revision) is not int
        ):
            raise ServiceError("Enter the property ID from Google Analytics: digits only, for example 123456789")
        if login_token is None and credentials is None and saved and saved["connected"] and saved["reader"] == "own_key":
            try:
                credentials = self._secret(saved)
            except Exception:  # noqa: BLE001 - never repeat what was wrong with a key
                raise ServiceError("Choose the JSON key of a Google service account") from None
        if login_token is not None:
            kind, safe, email = "google_login", {"refresh_token": login_token}, ""
            make = lambda factory: self.login_reader(login_token)  # noqa: E731
        elif credentials is None:
            play = self._play_reader(workspace, product_id)
            if play is None:
                raise ServiceError("Choose the JSON key of a Google service account")
            kind, safe, (email, _, make) = "google_play", None, play
        else:
            kind, safe = "own_key", self._safe(credentials)
            email, make = safe["client_email"], lambda factory: factory(safe)
        try:
            yesterday = self._yesterday("UTC")
            # Links are named with fp_ and a code, so this asks for access and the time zone, not for any campaign.
            zone = make(self.reader_factory).first_opens(property_id, ["fp_"], yesterday, yesterday)["time_zone"]
        except (AnalyticsError, DownloadError) as error:
            refused = LOGIN_REFUSED if kind == "google_login" else REFUSED
            raise ServiceError(refused.get(error.code, "Google Analytics could not be read; try again shortly")) from None
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if (old["revision"] if old else 0) != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            if not (old and old["connected"]) and db.execute(
                "SELECT count(*) FROM analytics_connections WHERE connected=1"
            ).fetchone()[0] >= self.MAX_CONNECTIONS:
                raise ServiceError("Google Analytics connection capacity reached")
            now, revision, through = int(self.clock()), expected_revision + 1, old["through"] if old else None
            if old and old["property_id"] != property_id:
                # Another property counts other people: its numbers must not mix with the old ones.
                db.execute("DELETE FROM analytics_first_opens WHERE product_id=?", (product_id,))
                through = None
            key_id = nonce = ciphertext = None
            if safe:
                key_id, nonce = self.keys.active_key, secrets.token_bytes(12)
                row = dict(workspace=workspace, product_id=product_id, property_id=property_id, revision=revision, reader=kind)
                ciphertext = AESGCM(self.keys._keys[key_id]).encrypt(nonce, json.dumps(safe).encode(), self._aad(row, key_id))
            db.execute(
                "INSERT OR REPLACE INTO analytics_connections VALUES (?,?,?,?,?,?,1,?,?,?,?,?,?,NULL,NULL,?)",
                (product_id, workspace, property_id, zone, kind, email, revision, key_id, nonce, ciphertext,
                 old["created_at"] if old else now, now, through),
            )
            self.accounts._audit(db, account_id, workspace, product_id,
                                 "google_analytics.replaced" if old else "google_analytics.connected")
        self.changed.set()
        return self._shown(workspace, product_id)

    def _safe(self, credentials):
        from fpmeasure.play_connections import _credential

        try:
            return _credential(credentials)
        except ServiceError:
            raise ServiceError("This is not the JSON key of a Google service account") from None

    def disconnect(self, account_id, workspace, product_id, *, expected_revision):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id)
            if old is None or old["revision"] != expected_revision:
                raise ServiceError("The connection changed; reload before retrying")
            db.execute(DISCONNECT + "WHERE product_id=?", (int(self.clock()), product_id))
            self.accounts._audit(db, account_id, workspace, product_id, "google_analytics.disconnected")
        return self._shown(workspace, product_id)

    def sync_all(self):
        """Import first opens for every connected app. One failure never stops the rest."""
        with self.service.db() as db:
            erase_expired(db, "analytics_login", self.clock())
            # An archived app cannot come back, and its owner has no page left to delete the secret.
            db.execute(DISCONNECT + "WHERE connected=1 AND product_id IN (SELECT id FROM products WHERE archived=1)",
                       (int(self.clock()),))
            rows = [
                dict(r) for r in db.execute(
                    "SELECT * FROM analytics_connections WHERE connected=1 ORDER BY product_id"
                )
            ]
        result = {"connections": len(rows), "rows": 0, "errors": 0}
        for row in rows:
            try:
                result["rows"] += self._sync(row)
                continue
            except AnalyticsError as error:
                status = error.code
            except Exception:  # noqa: BLE001 - recorded by kind, never with data
                status = "internal"
            result["errors"] += 1
            # A failure that cannot be recorded, for example while the database is locked, must not stop the rest.
            with contextlib.suppress(sqlite3.Error), self.service.db() as db:
                db.execute(
                    "UPDATE analytics_connections SET last_sync_at=?,last_status=? WHERE product_id=? AND revision=?",
                    (int(self.clock()), status, row["product_id"], row["revision"]),
                )
        return result

    def _sync(self, row):
        links = [link for link in self.service.list_links(row["workspace"], row["product_id"]) if not link["test_mode"]]
        until, found = self._yesterday(row["time_zone"]), {"time_zone": row["time_zone"], "rows": []}
        # Links are dated in UTC and the property may count in an earlier time zone.
        oldest = min((date.fromisoformat(link["created_at"][:10]) for link in links), default=until) - timedelta(days=1)
        since = oldest
        if row["through"]:
            since = max(oldest, date.fromisoformat(row["through"]) - timedelta(days=CORRECTED_DAYS))
        if links and since <= until:
            found = self._reader(row).first_opens(
                row["property_id"], sorted(link["campaign_token"] for link in links), since, until)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._row(db, row["workspace"], row["product_id"])
            if current is None or current["revision"] != row["revision"]:
                return 0  # changed or disconnected while Google was answering
            db.execute("DELETE FROM analytics_first_opens WHERE product_id=? AND day BETWEEN ? AND ?",
                       (row["product_id"], since.isoformat(), until.isoformat()))
            db.executemany("INSERT INTO analytics_first_opens VALUES (?,?,?,?)",
                           [(row["product_id"], r["campaign"], r["day"], r["users"]) for r in found["rows"]])
            db.execute(
                "UPDATE analytics_connections SET last_sync_at=?,last_status='ok',through=?,time_zone=? WHERE product_id=?",
                (int(self.clock()), until.isoformat(), found["time_zone"], row["product_id"]),
            )
        return len(found["rows"])


class AnalyticsRuntime(MetaSpendRuntime):
    """Imports first opens at start-up, once per interval and right after a connection is saved."""

    EVENT = "google_analytics"

    def sync(self):
        return self.connections.sync_all()
