"""Owner-only Apple team-key custody and source-bound worker authority.

No routes or scheduler are activated here. Encryption keys are deployment
configuration and must be backed up separately from the SQLite database.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from functools import partial

import anyio
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fpmeasure.accounts import PermissionDenied
from fpmeasure.app_store_jobs import AppleJobs
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.connectors.app_store import ReportError, _identifier
from fpmeasure.connectors.app_store_download import AppleDownloader, AppleDownloadError
from fpmeasure.credential_keys import ProviderKeyRing
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import _integer

BINDING = ("app_id", "request_id", "report_id", "variant", "granularity")


class AppleConnectionNotFound(ServiceError):
    pass


class AppleCredentialKeys(ProviderKeyRing):
    @staticmethod
    def _aad(row, key_id):
        return json.dumps(
            [
                "fpmeasure-provider-v1",
                "app_store",
                "team_api_key",
                row["workspace"],
                row["product_id"],
                row["source_id"],
                row["revision"],
                key_id,
                *[row[k] for k in BINDING],
            ],
            separators=(",", ":"),
        ).encode()

    def seal(self, data, row):
        key_id, nonce = self.active_key, secrets.token_bytes(12)
        raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        return (
            key_id,
            nonce,
            AESGCM(self._keys[key_id]).encrypt(nonce, raw, self._aad(row, key_id)),
        )

    def open(self, row):
        try:
            raw = AESGCM(self._keys[row["key_id"]]).decrypt(
                row["nonce"], row["ciphertext"], self._aad(row, row["key_id"])
            )
            data = json.loads(raw)
            if not isinstance(data, dict) or set(data) != {
                "issuer_id",
                "key_id",
                "private_key",
            }:
                raise ValueError()
            return data
        except (InvalidTag, ValueError, TypeError, KeyError, IndexError):
            raise AppleDownloadError("credential_configuration") from None


def _provider_args(info):
    return dict(
        issuer_id=info["issuer_id"],
        key_id=info["key_id"],
        private_key=info["private_key"].encode(),
    )


def _credential(info):
    try:
        if (
            not isinstance(info, dict)
            or set(info) != {"issuer_id", "key_id", "private_key"}
            or any(not isinstance(v, str) for v in info.values())
            or len(json.dumps(info).encode()) > 24576
        ):
            raise ValueError()
        AppleDownloader(**_provider_args(info))
        return dict(info)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ServiceError("Invalid Apple team API credential") from None


@dataclass(frozen=True)
class AppleAuthority:
    workspace: str = field(repr=False)
    product_id: str
    source_id: str
    credential_revision: int
    binding_revision: int
    downloader: object = field(repr=False)


class AppleConnections:
    MAX_CONNECTIONS = 1000

    def __init__(
        self,
        accounts,
        keys,
        *,
        clock=time.time,
        downloader_factory=AppleDownloader,
        initialize=True,
    ):
        if not isinstance(keys, AppleCredentialKeys):
            raise ValueError("Explicit Apple encryption keys required")
        self.accounts, self.service, self.keys = accounts, accounts.service, keys
        self.clock, self.downloader_factory = clock, downloader_factory
        if initialize:
            # Reject a conflicting credential schema before adding other tables.
            with self.service.db() as db:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='app_store_credentials'"
                ).fetchone():
                    self._validate_schema(db)
        self.reports = AppStoreReports(self.service, clock=clock, initialize=initialize)
        self.jobs = AppleJobs(self.reports, clock=clock, initialize=initialize)
        if not initialize:
            return
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS app_store_credentials (
                product_id TEXT NOT NULL, source_id TEXT NOT NULL,
                workspace TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
                key_id TEXT, nonce BLOB, ciphertext BLOB,
                created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                PRIMARY KEY(product_id,source_id),
                FOREIGN KEY(product_id,source_id)
                    REFERENCES app_store_sources(product_id,source_id),
                CHECK((key_id IS NULL AND nonce IS NULL AND ciphertext IS NULL)
                      OR (key_id IS NOT NULL AND length(nonce)=12
                          AND ciphertext IS NOT NULL AND length(ciphertext)<=32768))
            )""")
            self._validate_schema(db)

    @staticmethod
    def _validate_schema(db):
        columns = (
            "product_id source_id workspace revision key_id nonce ciphertext "
            "created_at updated_at"
        ).split()
        types = {
            "revision": "INTEGER",
            "nonce": "BLOB",
            "ciphertext": "BLOB",
            "created_at": "INTEGER",
            "updated_at": "INTEGER",
        }
        nullable = {"key_id", "nonce", "ciphertext"}
        kind = db.execute(
            "SELECT type FROM sqlite_master WHERE name='app_store_credentials'"
        ).fetchone()
        info = db.execute("PRAGMA table_info(app_store_credentials)").fetchall()
        foreign = db.execute(
            "PRAGMA foreign_key_list(app_store_credentials)"
        ).fetchall()
        if (
            not kind
            or kind[0] != "table"
            or [r[1] for r in info] != columns
            or [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
            != ["product_id", "source_id"]
            or any(
                r[2] != types.get(r[1], "TEXT") or bool(r[3]) != (r[1] not in nullable)
                for r in info
            )
            or len(foreign) != 2
            or len({r[0] for r in foreign}) != 1
            or [(r[2], r[3], r[4]) for r in sorted(foreign, key=lambda r: r[1])]
            != [("app_store_sources", k, k) for k in ("product_id", "source_id")]
            or any(tuple(r[5:8]) != ("NO ACTION", "NO ACTION", "NONE") for r in foreign)
        ):
            raise sqlite3.DatabaseError("Incompatible Apple credential schema")

    def _owner(self, db, account_id, workspace, product_id):
        self.accounts._account(db, account_id)
        if self.accounts._authorize(db, account_id, workspace, "members") != "owner":
            raise PermissionDenied("Workspace owner required")
        return self.service._product(db, workspace, product_id)

    @staticmethod
    def _row(db, workspace, product_id, source_id):
        return db.execute(
            "SELECT c.*,s.app_id,s.request_id,s.report_id,s.variant,s.granularity,"
            "s.enabled,s.binding_revision FROM app_store_credentials c "
            "JOIN app_store_sources s USING(product_id,source_id) "
            "WHERE c.workspace=? AND c.product_id=? AND c.source_id=?",
            (workspace, product_id, source_id),
        ).fetchone()

    def _public(self, db, workspace, product_id, source_id):
        row = self._row(db, workspace, product_id, source_id)
        if row is None:
            raise AppleConnectionNotFound("Apple credentials not configured")
        return dict(
            source=self.reports._public_source(
                self.reports._source(db, workspace, product_id, source_id)
            ),
            credential_revision=row["revision"],
            credential_state="configured"
            if row["ciphertext"] is not None
            else "disconnected",
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            access_verification="not_asserted",
        )

    def get(self, account_id, workspace, product_id, source_id):
        with self.service.db() as db:
            db.execute("BEGIN")
            self._owner(db, account_id, workspace, product_id)
            return self._public(db, workspace, product_id, source_id)

    def list_connections(
        self, account_id, workspace, product_id, *, after=None, limit=100
    ):
        _integer(limit, 1, 100)
        if after is not None:
            try:
                _identifier(after)
            except ReportError:
                raise ServiceError("Invalid connection cursor") from None
        with self.service.db() as db:
            db.execute("BEGIN")
            self._owner(db, account_id, workspace, product_id)
            rows = db.execute(
                "SELECT source_id FROM app_store_credentials "
                "WHERE workspace=? AND product_id=? AND source_id>? "
                "ORDER BY source_id LIMIT ?",
                (workspace, product_id, after or "", limit + 1),
            ).fetchall()
            return dict(
                connections=[
                    self._public(db, workspace, product_id, row[0])
                    for row in rows[:limit]
                ],
                next_cursor=rows[limit - 1][0] if len(rows) > limit else None,
            )

    def connect(
        self,
        account_id,
        workspace,
        product_id,
        source_id,
        credentials,
        *,
        request_id=None,
        report_id=None,
        variant=None,
        granularity=None,
        expected_revision=0,
        authorization=None,
    ):
        with self.service.db() as db:
            if authorization is not None:
                authorization(db, account_id, workspace)
            self._owner(db, account_id, workspace, product_id)
        _integer(expected_revision, 0)
        safe = _credential(credentials)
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
                    "SELECT 1 FROM app_store_sources "
                    "WHERE product_id=? AND source_id=?",
                    (product_id, source_id),
                ).fetchone()
            ):
                raise ServiceError(
                    "Existing source is operator-managed; use a new source identifier"
                )
            if (old is None or old["ciphertext"] is None) and db.execute(
                "SELECT count(*) FROM app_store_credentials "
                "WHERE ciphertext IS NOT NULL"
            ).fetchone()[0] >= self.MAX_CONNECTIONS:
                raise ServiceError("Apple connection capacity reached")
            binding = dict(
                app_id=json.loads(product["config"]).get("ios_app_id"),
                request_id=request_id,
                report_id=report_id,
                variant=variant,
                granularity=granularity,
            )
            for name in ("request_id", "report_id", "variant", "granularity"):
                if binding[name] is None:
                    binding[name] = (
                        old[name]
                        if old
                        else {"variant": "standard", "granularity": "DAILY"}.get(name)
                    )
            self.reports._bind(db, workspace, product_id, source_id, **binding)
            revision = expected_revision + 1
            context = dict(
                workspace=workspace,
                product_id=product_id,
                source_id=source_id,
                revision=revision,
                **binding,
            )
            key_id, nonce, ciphertext = self.keys.seal(safe, context)
            now = int(self.clock())
            if old:
                db.execute(
                    "UPDATE app_store_sources SET binding_revision=binding_revision+1 "
                    "WHERE product_id=? AND source_id=?",
                    (product_id, source_id),
                )
            db.execute(
                "INSERT INTO app_store_credentials VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(product_id,source_id) DO UPDATE SET "
                "revision=excluded.revision,"
                "key_id=excluded.key_id,nonce=excluded.nonce,ciphertext=excluded.ciphertext,"
                "updated_at=excluded.updated_at",
                (
                    product_id,
                    source_id,
                    workspace,
                    revision,
                    key_id,
                    nonce,
                    ciphertext,
                    old["created_at"] if old else now,
                    now,
                ),
            )
            self.accounts._audit(
                db,
                account_id,
                workspace,
                product_id + ":" + source_id,
                "apple_credentials.replaced" if old else "apple_credentials.created",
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
                "UPDATE app_store_credentials SET revision=revision+1,key_id=NULL,"
                "nonce=NULL,ciphertext=NULL,updated_at=? "
                "WHERE product_id=? AND source_id=?",
                (int(self.clock()), product_id, source_id),
            )
            db.execute(
                "UPDATE app_store_sources SET enabled=0,"
                "binding_revision=binding_revision+1 "
                "WHERE product_id=? AND source_id=?",
                (product_id, source_id),
            )
            self.accounts._audit(
                db,
                account_id,
                workspace,
                product_id + ":" + source_id,
                "apple_credentials.disconnected",
            )
            return self._public(db, workspace, product_id, source_id)

    def set_enabled(
        self,
        account_id,
        workspace,
        product_id,
        source_id,
        enabled,
        *,
        expected_revision,
        expected_binding_revision,
    ):
        _integer(expected_revision, 1)
        _integer(expected_binding_revision, 1)
        if type(enabled) is not bool:
            raise ServiceError("Source enabled must be a boolean")
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owner(db, account_id, workspace, product_id)
            source = self.reports._source(db, workspace, product_id, source_id)
            row = self._row(db, workspace, product_id, source_id)
            if (
                row is None
                or row["revision"] != expected_revision
                or source["binding_revision"] != expected_binding_revision
            ):
                raise ServiceError("Source credentials changed; reload before retrying")
            if enabled:
                if row["ciphertext"] is None:
                    raise ServiceError("Connect Apple credentials before enabling")
                self.keys.open(row)
            self.reports._set_enabled(db, workspace, product_id, source_id, enabled)
            if bool(source["enabled"]) != enabled:
                self.accounts._audit(
                    db,
                    account_id,
                    workspace,
                    product_id + ":" + source_id,
                    "apple_credentials.resumed"
                    if enabled
                    else "apple_credentials.paused",
                )
            return self._public(db, workspace, product_id, source_id)

    def worker_source(self, workspace, product_id, source_id):
        """Trusted runtime authority, not a customer response or role check."""
        with self.service.db() as db:
            db.execute("BEGIN")
            self.reports._source(db, workspace, product_id, source_id, enabled=True)
            row = self._row(db, workspace, product_id, source_id)
            if row is None or row["ciphertext"] is None:
                raise ServiceError("Apple credentials unavailable")
            return AppleAuthority(
                workspace,
                product_id,
                source_id,
                row["revision"],
                row["binding_revision"],
                _BoundDownloader(self, row),
            )

    def commerce_readers(self):
        """Trusted runtime authority: one reader per app with an enabled detailed daily source."""
        with self.service.db() as db:
            rows = [
                dict(r) for r in db.execute(
                    "SELECT c.*, s.binding_revision FROM app_store_credentials c JOIN app_store_sources s "
                    "ON s.product_id=c.product_id AND s.source_id=c.source_id "
                    "JOIN products p ON p.id=c.product_id AND p.archived=0 "
                    "WHERE c.ciphertext IS NOT NULL AND s.enabled=1 "
                    "AND s.variant='detailed' AND s.granularity='DAILY' ORDER BY c.product_id, c.source_id"
                )
            ]
        readers, seen = [], set()
        for row in rows:
            if row["product_id"] in seen:
                continue
            seen.add(row["product_id"])
            row = dict(self._current(
                row["workspace"], row["product_id"], row["source_id"], row["revision"], row["binding_revision"]
            ))
            readers.append(dict(
                product_id=row["product_id"], app_id=row["app_id"], request_id=row["request_id"],
                provider=self.downloader_factory(**_provider_args(self.keys.open(row))),
            ))
        return readers

    def _current(self, workspace, product_id, source_id, revision, binding_revision):
        with self.service.db() as db:
            db.execute("BEGIN")
            self.reports._source(db, workspace, product_id, source_id, enabled=True)
            row = self._row(db, workspace, product_id, source_id)
            if (
                row is None
                or row["ciphertext"] is None
                or row["revision"] != revision
                or row["binding_revision"] != binding_revision
            ):
                raise ServiceError("Apple source authority changed")
            return dict(row)

    def _discovery_identity(self, account_id, workspace, product_id):
        with self.service.db() as db:
            db.execute("BEGIN")
            product = self._owner(db, account_id, workspace, product_id)
            app_id = json.loads(product["config"]).get("ios_app_id")
            if not app_id:
                raise ServiceError("Product requires an App Store identifier")
            return app_id

    async def _discover(
        self, account_id, workspace, product_id, credentials, request_id=None
    ):
        identity = partial(self._discovery_identity, account_id, workspace, product_id)
        app_id = await anyio.to_thread.run_sync(identity)
        safe = await anyio.to_thread.run_sync(_credential, credentials)
        downloader = await anyio.to_thread.run_sync(
            partial(self.downloader_factory, **_provider_args(safe))
        )
        if await anyio.to_thread.run_sync(identity) != app_id:
            raise ServiceError("Product identity changed before discovery")
        result = (
            await downloader.list_requests(app_id)
            if request_id is None
            else await downloader.list_reports(app_id, request_id)
        )
        if await anyio.to_thread.run_sync(identity) != app_id:
            raise ServiceError("Product identity changed during discovery")
        return result

    async def discover_requests(self, account_id, workspace, product_id, credentials):
        return await self._discover(account_id, workspace, product_id, credentials)

    async def discover_reports(
        self, account_id, workspace, product_id, credentials, request_id
    ):
        try:
            _identifier(request_id)
        except ReportError:
            raise ServiceError("Select an Apple report request") from None
        return await self._discover(
            account_id, workspace, product_id, credentials, request_id
        )

    def rewrap(self, *, limit=100, apply=False):
        """Operator-only encryption-key rotation; preview unless apply is explicit."""
        _integer(limit, 1, 100)
        if type(apply) is not bool:
            raise ServiceError("Apply must be a boolean")
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
            pending = db.execute(
                "SELECT count(*) FROM app_store_credentials WHERE key_id!=?",
                (self.keys.active_key,),
            ).fetchone()[0]
            changed = 0
            if apply:
                identities = db.execute(
                    "SELECT workspace,product_id,source_id FROM app_store_credentials "
                    "WHERE key_id!=? ORDER BY product_id,source_id LIMIT ?",
                    (self.keys.active_key, limit),
                ).fetchall()
                for identity in identities:
                    row = self._row(db, *identity)
                    data = self.keys.open(row)
                    key_id, nonce, ciphertext = self.keys.seal(data, row)
                    db.execute(
                        "UPDATE app_store_credentials "
                        "SET key_id=?,nonce=?,ciphertext=? "
                        "WHERE product_id=? AND source_id=?",
                        (
                            key_id,
                            nonce,
                            ciphertext,
                            row["product_id"],
                            row["source_id"],
                        ),
                    )
                    self.service._audit(
                        db,
                        row["workspace"],
                        row["product_id"],
                        "app_store.credentials_rewrapped:" + row["source_id"],
                    )
                    changed += 1
            return dict(pending=pending - changed, rewrapped=changed)


class _BoundDownloader:
    def __init__(self, connections, row):
        self.connections = connections
        self._identity = (
            row["workspace"],
            row["product_id"],
            row["source_id"],
            row["revision"],
            row["binding_revision"],
        )

    def _current(self):
        return self.connections._current(*self._identity)

    def _prepare(self, selection, fetching):
        row = self._current()
        if set(selection) != set(BINDING) | (
            {"instance_id"} if fetching else set()
        ) or any(selection[k] != row[k] for k in BINDING):
            raise AppleDownloadError("credential_configuration")
        info = self.connections.keys.open(row)
        provider = self.connections.downloader_factory(**_provider_args(info))
        self._current()
        return provider

    async def _call(self, selection, fetching):
        provider = await anyio.to_thread.run_sync(self._prepare, selection, fetching)
        result = (
            await provider.fetch(**selection)
            if fetching
            else await provider.list_instances(**selection)
        )
        await anyio.to_thread.run_sync(self._current)
        return result

    async def list_instances(self, **selection):
        return await self._call(selection, False)

    async def fetch(self, **selection):
        return await self._call(selection, True)
