"""Use two accounts of one person together without signing out.

The person stays signed in and proves the other account with a fresh sign-in in
the same browser. Both accounts are theirs, so they choose which workspaces both
open and which AI connections of either account use them. The result is ordinary
membership: it is listed under Access in each workspace and an owner can remove
it there.
"""

import hashlib
import re
import secrets

from fpmeasure.accounts import AccountError, PermissionDenied

MAX_WORKSPACES = 50


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        raise AccountError("This request is invalid or expired. Start again.")
    return hashlib.sha256(value.encode()).hexdigest()


class AccountLinks:
    LIFETIME = 600

    def __init__(self, login, oauth=None):
        self.login, self.accounts, self.oauth = login, login.accounts, oauth
        with self.accounts.service.db() as db:
            # One row is first a sign-in in progress (owner_id empty), then,
            # under a new key, a proven account waiting for the choice.
            db.execute("""CREATE TABLE IF NOT EXISTS account_links (
                key_hash TEXT PRIMARY KEY,
                actor_id TEXT NOT NULL REFERENCES accounts(id),
                owner_id TEXT REFERENCES accounts(id),
                expires_at INTEGER NOT NULL)""")

    def _save(self, db, key, actor_id, owner_id=None):
        timestamp = int(self.accounts.clock())
        db.execute("DELETE FROM account_links WHERE expires_at<=?", (timestamp,))
        db.execute(
            "INSERT INTO account_links VALUES (?,?,?,?)",
            (_digest(key), actor_id, owner_id, timestamp + self.LIFETIME),
        )

    def _find(self, db, key, actor_id, *, proven):
        row = db.execute(
            f"""SELECT * FROM account_links WHERE key_hash=? AND actor_id=?
                AND expires_at>? AND owner_id IS {"NOT NULL" if proven else "NULL"}""",
            (_digest(key), actor_id, int(self.accounts.clock())),
        ).fetchone()
        if row is None:
            raise AccountError("This request is invalid or expired. Start again.")
        return row

    @staticmethod
    def _forget(db, key):
        db.execute("DELETE FROM account_links WHERE key_hash=?", (_digest(key),))

    async def start(self, actor_id):
        begun = await self.login.begin(choose_account=True)
        with self.accounts.service.db() as db:
            self._save(db, begun.binding, actor_id)
        return begun

    async def complete(self, actor_id, *, state, binding, code):
        """Prove the other account. No session and no new account is created."""
        with self.accounts.service.db() as db:
            self._find(db, binding, actor_id, proven=False)
            self._forget(db, binding)
        owner_id = await self.login.identify(state=state, binding=binding, code=code)
        if owner_id is None:
            return {"link": None, "problem": "unknown_account"}
        if owner_id == actor_id:
            return {"link": None, "problem": "same_account"}
        link = secrets.token_urlsafe(32)
        with self.accounts.service.db() as db:
            self._save(db, link, actor_id, owner_id)
        return {"link": link, "problem": None}

    def view(self, actor_id, link):
        """Workspaces either account owns, and the live AI connections of both."""
        with self.accounts.service.db() as db:
            owner_id = self._find(db, link, actor_id, proven=True)["owner_id"]
            workspaces = [
                {
                    "id": row["id"], "name": row["name"],
                    "account": "other" if row["theirs"] else "yours",
                    "joined": row["members"] == 2,
                }
                for row in db.execute(
                    """SELECT w.id, w.name, COUNT(*) AS members,
                         SUM(m.role='owner' AND m.account_id=?) AS theirs
                       FROM workspaces w JOIN memberships m ON m.workspace_id=w.id
                       WHERE m.account_id IN (?,?)
                       GROUP BY w.id HAVING SUM(m.role='owner')>0
                       ORDER BY w.name, w.id""",
                    (owner_id, owner_id, actor_id),
                )
            ]
        return {
            "email": self.login.contacts.view(owner_id)["email"],
            "workspaces": workspaces,
            "connections": [
                # Approved access, not today's: sharing can bring writing back.
                {key: grant[key] for key in ("id", "client_name", "scopes", "created_at")} | {"account": account}
                for account, account_id in (("yours", actor_id), ("other", owner_id))
                for grant in (self.oauth.list_grants(account_id) if self.oauth else [])
                if grant["status"] == "active"
            ],
        }

    def share(self, actor_id, link, workspace_ids, grant_ids):
        """Open the chosen workspaces from both accounts and the chosen AI connections, all or none."""
        if len(workspace_ids) > MAX_WORKSPACES:
            raise AccountError(f"Select up to {MAX_WORKSPACES} workspaces")
        if not workspace_ids or len(set(workspace_ids)) != len(workspace_ids):
            raise AccountError("Select at least one workspace")
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            both = self._find(db, link, actor_id, proven=True)["owner_id"], actor_id
            for workspace_id in workspace_ids:
                roles = [self.accounts._member_role(db, workspace_id, account_id) for account_id in both]
                if "owner" not in roles:
                    raise PermissionDenied("Workspace owner required")
                # Never change a role somebody already gave an account.
                if None in roles:
                    self.accounts._set_member(
                        db, both[roles.index("owner")], workspace_id, both[roles.index(None)], "owner"
                    )
            for grant_id in dict.fromkeys(grant_ids):
                grant = self.oauth and self.oauth.grants._grant(db, grant_id)
                if not grant or grant["account_id"] not in both:
                    raise PermissionDenied("An AI connection you selected has ended, so nothing was shared. Check the list and choose again.")
                for workspace_id in workspace_ids:
                    self.oauth.grants._extend(db, grant, workspace_id)
            self._forget(db, link)
        return {"shared": workspace_ids}

    def join(self, db, actor_id, links, workspace_ids):
        """Open the chosen workspaces of proven accounts from this one.

        Part of the caller's transaction, so a refused connection shares nothing.
        """
        owner_ids = [self._find(db, link, actor_id, proven=True)["owner_id"] for link in links]
        for workspace_id in workspace_ids:
            if self.accounts._member_role(db, workspace_id, actor_id) is None:
                for owner_id in owner_ids:
                    if self.accounts._member_role(db, workspace_id, owner_id) == "owner":
                        self.accounts._set_member(db, owner_id, workspace_id, actor_id, "owner")
                        break
        for link in links:
            self._forget(db, link)
