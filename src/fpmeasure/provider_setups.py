"""Durable owner-only setup intents and private, single-use credential handoff.

This store does not provision provider access, bind sources or enable workers.
Transport adapters must authenticate the owner before issuing a handoff; its
token is a private upload capability, never part of a public MCP response.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fpmeasure.accounts import PermissionDenied
from fpmeasure.credential_keys import ProviderKeyRing
from fpmeasure.service import ServiceError

PROVIDERS = {"app_store": "ios_app_id", "google_play": "android_package"}


class SetupCredentialsUnavailable(ServiceError):
    pass
PUBLIC_FIELDS = (
    "id",
    "workspace",
    "product_id",
    "provider",
    "source_id",
    "destination",
    "state",
    "revision",
    "created_at",
    "updated_at",
)


def _validate_credentials(provider, value):
    if provider == "app_store":
        from fpmeasure.app_store_connections import _credential
    else:
        from fpmeasure.play_connections import _credential
    return _credential(value)


class ProviderSetups:
    HANDOFF_LIFETIME = 300
    MAX_CREDENTIAL_BYTES = 32768

    def __init__(
        self,
        accounts,
        keys,
        *,
        clock=time.time,
        validate_credentials=_validate_credentials,
    ):
        if not isinstance(keys, ProviderKeyRing):
            raise ValueError("Explicit provider encryption keys required")
        self.accounts, self.service, self.keys = accounts, accounts.service, keys
        self.clock, self.validate_credentials = clock, validate_credentials
        self.oauth_grants = None
        self.automation = None
        with self.service.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS provider_setups (
                  id TEXT PRIMARY KEY,
                  workspace TEXT NOT NULL REFERENCES workspaces(id),
                  product_id TEXT NOT NULL REFERENCES products(id),
                  provider TEXT NOT NULL CHECK(provider IN ('app_store','google_play')),
                  source_id TEXT NOT NULL, destination TEXT NOT NULL,
                  state TEXT NOT NULL CHECK(state IN (
                    'needs_provider_login','configuring','cancelled')),
                  revision INTEGER NOT NULL CHECK(revision>=1),
                  credential_revision INTEGER NOT NULL DEFAULT 0
                    CHECK(credential_revision>=0),
                  key_id TEXT, nonce BLOB, ciphertext BLOB,
                  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                  CHECK((key_id IS NULL AND nonce IS NULL AND ciphertext IS NULL)
                    OR (key_id IS NOT NULL AND length(nonce)=12
                      AND ciphertext IS NOT NULL AND length(ciphertext)<=32800)));
                CREATE UNIQUE INDEX IF NOT EXISTS provider_setups_active
                  ON provider_setups(workspace,product_id,provider)
                  WHERE state!='cancelled';
                CREATE TABLE IF NOT EXISTS provider_setup_handoffs (
                  token_hash TEXT PRIMARY KEY,
                  setup_id TEXT NOT NULL REFERENCES provider_setups(id),
                  actor_id TEXT NOT NULL REFERENCES accounts(id),
                  membership_epoch INTEGER NOT NULL,
                  revision INTEGER NOT NULL,
                  expires_at INTEGER NOT NULL, used_at INTEGER);
                CREATE INDEX IF NOT EXISTS provider_setup_handoffs_setup
                  ON provider_setup_handoffs(setup_id);
                CREATE TABLE IF NOT EXISTS provider_setup_mcp_handoffs (
                  token_hash TEXT PRIMARY KEY REFERENCES provider_setup_handoffs(token_hash)
                    ON DELETE CASCADE,
                  access_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS provider_setup_methods (
                  setup_id TEXT PRIMARY KEY REFERENCES provider_setups(id),
                  method TEXT NOT NULL CHECK(method IN ('existing','guided')));
                CREATE TABLE IF NOT EXISTS provider_setup_guide_steps (
                  setup_id TEXT NOT NULL REFERENCES provider_setups(id),
                  guide_revision TEXT NOT NULL, step_id TEXT NOT NULL,
                  actor_id TEXT NOT NULL REFERENCES accounts(id),
                  confirmed_at INTEGER NOT NULL,
                  PRIMARY KEY(setup_id,guide_revision,step_id));
            """)

    def _owner(self, db, actor, workspace):
        self.accounts._account(db, actor)
        self.accounts._authorize(db, actor, workspace, "members")

    @staticmethod
    def _epoch(db, actor, workspace):
        return db.execute(
            "SELECT coalesce(max(id),0) FROM account_audit WHERE actor_id IS NOT NULL "
            "AND subject_id=? AND workspace_id=? AND operation='member.removed'",
            (actor, workspace),
        ).fetchone()[0]

    def _row(self, db, actor, workspace, setup_id):
        self._owner(db, actor, workspace)
        row = db.execute(
            "SELECT * FROM provider_setups WHERE id=? AND workspace=?",
            (setup_id, workspace),
        ).fetchone()
        if row is None:
            raise ServiceError("Provider setup not found")
        product = self.service._product(db, workspace, row["product_id"])
        destination = json.loads(product["config"]).get(PROVIDERS[row["provider"]])
        if destination != row["destination"]:
            raise ServiceError("Provider setup destination changed")
        return dict(row)

    @staticmethod
    def _source_credentials_saved(db, row):
        table = "app_store_credentials" if row["provider"] == "app_store" else "provider_credentials"
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            return False
        # Table names above are fixed; identity values always remain parameters.
        return db.execute(f"SELECT 1 FROM {table} WHERE workspace=? AND product_id=? AND source_id=? AND ciphertext IS NOT NULL",
                          (row["workspace"], row["product_id"], row["source_id"])).fetchone() is not None

    def _public(self, db, row):
        from fpmeasure.store_setup_guides import setup_methods

        method = db.execute("SELECT method FROM provider_setup_methods WHERE setup_id=?", (row["id"],)).fetchone()
        location = "setup" if row["ciphertext"] is not None else "source" if self._source_credentials_saved(db, row) else None
        return {key: row[key] for key in PUBLIC_FIELDS} | {
            "setup_method": method["method"] if method else None,
            "setup_methods": setup_methods(),
            "credential_saved": location is not None,
            "credential_location": location,
        }

    def select_method(self, actor, workspace, setup_id, method, *, expected_revision, authorization=None):
        """Select a supported entry path without granting provider/browser access."""
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            row = self._row(db, actor, workspace, setup_id)
            self._active(row)
            self._revision(row, expected_revision)
            if not isinstance(method, str) or method not in ("existing", "guided"):
                raise ServiceError("Setup method is unavailable")
            previous = db.execute("SELECT method FROM provider_setup_methods WHERE setup_id=?", (setup_id,)).fetchone()
            if previous is None or previous["method"] != method:
                db.execute("INSERT INTO provider_setup_methods VALUES(?,?) ON CONFLICT(setup_id) DO UPDATE SET method=excluded.method", (setup_id, method))
                db.execute("DELETE FROM provider_setup_handoffs WHERE setup_id=?", (setup_id,))
                db.execute("UPDATE provider_setups SET revision=revision+1,updated_at=? WHERE id=?", (int(self.clock()), setup_id))
                self._audit(db, actor, row, "provider_setup.method_selected")
            return self._public(db, self._row(db, actor, workspace, setup_id))

    def _audit(self, db, actor, row, operation):
        self.accounts._audit(db, actor, row["workspace"], row["id"], operation)

    def guide(self, actor, workspace, setup_id, *, authorization=None):
        from fpmeasure.store_setup_guides import provider_guide

        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            row = self._row(db, actor, workspace, setup_id)
            guide = provider_guide(row["provider"])
            confirmed = {r["step_id"] for r in db.execute(
                "SELECT step_id FROM provider_setup_guide_steps WHERE setup_id=? AND guide_revision=?",
                (setup_id, guide["revision"]))}
            for step in guide["steps"]:
                step["status"] = "owner_confirmed" if step["id"] in confirmed else "not_started"
            return guide | {"provider_access_verified": False,
                "evidence_note": "Guide acknowledgments are owner assertions. Inspect sources, jobs and imported reports for verified evidence."}

    def acknowledge_step(self, actor, workspace, setup_id, step_id, *, expected_revision, authorization=None):
        from fpmeasure.store_setup_guides import provider_guide

        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            row = self._row(db, actor, workspace, setup_id)
            self._active(row)
            self._revision(row, expected_revision)
            method = db.execute("SELECT method FROM provider_setup_methods WHERE setup_id=?", (setup_id,)).fetchone()
            if not method or method["method"] != "guided":
                raise ServiceError("Select guided setup before confirming a step")
            guide = provider_guide(row["provider"])
            step = next((s for s in guide["steps"] if s["id"] == step_id), None)
            if not step or step["verification"] != "owner_confirmation":
                raise ServiceError("This step requires private transfer or provider verification")
            changed = db.execute("INSERT OR IGNORE INTO provider_setup_guide_steps VALUES(?,?,?,?,?)",
                (setup_id, guide["revision"], step_id, actor, int(self.clock()))).rowcount
            if changed:
                db.execute("UPDATE provider_setups SET revision=revision+1,updated_at=? WHERE id=?", (int(self.clock()), setup_id))
                self._audit(db, actor, row, "provider_setup.step_confirmed")
            return self._public(db, self._row(db, actor, workspace, setup_id))

    def start(self, actor, workspace, product_id, provider, *, authorization=None):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            self._owner(db, actor, workspace)
            product = self.service._product(db, workspace, product_id)
            if not isinstance(provider, str) or provider not in PROVIDERS:
                raise ServiceError("Unsupported report provider")
            destination = json.loads(product["config"]).get(PROVIDERS[provider])
            if not destination:
                raise ServiceError("Register this store destination first")
            row = db.execute(
                "SELECT id FROM provider_setups WHERE workspace=? AND product_id=? "
                "AND provider=? AND state!='cancelled'",
                (workspace, product_id, provider),
            ).fetchone()
            if row:
                return self._public(db, self._row(db, actor, workspace, row["id"]))
            if (
                db.execute(
                    "SELECT count(*) FROM provider_setups WHERE workspace=? "
                    "AND state!='cancelled'",
                    (workspace,),
                ).fetchone()[0]
                >= 1000
            ):
                raise ServiceError("Workspace provider setup limit reached")
            setup_id, timestamp = str(uuid4()), int(self.clock())
            source_id = "installtally-" + provider.replace("_", "-")
            db.execute(
                "INSERT INTO provider_setups(id,workspace,product_id,provider,"
                "source_id,destination,state,revision,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,'needs_provider_login',1,?,?)",
                (
                    setup_id,
                    workspace,
                    product_id,
                    provider,
                    source_id,
                    destination,
                    timestamp,
                    timestamp,
                ),
            )
            row = self._row(db, actor, workspace, setup_id)
            self._audit(db, actor, row, "provider_setup.started")
            return self._public(db, row)

    def get(self, actor, workspace, setup_id, *, authorization=None):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            row = self._row(db, actor, workspace, setup_id)
            result = self._public(db, row)
            if self.automation is not None:
                result["background_setup"] = self.automation.status(db, row)
            return result

    def list_for_product(self, actor, workspace, product_id):
        with self.service.db() as db:
            self._owner(db, actor, workspace)
            self.service._product(db, workspace, product_id)
            rows = db.execute("SELECT * FROM provider_setups WHERE workspace=? AND product_id=? AND state!='cancelled' ORDER BY provider", (workspace, product_id)).fetchall()
            return [self._public(db, row) | ({"background_setup": self.automation.status(db, row)} if self.automation is not None else {}) for row in rows]

    @staticmethod
    def _active(row):
        if row["state"] == "cancelled":
            raise ServiceError("Provider setup is cancelled")

    @staticmethod
    def _revision(row, expected):
        if type(expected) is not int or expected != row["revision"]:
            raise ServiceError("Provider setup changed; reload before continuing")

    def handoff(self, actor, workspace, setup_id, *, authorization=None, access_hash=None, expected_revision=None):
        """Issue only to an authenticated private browser/helper transport."""
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            row = self._row(db, actor, workspace, setup_id)
            self._active(row)
            if expected_revision is not None:
                self._revision(row, expected_revision)
            token, timestamp = secrets.token_urlsafe(32), int(self.clock())
            # A new ticket supersedes previous uploads from this setup, avoiding
            # unbounded live capabilities and late submissions from old forms.
            db.execute(
                "DELETE FROM provider_setup_handoffs WHERE setup_id=?", (setup_id,)
            )
            db.execute(
                "INSERT INTO provider_setup_handoffs VALUES(?,?,?,?,?,?,NULL)",
                (
                    hashlib.sha256(token.encode()).hexdigest(),
                    setup_id,
                    actor,
                    self._epoch(db, actor, workspace),
                    row["revision"],
                    timestamp + self.HANDOFF_LIFETIME,
                ),
            )
            if access_hash is not None:
                db.execute("INSERT INTO provider_setup_mcp_handoffs VALUES(?,?)",
                           (hashlib.sha256(token.encode()).hexdigest(), access_hash))
            self._audit(db, actor, row, "provider_setup.handoff_issued")
            return {"token": token, "expires_at": timestamp + self.HANDOFF_LIFETIME}

    def _ticket(self, db, token, expected_context=None):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ServiceError("Invalid or expired provider handoff")
        ticket = db.execute(
            "SELECT h.*,s.workspace FROM provider_setup_handoffs h "
            "JOIN provider_setups s ON s.id=h.setup_id WHERE token_hash=?",
            (hashlib.sha256(token.encode()).hexdigest(),),
        ).fetchone()
        if (
            not ticket
            or ticket["used_at"] is not None
            or ticket["expires_at"] <= self.clock()
        ):
            raise ServiceError("Invalid or expired provider handoff")
        row = self._row(db, ticket["actor_id"], ticket["workspace"], ticket["setup_id"])
        delegated = db.execute(
            "SELECT access_hash FROM provider_setup_mcp_handoffs WHERE token_hash=?",
            (ticket["token_hash"],),
        ).fetchone()
        if delegated is not None:
            self._delegated_authority(db, delegated["access_hash"], row, ticket["actor_id"])
        if expected_context is not None and expected_context != (
            ticket["actor_id"],
            ticket["workspace"],
            ticket["setup_id"],
        ):
            raise PermissionDenied(
                "Provider handoff does not match this session and setup"
            )
        if ticket["membership_epoch"] != self._epoch(
            db, ticket["actor_id"], ticket["workspace"]
        ):
            raise PermissionDenied("Workspace authorization changed")
        self._active(row)
        self._revision(row, ticket["revision"])
        return dict(ticket), row

    def _delegated_authority(self, db, access_hash, row, actor):
        from fpmeasure.oauth_grants import WRITE

        if self.oauth_grants is None:
            raise PermissionDenied("Private MCP handoff is unavailable")
        access = db.execute("SELECT * FROM oauth_tokens WHERE token_hash=? AND kind='access'",
                            (access_hash,)).fetchone()
        grant = self.oauth_grants._grant(db, access["grant_id"]) if access else None
        if (not grant or access["consumed_at"] is not None
            or access["expires_at"] <= self.oauth_grants.clock()
            or grant["account_id"] != actor
            or self.oauth_grants.role_in(grant, row["workspace"]) != "owner"
            or WRITE not in self.oauth_grants._effective(grant, access["scopes"])):
            raise PermissionDenied("MCP grant or owner permission changed")

    @staticmethod
    def _aad(row, key_id):
        return json.dumps(
            [
                "installtally-setup-v1",
                row["id"],
                row["workspace"],
                row["product_id"],
                row["provider"],
                row["source_id"],
                row["destination"],
                row["credential_revision"],
                key_id,
            ],
            separators=(",", ":"),
        ).encode()

    def accept_handoff(self, token, credentials, *, expected_context=None):
        # Authorize before parsing key material. Validation is local only; then
        # recheck the capability and current membership inside the write lock.
        with self.service.db() as db:
            _, row = self._ticket(db, token, expected_context)
        try:
            if not isinstance(credentials, dict):
                raise ValueError()
            raw = json.dumps(credentials, allow_nan=False).encode()
            if len(raw) > self.MAX_CREDENTIAL_BYTES:
                raise ValueError()
            value = self.validate_credentials(row["provider"], credentials)
            raw = json.dumps(
                value, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
            if not isinstance(value, dict) or len(raw) > self.MAX_CREDENTIAL_BYTES:
                raise ValueError()
        except Exception:
            # A provider library's unexpected exception can include the key in
            # its text. Do not propagate it into HTTP/MCP logs or responses.
            raise ServiceError("Invalid provider credentials") from None
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            ticket, row = self._ticket(db, token, expected_context)
            row["credential_revision"] += 1
            key_id, nonce = self.keys.active_key, secrets.token_bytes(12)
            ciphertext = AESGCM(self.keys._keys[key_id]).encrypt(
                nonce, raw, self._aad(row, key_id)
            )
            timestamp = int(self.clock())
            db.execute(
                "UPDATE provider_setups SET credential_revision=?,key_id=?,nonce=?,"
                "ciphertext=?,state='configuring',revision=revision+1,updated_at=? WHERE id=?",
                (
                    row["credential_revision"],
                    key_id,
                    nonce,
                    ciphertext,
                    timestamp,
                    row["id"],
                ),
            )
            db.execute(
                "UPDATE provider_setup_handoffs SET used_at=? WHERE setup_id=?",
                (timestamp, row["id"]),
            )
            self._audit(db, ticket["actor_id"], row, "provider_setup.credentials_saved")
            if self.automation is not None:
                self.automation.credentials_saved(db, ticket["actor_id"], row)
            return self._public(
                db, self._row(db, ticket["actor_id"], row["workspace"], row["id"])
            )

    def credentials(self, actor, workspace, setup_id):
        """Internal engine use only; never map this method to MCP or a response."""
        with self.service.db() as db:
            row = self._row(db, actor, workspace, setup_id)
            self._active(row)
            try:
                raw = AESGCM(self.keys._keys[row["key_id"]]).decrypt(
                    row["nonce"],
                    row["ciphertext"],
                    self._aad(row, row["key_id"]),
                )
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError()
                return value
            except (InvalidTag, ValueError, TypeError, KeyError):
                raise SetupCredentialsUnavailable("Provider setup credentials unavailable") from None

    def cancel(
        self, actor, workspace, setup_id, *, expected_revision, authorization=None
    ):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            row = self._row(db, actor, workspace, setup_id)
            self._revision(row, expected_revision)
            self._active(row)
            db.execute(
                "UPDATE provider_setups SET state='cancelled',revision=revision+1,"
                "credential_revision=credential_revision+1,key_id=NULL,nonce=NULL,"
                "ciphertext=NULL,updated_at=? WHERE id=?",
                (int(self.clock()), setup_id),
            )
            db.execute(
                "DELETE FROM provider_setup_handoffs WHERE setup_id=?", (setup_id,)
            )
            self._audit(db, actor, row, "provider_setup.cancelled")
            if self.automation is not None:
                self.automation.cancelled(db, setup_id)
            return self._public(db, self._row(db, actor, workspace, setup_id))
