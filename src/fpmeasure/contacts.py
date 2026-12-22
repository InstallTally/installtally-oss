"""Customer email addresses and the separate choice to receive product news.

The address comes only from a verified Google sign-in. It never identifies or
links accounts, and it is not available through MCP, REST or workspace members.
Messages about the account need no choice; product news needs a recorded one.
"""

import argparse
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from fpmeasure.accounts import AccountError

# Shown in the panel and stored with every choice. Change the text, not old rows.
NEWS_WORDING = (
    "When news is on, we email you about new features and other InstallTally news. "
    "You can turn it off at any time under Account and sessions."
)
_ADDRESS = re.compile(r"[!-~]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_UNSAFE = set('@<>()[],;:\\"')

_SERVICE = "SELECT DISTINCT email FROM account_contacts ORDER BY email"
_NEWS = """SELECT DISTINCT c.email FROM account_contacts c JOIN news_choices n ON n.id=(
    SELECT MAX(id) FROM news_choices WHERE account_id=c.account_id)
    WHERE n.granted=1 ORDER BY c.email"""


def _verified_address(claims):
    email = claims.get("email")
    if claims.get("email_verified") is not True or not isinstance(email, str):
        return None
    if len(email) > 254 or not _ADDRESS.fullmatch(email):
        return None
    return None if _UNSAFE & set(email.rpartition("@")[0]) else email


def _recipients(db, audience):
    if audience not in ("service", "news"):
        raise AccountError("Audience must be service or news")
    return [row[0] for row in db.execute(_NEWS if audience == "news" else _SERVICE)]


class Contacts:
    def __init__(self, accounts):
        self.accounts = accounts
        with accounts.service.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS account_contacts (
                  account_id TEXT PRIMARY KEY REFERENCES accounts(id),
                  email TEXT NOT NULL, updated_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS news_choices (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  account_id TEXT NOT NULL REFERENCES accounts(id),
                  granted INTEGER NOT NULL CHECK(granted IN (0, 1)),
                  wording TEXT NOT NULL, created_at INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS news_choices_account ON news_choices(account_id, id);
            """)

    def record_sign_in(self, account_id, claims):
        """Keep the last verified address; a sign-in without one changes nothing."""
        email = _verified_address(claims)
        if email is None:
            return
        with self.accounts.service.db() as db:
            db.execute(
                """INSERT INTO account_contacts VALUES (?, ?, ?)
                   ON CONFLICT(account_id) DO UPDATE SET email=excluded.email,
                   updated_at=excluded.updated_at WHERE email<>excluded.email""",
                (account_id, email, int(self.accounts.clock())),
            )

    def view(self, account_id):
        with self.accounts.service.db() as db:
            contact = db.execute(
                "SELECT email FROM account_contacts WHERE account_id=?", (account_id,)
            ).fetchone()
            choice = db.execute(
                "SELECT granted FROM news_choices WHERE account_id=? ORDER BY id DESC LIMIT 1",
                (account_id,),
            ).fetchone()
        return {
            "email": contact["email"] if contact else None,
            "news": bool(choice["granted"]) if choice else None,
            "news_wording": NEWS_WORDING,
        }

    def choose_news(self, account_id, granted):
        if granted and self.view(account_id)["email"] is None:
            raise AccountError("Sign out and sign in again, so Google can share your email address")
        with self.accounts.service.db() as db:
            db.execute(
                "INSERT INTO news_choices(account_id, granted, wording, created_at) VALUES (?, ?, ?, ?)",
                (account_id, int(granted), NEWS_WORDING, int(self.accounts.clock())),
            )

    def recipients(self, audience):
        with self.accounts.service.db() as db:
            return _recipients(db, audience)


def main():
    parser = argparse.ArgumentParser(description="Count or list customer email addresses (operator only).")
    parser.add_argument("--db", required=True)
    parser.add_argument("--audience", choices=("service", "news"), required=True)
    parser.add_argument("--show", action="store_true", help="print the addresses instead of the count")
    args = parser.parse_args()
    uri = Path(args.db).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        found = _recipients(db, args.audience)
    print("\n".join(found) if args.show else f"{args.audience}: {len(found)}")


if __name__ == "__main__":
    main()
