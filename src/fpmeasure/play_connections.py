"""Owner-authorized Play source custody; no customer endpoint exposes secrets.

Only explicit composition enables this store. Keys live in private deployment
configuration, separately from SQLite/backups. A valid local key does not prove
Google permission or supported report availability.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fpmeasure.accounts import PermissionDenied
from fpmeasure.connectors.google_play_download import (
    DownloadError,
    GooglePlayDownloader,
)
from fpmeasure.credential_keys import ProviderKeyRing
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import StoreReports, _integer
from fpmeasure.sync_jobs import SyncJobs
from fpmeasure.sync_worker import Plan, Source


class ConnectionNotFound(ServiceError):
    pass


@dataclass(frozen=True)
class PlayConnectionConfig:
    keys: CredentialKeys = field(repr=False)
    interval_seconds: int = 300
    max_jobs: int = 12
    managed_readers: object = field(default=None, repr=False)

    @classmethod
    def from_config(cls, config):
        try:
            if not isinstance(config, dict) or set(config) - {
                "encryption",
                "interval_seconds",
                "max_jobs",
                "managed_readers",
            }:
                raise ValueError()
            keys = CredentialKeys.from_config(config.get("encryption"))
            interval = _integer(config.get("interval_seconds", 300), 60, 3600)
            max_jobs = _integer(config.get("max_jobs", 12), 1, 100)
            from fpmeasure.managed_play_readers import ManagedPlayReaders
            managed = ManagedPlayReaders.from_config(config["managed_readers"]) if "managed_readers" in config else None
            return cls(keys, interval, max_jobs, managed)
        except (ValueError, DownloadError):
            raise ValueError("Invalid customer Google Play configuration") from None


class CredentialKeys(ProviderKeyRing):
    @staticmethod
    def _aad(workspace, product_id, source_id, revision, key_id, package, bucket):
        return json.dumps(
            [
                "fpmeasure-provider-v1",
                "google_play",
                "service_account",
                workspace,
                product_id,
                source_id,
                revision,
                key_id,
                package,
                bucket,
            ],
            separators=(",", ":"),
        ).encode()

    def seal(self, data, workspace, product_id, source_id, revision, package, bucket):
        nonce = secrets.token_bytes(12)
        key_id = self.active_key
        aad = self._aad(
            workspace, product_id, source_id, revision, key_id, package, bucket
        )
        raw = json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
        return key_id, nonce, AESGCM(self._keys[key_id]).encrypt(nonce, raw, aad)

    def open(self, row):
        try:
            aad = self._aad(
                row["workspace"],
                row["product_id"],
                row["source_id"],
                row["revision"],
                row["key_id"],
                row["package_name"],
                row["bucket"],
            )
            plain = AESGCM(self._keys[row["key_id"]]).decrypt(
                row["nonce"], row["ciphertext"], aad
            )
            data = json.loads(plain)
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (InvalidTag, ValueError, TypeError, KeyError):
            raise DownloadError("configuration") from None


def _credential(info):
    try:
        if not isinstance(info, dict) or len(json.dumps(info).encode()) > 65536:
            raise ValueError()
        # Maintained Google signer verifies RSA/key format. No provider request.
        GooglePlayDownloader(info)
        safe = {
            k: info[k] for k in ("type", "client_email", "private_key", "token_uri")
        }
        if "private_key_id" in info:
            if (
                not isinstance(info["private_key_id"], str)
                or len(info["private_key_id"]) > 256
            ):
                raise ValueError()
            safe["private_key_id"] = info["private_key_id"]
        return safe
    except (ValueError, TypeError, RecursionError, DownloadError):
        raise ServiceError("Invalid Google Play service-account credential") from None


class PlayConnections:
    MAX_CONNECTIONS = 1000

    def __init__(
        self,
        accounts,
        keys,
        *,
        clock=time.time,
        downloader_factory=GooglePlayDownloader,
        initialize=True,
        managed_readers=None,
    ):
        if not isinstance(keys, CredentialKeys):
            raise ValueError("Explicit provider encryption keys required")
        self.accounts, self.service, self.keys = accounts, accounts.service, keys
        self.clock, self.downloader_factory = clock, downloader_factory
        self.managed_readers = managed_readers
        self.reports = StoreReports(self.service, clock=clock, initialize=initialize)
        self.jobs = SyncJobs(self.reports, clock=clock, initialize=initialize)
        if not initialize:
            return
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS provider_credentials (
                product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                workspace TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
                key_id TEXT, nonce BLOB, ciphertext BLOB,
                months_back INTEGER NOT NULL, breakdowns TEXT NOT NULL,
                created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                PRIMARY KEY(product_id,source_id),
                FOREIGN KEY(product_id,source_id)
                    REFERENCES provider_sources(product_id,source_id),
                CHECK((key_id IS NULL AND nonce IS NULL AND ciphertext IS NULL)
                      OR (key_id IS NOT NULL AND length(nonce)=12
                          AND ciphertext IS NOT NULL))
            )""")
            actual = [
                r[1] for r in db.execute("PRAGMA table_info(provider_credentials)")
            ]
            expected = (
                "product_id source_id workspace revision key_id nonce ciphertext "
                "months_back breakdowns created_at updated_at"
            ).split()
            kind = db.execute(
                "SELECT type FROM sqlite_master WHERE name='provider_credentials'"
            ).fetchone()
            if kind[0] != "table" or actual != expected:
                raise sqlite3.DatabaseError("Incompatible provider credential schema")

    def _owner(self, db, account_id, workspace, product_id):
        self.accounts._account(db, account_id)
        if self.accounts._authorize(db, account_id, workspace, "members") != "owner":
            raise PermissionDenied("Workspace owner required")
        return self.service._product(db, workspace, product_id)

    @staticmethod
    def _row(db, workspace, product_id, source_id):
        return db.execute(
            "SELECT c.*,s.package_name,s.bucket FROM provider_credentials c "
            "JOIN provider_sources s USING(product_id,source_id) "
            "WHERE c.workspace=? AND c.product_id=? AND c.source_id=?",
            (workspace, product_id, source_id),
        ).fetchone()

    def _public(self, db, workspace, product_id, source_id):
        row = self._row(db, workspace, product_id, source_id)
        if row is None:
            raise ConnectionNotFound("Customer source credentials not configured")
        return {
            "source": self.reports._public_source(
                self.reports._source(db, workspace, product_id, source_id)
            ),
            "credential_revision": row["revision"],
            "credential_state": "configured"
            if row["ciphertext"] is not None
            else "disconnected",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "months_back": row["months_back"],
            "breakdowns": json.loads(row["breakdowns"]),
            "access_verification": "not_asserted",
        }

    def get(self, account_id, workspace, product_id, source_id):
        with self.service.db() as db:
            db.execute("BEGIN")
            self._owner(db, account_id, workspace, product_id)
            return self._public(db, workspace, product_id, source_id)

    def saved_reader(self, workspace, product_id):
        """The Google identity that reads this app's Play reports: email, managed or not, and a maker of other readers.

        Trusted composition only. The caller checks the account, and shows no more than the email.
        """
        found = self.saved_source(workspace, product_id)
        return found and found[0]

    def saved_source(self, workspace, product_id):
        """The saved reader and its row (bucket, package and revisions), or None. Trusted composition only."""
        with self.service.db() as db:
            row = self.saved_row(db, workspace, product_id)
        if row is None:
            return None
        info = self.keys.open(row)
        if info.get("type") != "installtally_managed":
            return (info["client_email"], False, lambda kind: kind(info)), row
        if self.managed_readers is None:
            raise DownloadError("configuration")
        bound = (workspace, product_id, row["source_id"], row["bucket"])
        reader = info["target_email"], True, lambda kind: self.managed_readers.other_reader(kind, info, *bound)
        return reader, row

    @staticmethod
    def saved_row(db, workspace, product_id):
        return db.execute(
            "SELECT c.*,s.package_name,s.bucket,s.enabled,s.binding_revision FROM provider_credentials c "
            "JOIN provider_sources s USING(product_id,source_id) "
            "WHERE c.workspace=? AND c.product_id=? AND c.ciphertext IS NOT NULL "
            "ORDER BY s.enabled DESC,c.updated_at DESC,c.source_id LIMIT 1",
            (workspace, product_id),
        ).fetchone()

    def connect(self, account_id, workspace, product_id, source_id, bucket, credentials,
                *, expected_revision=0, months_back=3, breakdowns=None, authorization=None):
        return self._connect(account_id, workspace, product_id, source_id, bucket, credentials,
            expected_revision=expected_revision, months_back=months_back,
            breakdowns=breakdowns, authorization=authorization)

    def connect_managed(self, account_id, workspace, product_id, source_id, bucket,
                        *, expected_revision=0, months_back=3, breakdowns=None, authorization=None):
        """Trusted composition only; remote routes cannot select managed identities."""
        with self.service.db() as db:
            if authorization is not None:
                authorization(db, account_id, workspace)
            self._owner(db, account_id, workspace, product_id)
        if self.managed_readers is None:
            raise DownloadError("configuration")
        reference = self.managed_readers.reference(workspace, product_id, source_id, bucket)
        return self._connect(account_id, workspace, product_id, source_id, bucket, reference,
            expected_revision=expected_revision, months_back=months_back,
            breakdowns=breakdowns, authorization=authorization, managed=True)

    def _connect(
        self,
        account_id,
        workspace,
        product_id,
        source_id,
        bucket,
        credentials,
        *,
        expected_revision=0,
        months_back=3,
        breakdowns=None,
        authorization=None,
        managed=False,
    ):
        # Authorize before expensive key validation and again in the commit.
        with self.service.db() as db:
            if authorization is not None:
                authorization(db, account_id, workspace)
            self._owner(db, account_id, workspace, product_id)
        _integer(expected_revision, 0)
        _integer(months_back, 1, 24)
        breakdowns = ["country", "traffic_source"] if breakdowns is None else breakdowns
        if (
            not isinstance(breakdowns, list)
            or not 1 <= len(breakdowns) <= 2
            or any(
                type(x) is not str or x not in {"country", "traffic_source"}
                for x in breakdowns
            )
            or len(set(breakdowns)) != len(breakdowns)
        ):
            raise ServiceError("Invalid report breakdowns")
        safe = credentials if managed else _credential(credentials)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, account_id, workspace)
            product = self._owner(db, account_id, workspace, product_id)
            old = self._row(db, workspace, product_id, source_id)
            if (old["revision"] if old else 0) != expected_revision:
                raise ServiceError("Source credentials changed; reload before retrying")
            if (
                old is None
                and db.execute(
                    "SELECT 1 FROM provider_sources WHERE product_id=? AND source_id=?",
                    (product_id, source_id),
                ).fetchone()
            ):
                raise ServiceError(
                    "Existing source is operator-managed; use a new source identifier"
                )
            package = json.loads(product["config"]).get("android_package")
            if old is None or old["ciphertext"] is None:
                count = db.execute(
                    "SELECT count(*) FROM provider_credentials "
                    "WHERE ciphertext IS NOT NULL"
                ).fetchone()[0]
                if count >= self.MAX_CONNECTIONS:
                    raise ServiceError("Provider connection capacity reached")
            if old is not None and bucket is None:
                bucket = old["bucket"]
            self.reports._bind_google_play(
                db, workspace, product_id, source_id, package, bucket
            )
            revision = expected_revision + 1
            key_id, nonce, ciphertext = self.keys.seal(
                safe, workspace, product_id, source_id, revision, package, bucket
            )
            now = int(self.clock())
            if old:
                # Invalidate all in-flight authority without silently re-enabling.
                db.execute(
                    "UPDATE provider_sources SET binding_revision=binding_revision+1 "
                    "WHERE product_id=? AND source_id=?",
                    (product_id, source_id),
                )
            db.execute(
                """INSERT INTO provider_credentials VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(product_id,source_id) DO UPDATE SET
                revision=excluded.revision,
                key_id=excluded.key_id,nonce=excluded.nonce,ciphertext=excluded.ciphertext,
                months_back=excluded.months_back,breakdowns=excluded.breakdowns,
                updated_at=excluded.updated_at""",
                (
                    product_id,
                    source_id,
                    workspace,
                    revision,
                    key_id,
                    nonce,
                    ciphertext,
                    months_back,
                    json.dumps(breakdowns),
                    old["created_at"] if old else now,
                    now,
                ),
            )
            self.accounts._audit(
                db,
                account_id,
                workspace,
                product_id + ":" + source_id,
                "provider_credentials.replaced"
                if old
                else "provider_credentials.created",
            )
            return self._public(db, workspace, product_id, source_id)

    def disconnect(
        self, account_id, workspace, product_id, source_id, *, expected_revision
    ):
        _integer(expected_revision, 1)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            self.reports._source(db, workspace, product_id, source_id)
            old = self._row(db, workspace, product_id, source_id)
            if old is None or old["revision"] != expected_revision:
                raise ServiceError("Source credentials changed; reload before retrying")
            db.execute(
                "UPDATE provider_credentials SET revision=revision+1,key_id=NULL,"
                "nonce=NULL,ciphertext=NULL,updated_at=? "
                "WHERE product_id=? AND source_id=?",
                (int(self.clock()), product_id, source_id),
            )
            db.execute(
                "UPDATE provider_sources SET enabled=0,"
                "binding_revision=binding_revision+1 "
                "WHERE product_id=? AND source_id=?",
                (product_id, source_id),
            )
            self.accounts._audit(
                db,
                account_id,
                workspace,
                product_id + ":" + source_id,
                "provider_credentials.disconnected",
            )
            return self._public(db, workspace, product_id, source_id)

    def worker_plan(self, _unused=None, *, max_jobs=12):
        """Trusted runtime composition; never return private Source objects to users."""
        _integer(max_jobs, 1, 100)
        instant = datetime.fromtimestamp(self.clock(), UTC)
        current = instant.year * 12 + instant.month - 1
        sources = []
        with self.service.db() as db:
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT c.*,s.package_name,s.bucket,s.enabled,
                    s.binding_revision,p.config
                FROM provider_credentials c
                JOIN provider_sources s USING(product_id,source_id)
                JOIN products p ON p.id=c.product_id AND p.workspace=c.workspace
                WHERE c.ciphertext IS NOT NULL AND p.archived=0
                ORDER BY (SELECT max(j.last_started_at) FROM provider_sync_jobs j
                    WHERE j.product_id=c.product_id AND j.source_id=c.source_id),
                    c.product_id,c.source_id LIMIT ?""",
                (self.MAX_CONNECTIONS + 1,),
            ).fetchall()
            if len(rows) > self.MAX_CONNECTIONS:
                raise ServiceError("Provider source capacity exceeded")
            for row in rows:
                if row["package_name"] != json.loads(row["config"]).get(
                    "android_package"
                ):
                    raise ServiceError("Source identity no longer matches product")
                months = tuple(
                    f"{(current - i) // 12:04d}-{(current - i) % 12 + 1:02d}"
                    for i in range(row["months_back"])
                )
                sources.append(
                    Source(
                        row["workspace"],
                        row["product_id"],
                        row["source_id"],
                        row["package_name"],
                        row["bucket"],
                        months,
                        tuple(json.loads(row["breakdowns"])),
                        _BoundDownloader(self, row),
                        "existing",
                        bool(row["enabled"]),
                    )
                )
        return Plan(
            Path(self.service.db_path),
            self.service.public_url,
            tuple(sources),
            max_jobs,
            3,
            24,
        )

    def rewrap(self, *, limit=100, apply=False):
        """Operator-only bounded key rotation, preview by default. No Google calls."""
        _integer(limit, 1, 100)
        if type(apply) is not bool:
            raise ServiceError("Apply must be a boolean")
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
            pending = db.execute(
                "SELECT count(*) FROM provider_credentials WHERE key_id!=?",
                (self.keys.active_key,),
            ).fetchone()[0]
            changed = 0
            if apply:
                rows = db.execute(
                    "SELECT c.*,s.package_name,s.bucket FROM provider_credentials c "
                    "JOIN provider_sources s USING(product_id,source_id) "
                    "WHERE c.key_id!=? ORDER BY c.product_id,c.source_id LIMIT ?",
                    (self.keys.active_key, limit),
                ).fetchall()
                for row in rows:
                    data = self.keys.open(row)
                    key_id, nonce, ciphertext = self.keys.seal(
                        data,
                        row["workspace"],
                        row["product_id"],
                        row["source_id"],
                        row["revision"],
                        row["package_name"],
                        row["bucket"],
                    )
                    db.execute(
                        "UPDATE provider_credentials SET key_id=?,nonce=?,ciphertext=? "
                        "WHERE product_id=? AND source_id=?",
                        (
                            key_id,
                            nonce,
                            ciphertext,
                            row["product_id"],
                            row["source_id"],
                        ),
                    )
                    changed += 1
            return {"pending": pending - changed, "rewrapped": changed}


class _BoundDownloader:
    def __init__(self, connections, row):
        self.connections = connections
        self.workspace, self.product_id, self.source_id = (
            row["workspace"],
            row["product_id"],
            row["source_id"],
        )
        self.revision, self.binding_revision = row["revision"], row["binding_revision"]

    def _current(self):
        c = self.connections
        with c.service.db() as db:
            db.execute("BEGIN")
            try:
                source = c.reports._source(
                    db, self.workspace, self.product_id, self.source_id, enabled=True
                )
            except ServiceError:
                raise DownloadError("source_changed", retryable=True) from None
            row = c._row(db, self.workspace, self.product_id, self.source_id)
            if (
                row is None
                or row["ciphertext"] is None
                or row["revision"] != self.revision
                or source["binding_revision"] != self.binding_revision
            ):
                raise DownloadError("source_changed", retryable=True)
            return dict(row), dict(source)

    def fetch(self, **selection):
        row, source = self._current()
        if (
            selection.get("bucket") != source["bucket"]
            or selection.get("package_name") != source["package_name"]
        ):
            raise DownloadError("configuration")
        info = self.connections.keys.open(row)
        if info.get("type") == "installtally_managed":
            registry = self.connections.managed_readers
            if registry is None:
                raise DownloadError("configuration")
            downloader = registry.downloader(info, self.workspace, self.product_id,
                self.source_id, source["bucket"])
        else:
            downloader = self.connections.downloader_factory(info)
        result = downloader.fetch(**selection)
        self._current()  # A rotation/disconnect during I/O must fence the result.
        return result
