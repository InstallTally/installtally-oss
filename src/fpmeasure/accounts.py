"""Account persistence, membership policy and opaque browser session storage.

Provisioning and session issuance are trusted internal entry points. They do not
verify OIDC proofs and must never be exposed directly to public requests. The
HTTP identity adapter is responsible for that verification before calling them.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import uuid4

from fpmeasure.service import Service


class AccountError(ValueError):
    pass


class PermissionDenied(AccountError):
    pass


PERMISSIONS = {
    "viewer": frozenset({"read"}),
    "editor": frozenset({"read", "write"}),
    "owner": frozenset({"read", "write", "members"}),
}


@dataclass(frozen=True)
class Session:
    token: str = field(repr=False)
    csrf_token: str = field(repr=False)
    expires_at: int


def _secret_hash(value):
    if not isinstance(value, str) or len(value) != 43:
        raise AccountError("Invalid or expired session")
    return hashlib.sha256(value.encode()).hexdigest()


class Accounts:
    SESSION_LIFETIME = 12 * 3600
    IDLE_LIFETIME = 3600

    def __init__(self, service: Service, *, clock=time.time):
        self.service = service
        self.clock = clock
        with service.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                  id TEXT PRIMARY KEY, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS account_identities (
                  issuer TEXT NOT NULL, subject TEXT NOT NULL,
                  account_id TEXT NOT NULL REFERENCES accounts(id),
                  PRIMARY KEY(issuer, subject));
                CREATE TABLE IF NOT EXISTS workspaces (
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS memberships (
                  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                  account_id TEXT NOT NULL REFERENCES accounts(id),
                  role TEXT NOT NULL CHECK(role IN ('owner', 'editor', 'viewer')),
                  PRIMARY KEY(workspace_id, account_id));
                CREATE INDEX IF NOT EXISTS memberships_account ON memberships(account_id);
                CREATE TABLE IF NOT EXISTS account_sessions (
                  token_hash TEXT PRIMARY KEY,
                  csrf_hash TEXT NOT NULL,
                  account_id TEXT NOT NULL REFERENCES accounts(id),
                  created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                  last_seen_at INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS sessions_account ON account_sessions(account_id);
                CREATE TABLE IF NOT EXISTS account_audit (
                  id INTEGER PRIMARY KEY,
                  actor_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
                  subject_id TEXT NOT NULL, operation TEXT NOT NULL,
                  created_at INTEGER NOT NULL);
            """)

    @staticmethod
    def _account(db, account_id):
        row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            raise AccountError("Account not found")
        return dict(row)

    @staticmethod
    def _check_identity(issuer, subject):
        if (
            not isinstance(issuer, str)
            or not issuer
            or len(issuer) > 2048
            or issuer != issuer.strip()
            or not isinstance(subject, str)
            or not subject
            or len(subject) > 255
        ):
            raise AccountError("Invalid verified identity")
        parsed = urlsplit(issuer)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise AccountError("Invalid verified issuer")
        return issuer, subject

    def _account_for_verified_identity(self, issuer: str, subject: str) -> dict:
        """Called only after the configured OIDC adapter verifies the ID token.

        No email matching, identity linking, or legacy workspace assignment.
        """
        self._check_identity(issuer, subject)
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT account_id FROM account_identities WHERE issuer=? AND subject=?",
                (issuer, subject),
            ).fetchone()
            if row:
                return self._account(db, row["account_id"])
            account_id = str(uuid4())
            db.execute(
                "INSERT INTO accounts VALUES (?, ?)", (account_id, int(self.clock()))
            )
            db.execute(
                "INSERT INTO account_identities VALUES (?, ?, ?)",
                (issuer, subject, account_id),
            )
            return self._account(db, account_id)

    def _known_account(self, issuer: str, subject: str) -> str | None:
        """Account of a verified identity that signed in before; never a new one."""
        with self.service.db() as db:
            row = db.execute(
                "SELECT account_id FROM account_identities WHERE issuer=? AND subject=?",
                (issuer, subject),
            ).fetchone()
        return row["account_id"] if row else None

    def create_workspace(self, account_id: str, name: str) -> dict:
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise AccountError("Workspace name must contain 1–200 characters")
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._account(db, account_id)
            workspace_id = str(uuid4())
            # Products predating accounts use arbitrary workspace strings.
            while db.execute(
                "SELECT 1 FROM products WHERE workspace=? UNION ALL SELECT 1 FROM workspaces WHERE id=?",
                (workspace_id, workspace_id),
            ).fetchone():
                workspace_id = str(uuid4())
            created = {
                "id": workspace_id,
                "name": name.strip(),
                "created_at": int(self.clock()),
            }
            db.execute(
                "INSERT INTO workspaces VALUES (:id, :name, :created_at)", created
            )
            db.execute(
                "INSERT INTO memberships VALUES (?, ?, 'owner')",
                (workspace_id, account_id),
            )
            self._audit(db, account_id, workspace_id, account_id, "workspace.created")
            return created

    def list_workspaces(self, account_id: str) -> list[dict]:
        with self.service.db() as db:
            self._account(db, account_id)
            return [
                dict(row)
                for row in db.execute(
                    """SELECT w.*, m.role FROM workspaces w JOIN memberships m ON m.workspace_id=w.id
                   WHERE m.account_id=? ORDER BY w.created_at, w.id""",
                    (account_id,),
                )
            ]

    @staticmethod
    def _authorize(db, account_id, workspace_id, action):
        row = db.execute(
            "SELECT role FROM memberships WHERE workspace_id=? AND account_id=?",
            (workspace_id, account_id),
        ).fetchone()
        if row is None or action not in PERMISSIONS.get(row["role"], ()):
            raise PermissionDenied("Workspace not found or permission denied")
        return row["role"]

    def authorize(self, account_id: str, workspace_id: str, action: str) -> str:
        with self.service.db() as db:
            return self._authorize(db, account_id, workspace_id, action)

    def members(self, account_id: str, workspace_id: str) -> list[dict]:
        with self.service.db() as db:
            self._authorize(db, account_id, workspace_id, "members")
            return [
                dict(row)
                for row in db.execute(
                    "SELECT account_id, role FROM memberships WHERE workspace_id=? ORDER BY account_id",
                    (workspace_id,),
                )
            ]

    @staticmethod
    def _member_role(db, workspace_id, account_id):
        row = db.execute(
            "SELECT role FROM memberships WHERE workspace_id=? AND account_id=?",
            (workspace_id, account_id),
        ).fetchone()
        return row["role"] if row else None

    def _protect_owner(self, db, workspace_id, target_id):
        if self._member_role(db, workspace_id, target_id) == "owner":
            owners = db.execute(
                "SELECT COUNT(*) FROM memberships WHERE workspace_id=? AND role='owner'",
                (workspace_id,),
            ).fetchone()[0]
            if owners <= 1:
                raise AccountError("A workspace must retain an owner")

    def set_member(self, actor_id: str, workspace_id: str, target_id: str, role: str):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._set_member(db, actor_id, workspace_id, target_id, role)

    def _set_member(self, db, actor_id, workspace_id, target_id, role):
        if not isinstance(role, str) or role not in PERMISSIONS:
            raise AccountError("Unknown workspace role")
        self._authorize(db, actor_id, workspace_id, "members")
        self._account(db, target_id)
        if role != "owner":
            self._protect_owner(db, workspace_id, target_id)
        db.execute(
            """INSERT INTO memberships VALUES (?, ?, ?) ON CONFLICT(workspace_id, account_id)
               DO UPDATE SET role=excluded.role""",
            (workspace_id, target_id, role),
        )
        self._audit(db, actor_id, workspace_id, target_id, f"member.{role}")

    def remove_member(self, actor_id: str, workspace_id: str, target_id: str):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._authorize(db, actor_id, workspace_id, "members")
            self._protect_owner(db, workspace_id, target_id)
            result = db.execute(
                "DELETE FROM memberships WHERE workspace_id=? AND account_id=?",
                (workspace_id, target_id),
            )
            if result.rowcount:
                self._audit(db, actor_id, workspace_id, target_id, "member.removed")

    def _audit(self, db, actor_id, workspace_id, subject_id, operation):
        db.execute(
            """INSERT INTO account_audit(actor_id, workspace_id, subject_id, operation, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (actor_id, workspace_id, subject_id, operation, int(self.clock())),
        )

    def _start_session(
        self, account_id: str, *, previous_token: str | None = None
    ) -> Session:
        """Issue a fresh session only after verified login; never reuse a client ID."""
        timestamp = int(self.clock())
        session = Session(
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(32),
            timestamp + self.SESSION_LIFETIME,
        )
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._account(db, account_id)
            if previous_token:
                try:
                    old_hash = _secret_hash(previous_token)
                except AccountError:
                    old_hash = None
                db.execute(
                    "DELETE FROM account_sessions WHERE token_hash=? AND account_id=?",
                    (old_hash, account_id),
                )
            db.execute(
                "DELETE FROM account_sessions WHERE expires_at<=? OR last_seen_at<=?",
                (timestamp, timestamp - self.IDLE_LIFETIME),
            )
            db.execute(
                "INSERT INTO account_sessions VALUES (?, ?, ?, ?, ?, ?)",
                (
                    _secret_hash(session.token),
                    _secret_hash(session.csrf_token),
                    account_id,
                    timestamp,
                    session.expires_at,
                    timestamp,
                ),
            )
        return session

    def _session_account(self, db, token, *, csrf_token=None):
        token_hash = _secret_hash(token)
        row = db.execute(
            "SELECT * FROM account_sessions WHERE token_hash=?", (token_hash,)
        ).fetchone()
        timestamp = int(self.clock())
        if (
            row is None
            or row["expires_at"] <= timestamp
            or row["last_seen_at"] + self.IDLE_LIFETIME <= timestamp
        ):
            raise AccountError("Invalid or expired session")
        if csrf_token is not None and not secrets.compare_digest(
            row["csrf_hash"], _secret_hash(csrf_token)
        ):
            raise AccountError("Invalid session proof")
        db.execute(
            "UPDATE account_sessions SET last_seen_at=? WHERE token_hash=?",
            (timestamp, token_hash),
        )
        return row["account_id"]

    def authenticate(self, token: str) -> str:
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._session_account(db, token)

    def check_csrf(self, token: str, csrf_token: str) -> str:
        _secret_hash(
            csrf_token
        )  # Missing/invalid proof must not select the no-CSRF path.
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._session_account(db, token, csrf_token=csrf_token)

    def logout(self, token: str):
        try:
            token_hash = _secret_hash(token)
        except AccountError:
            return
        with self.service.db() as db:
            db.execute("DELETE FROM account_sessions WHERE token_hash=?", (token_hash,))

    def logout_all(self, token: str):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            account_id = self._session_account(db, token)
            db.execute("DELETE FROM account_sessions WHERE account_id=?", (account_id,))
