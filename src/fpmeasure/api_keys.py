"""API keys for the REST API, created by an owner in the customer panel.

A key is shown once and stored only as a hash. It never outranks the person who
created it: their current role caps its access, and leaving the workspace ends it
for good. Keys work on /v1/products and a limited set of MCP tools.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from uuid import uuid4

from fpmeasure.accounts import PERMISSIONS, AccountError, Accounts, PermissionDenied
from fpmeasure.oauth_grants import OAuthGrants

PREFIX = "itk_"


def _hash(key):
    if not isinstance(key, str) or not re.fullmatch(PREFIX + r"[A-Za-z0-9_-]{43}", key):
        return None
    return hashlib.sha256(key.encode()).hexdigest()


class ApiKeys:
    LIFETIME = 365 * 86400
    MAX_ACTIVE = 10

    def __init__(self, accounts: Accounts, *, clock=time.time):
        self.accounts = accounts
        self.clock = clock
        with accounts.service.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS api_keys (
                  id TEXT PRIMARY KEY,
                  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                  account_id TEXT NOT NULL REFERENCES accounts(id),
                  name TEXT NOT NULL,
                  access TEXT NOT NULL CHECK(access IN ('read', 'write')),
                  key_hash TEXT NOT NULL UNIQUE, hint TEXT NOT NULL,
                  membership_epoch INTEGER NOT NULL,
                  created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                  revoked_at INTEGER,
                  request_id TEXT NOT NULL,
                  UNIQUE(workspace_id, request_id));
                CREATE INDEX IF NOT EXISTS api_keys_workspace ON api_keys(workspace_id);
                CREATE INDEX IF NOT EXISTS account_membership_epochs
                  ON account_audit(workspace_id, subject_id, operation, id);
            """)

    def _state(self, db, row):
        """Return (status, effective access) from the creator's current membership."""
        member = db.execute(
            "SELECT role FROM memberships WHERE workspace_id=? AND account_id=?",
            (row["workspace_id"], row["account_id"]),
        ).fetchone()
        epoch = OAuthGrants._epoch(db, row["account_id"], row["workspace_id"])
        if row["revoked_at"] is not None or member is None or epoch != row["membership_epoch"]:
            return "revoked", None
        if row["expires_at"] <= int(self.clock()):
            return "expired", None
        can_write = "write" in PERMISSIONS.get(member["role"], ())
        return "active", "write" if row["access"] == "write" and can_write else "read"

    def _public(self, db, row):
        status, access = self._state(db, row)
        return {
            "id": row["id"],
            "name": row["name"],
            "hint": row["hint"],
            "access": access or row["access"],
            "status": status,
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
        }

    def _rows(self, db, workspace_id):
        return db.execute(
            "SELECT * FROM api_keys WHERE workspace_id=? ORDER BY created_at DESC, id",
            (workspace_id,),
        ).fetchall()

    def create(self, account_id, workspace_id, name, access, request_id=None):
        """Create a key. Repeating a `request_id` is refused, so a form sent twice makes one key."""
        name = name.strip() if isinstance(name, str) else ""
        if not 1 <= len(name) <= 80 or not name.isprintable():
            raise AccountError("Key name must contain 1–80 printable characters")
        if access not in ("read", "write"):
            raise AccountError("Choose read or write access")
        request_id = str(uuid4()) if request_id is None else request_id
        if not re.fullmatch(r"[A-Za-z0-9-]{16,64}", request_id):
            raise AccountError("Reload the page and try again")
        key = PREFIX + secrets.token_urlsafe(32)
        now = int(self.clock())
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.accounts._authorize(db, account_id, workspace_id, "members")
            rows = self._rows(db, workspace_id)
            if any(row["request_id"] == request_id for row in rows):
                raise AccountError(
                    "This key was already created. If you did not save it, "
                    "revoke it and create a new one"
                )
            active = sum(self._state(db, row)[0] == "active" for row in rows)
            if active >= self.MAX_ACTIVE:
                raise AccountError(
                    f"A workspace can have {self.MAX_ACTIVE} active keys. Revoke one first"
                )
            key_id = str(uuid4())
            db.execute(
                "INSERT INTO api_keys VALUES (?,?,?,?,?,?,?,?,?,?,NULL,?)",
                (
                    key_id, workspace_id, account_id, name, access, _hash(key), key[-4:],
                    OAuthGrants._epoch(db, account_id, workspace_id),
                    now, now + self.LIFETIME, request_id,
                ),
            )
            self.accounts._audit(db, account_id, workspace_id, key_id, "api_key.created")
            row = db.execute("SELECT * FROM api_keys WHERE id=?", (key_id,)).fetchone()
            return self._public(db, row) | {"key": key}

    def list(self, account_id, workspace_id):
        with self.accounts.service.db() as db:
            self.accounts._authorize(db, account_id, workspace_id, "members")
            return [self._public(db, row) for row in self._rows(db, workspace_id)]

    def revoke(self, account_id, workspace_id, key_id):
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.accounts._authorize(db, account_id, workspace_id, "members")
            row = db.execute(
                "SELECT revoked_at FROM api_keys WHERE id=? AND workspace_id=?",
                (key_id, workspace_id),
            ).fetchone()
            if row is None:
                raise PermissionDenied("Key not found or permission denied")
            if row["revoked_at"] is None:
                db.execute(
                    "UPDATE api_keys SET revoked_at=? WHERE id=?", (int(self.clock()), key_id)
                )
                self.accounts._audit(db, account_id, workspace_id, key_id, "api_key.revoked")

    def load(self, key):
        """Resolve a presented key to its workspace and current access, or None."""
        key_hash = _hash(key)
        if key_hash is None:
            return None
        with self.accounts.service.db() as db:
            row = db.execute("SELECT * FROM api_keys WHERE key_hash=?", (key_hash,)).fetchone()
            if row is None:
                return None
            status, access = self._state(db, row)
            if status != "active":
                return None
            return {"workspace_id": row["workspace_id"], "access": access}
