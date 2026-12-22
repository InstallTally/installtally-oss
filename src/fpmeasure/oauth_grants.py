"""Persistent workspace OAuth grants, behind verified consent and SDK handlers.

One grant covers one or more workspaces of the account that approved it. Each
workspace keeps its own membership check, so losing one never widens or ends
access to the others.

issue_code is a trusted internal entry point, never a public account/client
provisioning API. The OAuth adapter must validate client metadata, redirect URI,
resource and S256 proof using the SDK before exchanging a code. This store owns
atomic consumption, current membership, expiry, rotation and revocation.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import uuid4

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    RefreshToken,
    TokenError,
)
from mcp.shared.auth import OAuthToken
from pydantic import Field

from fpmeasure.accounts import AccountError, Accounts, PermissionDenied

READ = "fpmeasure:read"
WRITE = "fpmeasure:write"


@dataclass(frozen=True)
class GrantWorkspace:
    id: str
    name: str
    role: str

    @property
    def writable(self):
        return self.role in ("owner", "editor")


class GrantCode(AuthorizationCode):
    code: str = Field(repr=False)
    grant_id: str
    workspace_id: str


class GrantAccess(AccessToken):
    token: str = Field(repr=False)
    grant_id: str
    workspace_id: str
    workspaces: tuple[GrantWorkspace, ...]


class GrantRefresh(RefreshToken):
    token: str = Field(repr=False)
    grant_id: str


class GrantTokens(OAuthToken):
    access_token: str = Field(repr=False)
    refresh_token: str | None = Field(default=None, repr=False)


def _hash(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        return None
    return hashlib.sha256(value.encode()).hexdigest()


def _scopes(values):
    if (
        not isinstance(values, (list, tuple))
        or not values
        or any(
            not isinstance(value, str) or value not in (READ, WRITE) for value in values
        )
        or len(set(values)) != len(values)
        or READ not in values
    ):
        raise TokenError(
            "invalid_scope", "Request read access and optionally write access"
        )
    return sorted(values)


def _url(value, *, resource=False):
    if (
        not isinstance(value, str)
        or value != value.strip()
        or len(value) > 2048
        or not value.isascii()
    ):
        raise ValueError("Configure an explicit HTTPS URL")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid URL port") from None
    if (
        parsed.username
        or parsed.password
        or not parsed.hostname
        or parsed.fragment
        or re.search(r"[\x00-\x20\x7f]", value)
        or (
            parsed.scheme != "https"
            and not (
                parsed.scheme == "http"
                and parsed.hostname in ("127.0.0.1", "localhost", "::1")
            )
        )
        or (resource and (parsed.query or not parsed.path or parsed.path.endswith("/")))
        or port == 0
    ):
        raise ValueError(
            "Configure an explicit HTTPS URL; loopback HTTP is allowed locally"
        )
    return value


class OAuthGrants:
    CODE_LIFETIME = 300
    ACCESS_LIFETIME = 600
    REFRESH_LIFETIME = 14 * 86400
    GRANT_LIFETIME = 30 * 86400
    MAX_WORKSPACES = 50

    def __init__(self, accounts: Accounts, resource: str, *, clock=time.time):
        self.accounts = accounts
        self.resource = _url(resource, resource=True)
        self.clock = clock
        with accounts.service.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS oauth_grants (
                  id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
                  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                  client_id TEXT NOT NULL, resource TEXT NOT NULL, scopes TEXT NOT NULL,
                  membership_epoch INTEGER NOT NULL,
                  created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                  revoked_at INTEGER);
                CREATE INDEX IF NOT EXISTS oauth_grants_account
                  ON oauth_grants(account_id);
                CREATE TABLE IF NOT EXISTS oauth_codes (
                  code_hash TEXT PRIMARY KEY,
                  grant_id TEXT NOT NULL REFERENCES oauth_grants(id),
                  redirect_uri TEXT NOT NULL, challenge TEXT NOT NULL,
                  expires_at INTEGER NOT NULL, consumed_at INTEGER);
                CREATE TABLE IF NOT EXISTS oauth_tokens (
                  token_hash TEXT PRIMARY KEY,
                  grant_id TEXT NOT NULL REFERENCES oauth_grants(id),
                  kind TEXT NOT NULL CHECK(kind IN ('access', 'refresh')),
                  scopes TEXT NOT NULL,
                  expires_at INTEGER NOT NULL, consumed_at INTEGER);
                CREATE INDEX IF NOT EXISTS oauth_tokens_grant ON oauth_tokens(grant_id);
                CREATE INDEX IF NOT EXISTS account_membership_epochs
                  ON account_audit(workspace_id, subject_id, operation, id);
                -- oauth_grants.workspace_id stays one of the covered workspaces,
                -- because an earlier release reads only that column.
                CREATE TABLE IF NOT EXISTS oauth_grant_workspaces (
                  grant_id TEXT NOT NULL REFERENCES oauth_grants(id) ON DELETE CASCADE,
                  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                  membership_epoch INTEGER NOT NULL,
                  added_at INTEGER NOT NULL, removed_at INTEGER,
                  PRIMARY KEY(grant_id, workspace_id));
                INSERT OR IGNORE INTO oauth_grant_workspaces
                  SELECT id, workspace_id, membership_epoch, created_at, NULL
                  FROM oauth_grants;
            """)

    @staticmethod
    def _epoch(db, account, workspace):
        # Removal/readdition is a new membership even if no token was used while absent.
        return db.execute(
            """SELECT COALESCE(MAX(id),0) FROM account_audit
            WHERE workspace_id=? AND subject_id=? AND operation='member.removed' """,
            (workspace, account),
        ).fetchone()[0]

    def _revoke(self, db, grant_id):
        db.execute(
            "UPDATE oauth_grants SET revoked_at=COALESCE(revoked_at,?) WHERE id=?",
            (int(self.clock()), grant_id),
        )

    def _grant(self, db, grant_id, client_id=None):
        row = db.execute(
            "SELECT * FROM oauth_grants WHERE id=? AND resource=?",
            (grant_id, self.resource),
        ).fetchone()
        if row is None or (client_id is not None and row["client_id"] != client_id):
            return None
        if row["revoked_at"] is not None or row["expires_at"] <= int(self.clock()):
            return None
        workspaces = self._covered(db, row)
        if not workspaces:
            self._revoke(db, row["id"])
            return None
        return dict(row) | {"workspace_id": workspaces[0].id, "workspaces": workspaces}

    def _covered(self, db, grant):
        """Workspaces the grant still reaches; the one named by the grant first.

        A workspace whose membership ended is dropped for good: joining it again
        is a new membership that nobody approved for this connection. When none is
        left the caller ends the grant, and its rows stay to show what it used.
        """
        covered, lost = [], []
        for row in db.execute(
            """SELECT c.workspace_id AS id, c.membership_epoch, w.name
               FROM oauth_grant_workspaces c JOIN workspaces w ON w.id=c.workspace_id
               WHERE c.grant_id=? AND c.removed_at IS NULL
               ORDER BY c.workspace_id!=?, c.rowid""",
            (grant["id"], grant["workspace_id"]),
        ).fetchall():
            role = self._role(db, grant["account_id"], row["id"])
            if role and row["membership_epoch"] == self._epoch(
                db, grant["account_id"], row["id"]
            ):
                covered.append(GrantWorkspace(row["id"], row["name"], role))
            else:
                lost.append(row["id"])
        if covered:
            for workspace_id in lost:
                self._drop(db, grant["id"], workspace_id)
        if covered and covered[0].id != grant["workspace_id"]:
            self._lead(db, grant["id"], covered[0].id)
        return tuple(covered)

    def _role(self, db, account_id, workspace_id):
        try:
            return self.accounts._authorize(db, account_id, workspace_id, "read")
        except PermissionDenied:
            return None

    def _cover(self, db, grant_id, account_id, workspace_id):
        db.execute(
            """INSERT INTO oauth_grant_workspaces VALUES (?,?,?,?,NULL)
               ON CONFLICT(grant_id, workspace_id) DO UPDATE SET
                 membership_epoch=excluded.membership_epoch,
                 added_at=excluded.added_at, removed_at=NULL""",
            (
                grant_id,
                workspace_id,
                self._epoch(db, account_id, workspace_id),
                int(self.clock()),
            ),
        )

    def _drop(self, db, grant_id, workspace_id):
        db.execute(
            """UPDATE oauth_grant_workspaces SET removed_at=?
               WHERE grant_id=? AND workspace_id=? AND removed_at IS NULL""",
            (int(self.clock()), grant_id, workspace_id),
        )

    @staticmethod
    def _lead(db, grant_id, workspace_id):
        db.execute(
            """UPDATE oauth_grants SET workspace_id=c.workspace_id,
                 membership_epoch=c.membership_epoch
               FROM oauth_grant_workspaces c
               WHERE oauth_grants.id=? AND c.grant_id=oauth_grants.id
                 AND c.workspace_id=?""",
            (grant_id, workspace_id),
        )

    @staticmethod
    def _effective(grant, encoded):
        """Scopes usable in at least one covered workspace."""
        writable = any(ws.writable for ws in grant["workspaces"])
        return [s for s in json.loads(encoded) if s == READ or writable]

    @staticmethod
    def role_in(grant, workspace_id):
        return next(
            (ws.role for ws in grant["workspaces"] if ws.id == workspace_id), None
        )

    def issue_code(
        self, account_id, workspace_ids, client_id, redirect_uri, code_challenge, scopes
    ):
        """Only after verified consent to already validated client metadata.

        `workspace_ids` is one workspace ID or a list of them.
        """
        scopes = _scopes(scopes)
        if (
            not isinstance(client_id, str)
            or not client_id
            or len(client_id) > 2048
            or not _hash(code_challenge)
        ):
            raise TokenError("invalid_request", "Invalid client or S256 challenge")
        try:
            _url(redirect_uri)
        except ValueError:
            raise TokenError("invalid_request", "Invalid callback URL") from None
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            result = self._issue_code(
                db,
                account_id,
                workspace_ids,
                client_id,
                redirect_uri,
                code_challenge,
                scopes,
            )
        # SDK TokenError is frozen; raising through a generator context manager
        # would fail while Python assigns its traceback. Raise after the context.
        if isinstance(result, TokenError):
            raise result
        return self.load_code(client_id, result)

    def _issue_code(
        self,
        db,
        account_id,
        workspace_ids,
        client_id,
        redirect_uri,
        code_challenge,
        scopes,
    ):
        """Trusted validated input; share the caller's consent transaction.

        Return protocol errors instead of raising a frozen SDK exception through
        the generator transaction manager. Unexpected SQL failures still roll back.
        """
        chosen = [workspace_ids] if isinstance(workspace_ids, str) else workspace_ids
        if (
            not isinstance(chosen, (list, tuple))
            or not 1 <= len(chosen) <= self.MAX_WORKSPACES
            or any(not isinstance(ws, str) for ws in chosen)
            or len(set(chosen)) != len(chosen)
        ):
            return TokenError("invalid_grant", "Choose one or more workspaces")
        roles = [self._role(db, account_id, ws) for ws in chosen]
        if not all(roles):
            return TokenError("invalid_grant", "Workspace is unavailable")
        if WRITE in scopes and set(roles) == {"viewer"}:
            return TokenError(
                "invalid_scope", "Current membership permits read access only"
            )
        now, code, grant_id = int(self.clock()), secrets.token_urlsafe(32), str(uuid4())
        db.execute(
            "INSERT INTO oauth_grants VALUES (?,?,?,?,?,?,?,?,?,NULL)",
            (
                grant_id,
                account_id,
                chosen[0],
                client_id,
                self.resource,
                json.dumps(scopes),
                self._epoch(db, account_id, chosen[0]),
                now,
                now + self.GRANT_LIFETIME,
            ),
        )
        for workspace_id in chosen:
            self._cover(db, grant_id, account_id, workspace_id)
        db.execute(
            "INSERT INTO oauth_codes VALUES (?,?,?,?,?,NULL)",
            (
                _hash(code),
                grant_id,
                redirect_uri,
                code_challenge,
                now + self.CODE_LIFETIME,
            ),
        )
        return code

    def _code(self, db, client_id, code):
        row = db.execute(
            "SELECT * FROM oauth_codes WHERE code_hash=?", (_hash(code),)
        ).fetchone()
        if row is None:
            return None, None
        grant = self._grant(db, row["grant_id"], client_id)
        if grant is None:
            return None, None
        if row["consumed_at"] is not None:
            self._revoke(db, grant["id"])
            return None, None
        if row["expires_at"] <= int(self.clock()):
            return None, None
        return row, grant

    def load_code(self, client_id, code):
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, grant = self._code(db, client_id, code)
            if row is None:
                return None
            return GrantCode(
                code=code,
                grant_id=grant["id"],
                workspace_id=grant["workspace_id"],
                subject=grant["account_id"],
                client_id=client_id,
                scopes=self._effective(grant, grant["scopes"]),
                expires_at=row["expires_at"],
                code_challenge=row["challenge"],
                redirect_uri=row["redirect_uri"],
                redirect_uri_provided_explicitly=True,
                resource=self.resource,
            )

    def _mint(self, db, grant, scopes):
        now = int(self.clock())
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        access_end = min(now + self.ACCESS_LIFETIME, grant["expires_at"])
        for kind, token, end in [
            ("access", access, access_end),
            ("refresh", refresh, min(now + self.REFRESH_LIFETIME, grant["expires_at"])),
        ]:
            db.execute(
                "INSERT INTO oauth_tokens VALUES (?,?,?,?,?,NULL)",
                (_hash(token), grant["id"], kind, json.dumps(scopes), end),
            )
        return GrantTokens(
            access_token=access,
            refresh_token=refresh,
            expires_in=access_end - now,
            scope=" ".join(scopes),
        )

    def exchange_code(self, client_id, code):
        result = None
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, grant = self._code(db, client_id, code)
            if row is not None:
                db.execute(
                    "UPDATE oauth_codes SET consumed_at=? WHERE code_hash=?",
                    (int(self.clock()), _hash(code)),
                )
                result = self._mint(db, grant, self._effective(grant, grant["scopes"]))
        # Raise outside the transaction so a replay's revocation is committed.
        if result is None:
            raise TokenError(
                "invalid_grant", "Invalid, expired or consumed authorization code"
            )
        return result

    def _token(self, db, kind, raw, client_id=None):
        row = db.execute(
            "SELECT * FROM oauth_tokens WHERE token_hash=? AND kind=?",
            (_hash(raw), kind),
        ).fetchone()
        if row is None:
            return None, None
        grant = self._grant(db, row["grant_id"], client_id)
        if grant is None:
            return None, None
        if row["consumed_at"] is not None:
            if kind == "refresh":
                self._revoke(db, grant["id"])
            return None, None
        if row["expires_at"] <= int(self.clock()):
            return None, None
        return row, grant

    def load_access(self, token):
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, grant = self._token(db, "access", token)
            if row is None:
                return None
            return GrantAccess(
                token=token,
                grant_id=grant["id"],
                workspace_id=grant["workspace_id"],
                workspaces=grant["workspaces"],
                client_id=grant["client_id"],
                subject=grant["account_id"],
                resource=self.resource,
                scopes=self._effective(grant, row["scopes"]),
                expires_at=row["expires_at"],
            )

    def load_refresh(self, client_id, token):
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, grant = self._token(db, "refresh", token, client_id)
            if row is None:
                return None
            return GrantRefresh(
                token=token,
                grant_id=grant["id"],
                client_id=client_id,
                resource=self.resource,
                subject=grant["account_id"],
                scopes=self._effective(grant, row["scopes"]),
                expires_at=row["expires_at"],
            )

    def refresh(self, client_id, token, scopes=None):
        requested = None if scopes is None else _scopes(scopes)
        result = None
        scope_error = False
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, grant = self._token(db, "refresh", token, client_id)
            if row is not None:
                allowed = self._effective(grant, row["scopes"])
                requested = allowed if requested is None else requested
                if not set(requested).issubset(allowed):
                    scope_error = True
                else:
                    now = int(self.clock())
                    db.execute(
                        "UPDATE oauth_tokens SET consumed_at=? WHERE token_hash=?",
                        (now, _hash(token)),
                    )
                    db.execute(
                        """UPDATE oauth_tokens SET consumed_at=? WHERE grant_id=?
                           AND kind='access' AND consumed_at IS NULL""",
                        (now, grant["id"]),
                    )
                    result = self._mint(db, grant, requested)
        if scope_error:
            raise TokenError(
                "invalid_scope", "Refresh cannot increase granted permissions"
            )
        if result is None:
            raise TokenError(
                "invalid_grant", "Invalid, expired or consumed refresh token"
            )
        return result

    def revoke_token(self, client_id, token):
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT g.id FROM oauth_tokens t
                JOIN oauth_grants g ON g.id=t.grant_id
                WHERE t.token_hash=? AND g.client_id=? AND g.resource=?""",
                (_hash(token), client_id, self.resource),
            ).fetchone()
            if row:
                self._revoke(db, row["id"])

    def revoke_grant(self, account_id, grant_id):
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT id FROM oauth_grants
                   WHERE id=? AND account_id=? AND resource=?""",
                (grant_id, account_id, self.resource),
            ).fetchone()
            if row is None:
                raise PermissionDenied("Grant not found or permission denied")
            self._revoke(db, grant_id)

    def _own_live_grant(self, db, account_id, grant_id):
        grant = self._grant(db, grant_id)
        return grant if grant and grant["account_id"] == account_id else None

    def _extend(self, db, grant, workspace_id):
        """Add a workspace to a live grant. Raises for one its account cannot open."""
        account_id, grant_id = grant["account_id"], grant["id"]
        role = self.accounts._authorize(db, account_id, workspace_id, "read")
        if self.role_in(grant, workspace_id) is not None:
            return
        # Counted from the rows: one transaction can add several.
        covered = db.execute(
            """SELECT COUNT(*) FROM oauth_grant_workspaces
               WHERE grant_id=? AND removed_at IS NULL""",
            (grant_id,),
        ).fetchone()[0]
        if covered >= self.MAX_WORKSPACES:
            raise AccountError(
                f"One connection can use up to {self.MAX_WORKSPACES} workspaces"
            )
        self._cover(db, grant_id, account_id, workspace_id)
        if role != "viewer":
            # A refresh without a writable workspace narrowed the tokens.
            # The account now gives back what it approved.
            db.execute(
                """UPDATE oauth_tokens SET scopes=?
                   WHERE grant_id=? AND consumed_at IS NULL""",
                (grant["scopes"], grant_id),
            )

    def add_workspace(self, account_id, grant_id, workspace_id):
        """Let a connection this account approved also use another workspace."""
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            grant = self._own_live_grant(db, account_id, grant_id)
            if grant is not None:
                self._extend(db, grant, workspace_id)
        if grant is None:
            raise PermissionDenied("Connection not found or no longer active")

    def remove_workspace(self, account_id, grant_id, workspace_id):
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            grant = self._own_live_grant(db, account_id, grant_id)
            if grant is not None and self.role_in(grant, workspace_id) is not None:
                rest = [ws.id for ws in grant["workspaces"] if ws.id != workspace_id]
                if not rest:
                    raise AccountError(
                        "This is the only workspace left. Revoke the connection instead."
                    )
                self._drop(db, grant_id, workspace_id)
                if grant["workspace_id"] == workspace_id:
                    self._lead(db, grant_id, rest[0])
        if grant is None:
            raise PermissionDenied("Connection not found or no longer active")

    def list_grants(self, account_id):
        with self.accounts.service.db() as db:
            self.accounts._account(db, account_id)
            rows = db.execute(
                """SELECT id,workspace_id,client_id,resource,scopes,
                   created_at,expires_at,revoked_at
                FROM oauth_grants WHERE account_id=? AND resource=?
                ORDER BY created_at,id""",
                (account_id, self.resource),
            ).fetchall()
            return [dict(row) | {"scopes": json.loads(row["scopes"])} for row in rows]
