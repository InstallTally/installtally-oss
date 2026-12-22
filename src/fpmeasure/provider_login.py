"""A sign-in at a provider that ends with the owner picking one account or property.

Shared by Connect with Facebook and the Google Analytics button. The provider's
secret waits here, encrypted, only until the owner picks; then it moves to the
connection itself and is stored like any other saved secret.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from asyncio import to_thread

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.maintenance import _print
from fpmeasure.service import ServiceError


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def create_requests(db, name):
    """Short-lived attempts: a state before the provider's dialog, then an encrypted secret during the choice."""
    db.execute(f"""
    CREATE TABLE IF NOT EXISTS {name}_requests (
      request_hash TEXT PRIMARY KEY, kind TEXT NOT NULL, account_id TEXT NOT NULL,
      workspace TEXT NOT NULL, product_id TEXT NOT NULL, expires_at INTEGER NOT NULL,
      key_id TEXT, nonce BLOB, ciphertext BLOB, accounts TEXT)""")


def erase_expired(db, name, now):
    db.execute(f"DELETE FROM {name}_requests WHERE expires_at<=?", (int(now),))


class ProviderLogin:
    """Subclasses name the provider, build its dialog address and save the choice."""

    LIFETIME = 900
    NAME = ERROR = CHOICES = NOTHING = None  # table and log name, provider error, what is offered, outcome without any
    EXPIRED = UNAVAILABLE = NOT_OFFERED = None  # messages to the owner

    def __init__(self, connections, config, *, exchange, offer, log=_print):
        self.connections, self.config = connections, config
        self.service, self.keys, self.clock = connections.service, connections.keys, connections.clock
        self.exchange, self.offer, self.log = exchange, offer, log
        self.table = f"{self.NAME}_requests"

    def _dialog(self, state):
        raise NotImplementedError

    def available(self, workspace):
        return self.config.workspaces is None or workspace in self.config.workspaces

    def _aad(self, request_hash, account_id, workspace, product_id, key_id):
        return json.dumps(["fpmeasure-provider-v1", self.NAME, request_hash, account_id, workspace,
                           product_id, key_id], separators=(",", ":")).encode()

    def start(self, account_id, workspace, product_id):
        state, now = secrets.token_urlsafe(32), int(self.clock())
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.connections._owner(db, account_id, workspace, product_id)
            if not self.available(workspace):
                raise ServiceError(self.UNAVAILABLE)
            # One attempt at a time per owner and app keeps the table bounded.
            db.execute(f"DELETE FROM {self.table} WHERE expires_at<=? OR (account_id=? AND product_id=?)",
                       (now, account_id, product_id))
            db.execute(f"INSERT INTO {self.table} VALUES (?,'state',?,?,?,?,NULL,NULL,NULL,NULL)",
                       (_hash(state), account_id, workspace, product_id, now + self.LIFETIME))
        return {"url": self._dialog(state)}

    def _find(self, db, kind, value, account_id):
        row = None
        if isinstance(value, str) and re.fullmatch(r"[\w-]{43}", value):
            row = db.execute(
                f"SELECT * FROM {self.table} WHERE request_hash=? AND kind=? AND account_id=? AND expires_at>?",
                (_hash(value), kind, account_id, int(self.clock()))).fetchone()
        if row is None:
            raise ServiceError(self.EXPIRED)
        return row

    def complete(self, account_id, *, state, code):
        """Consume the state once, then trade the code for a secret and the list of what it opens."""
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = dict(self._find(db, "state", state, account_id))
            self.connections._owner(db, account_id, row["workspace"], row["product_id"])
            db.execute(f"DELETE FROM {self.table} WHERE request_hash=?", (row["request_hash"],))
        back = {"workspace": row["workspace"], "product_id": row["product_id"], "request_id": None}
        if not code:
            return back | {"outcome": "cancelled"}
        step = "exchange"
        try:
            secret = self.exchange(self.config, code)
            step = self.CHOICES
            offered = self.offer(secret)
        except self.ERROR as error:
            self.log({"event": self.NAME, "status": "failed", "step": step, "error": error.code})
            return back | {"outcome": "cancelled" if error.code == "not_granted" else "failed"}
        if not offered:
            return back | {"outcome": self.NOTHING}
        request_id, key_id, nonce = secrets.token_urlsafe(32), self.keys.active_key, secrets.token_bytes(12)
        where = (account_id, row["workspace"], row["product_id"])
        ciphertext = AESGCM(self.keys._keys[key_id]).encrypt(
            nonce, secret.encode(), self._aad(_hash(request_id), *where, key_id))
        with self.service.db() as db:
            db.execute(f"INSERT INTO {self.table} VALUES (?,'choice',?,?,?,?,?,?,?,?)",
                       (_hash(request_id), *where, int(self.clock()) + self.LIFETIME, key_id, nonce, ciphertext,
                        json.dumps(offered)))
        return back | {"outcome": "choose", "request_id": request_id}

    def _choice(self, account_id, workspace, product_id, request_id):
        with self.service.db() as db:
            self.connections._owner(db, account_id, workspace, product_id)
            row = dict(self._find(db, "choice", request_id, account_id))
        if (row["workspace"], row["product_id"]) != (workspace, product_id):
            raise ServiceError(self.EXPIRED)
        return row

    def choices(self, account_id, workspace, product_id, request_id):
        return {self.CHOICES: json.loads(self._choice(account_id, workspace, product_id, request_id)["accounts"])}

    def _choose(self, account_id, workspace, product_id, request_id, chosen, save):
        row = self._choice(account_id, workspace, product_id, request_id)
        if chosen not in [a["id"] for a in json.loads(row["accounts"])]:
            raise ServiceError(self.NOT_OFFERED)
        try:
            secret = AESGCM(self.keys._keys[row["key_id"]]).decrypt(
                row["nonce"], row["ciphertext"],
                self._aad(row["request_hash"], account_id, workspace, product_id, row["key_id"])).decode()
        except Exception:  # noqa: BLE001 - any failure means the waiting secret is unusable
            raise ServiceError(self.EXPIRED) from None
        saved = save(secret)
        with self.service.db() as db:
            db.execute(f"DELETE FROM {self.table} WHERE request_hash=?", (row["request_hash"],))
        return saved


class StartInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class CompleteInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    state: str = Field(repr=False, max_length=100)
    code: str | None = Field(default=None, repr=False, max_length=4096)


def request_scope(request):
    """Who asks, for which workspace and app."""
    return (
        request.state.account_id,
        request.headers.get("x-fpmeasure-workspace", ""),
        request.path_params["product_id"],
    )


class LoginAPI:
    """The private routes of one provider's sign-in. `choice` is the body that names what the owner picked."""

    def __init__(self, login, choice, read_body):
        self.login, self.choice_model, self.read_body = login, choice, read_body

    async def start(self, request):
        await self.read_body(request, StartInput)
        return JSONResponse(await to_thread(self.login.start, *request_scope(request)))

    async def complete(self, request):
        data = await self.read_body(request, CompleteInput)
        return JSONResponse(await to_thread(lambda: self.login.complete(request.state.account_id, **data)))

    async def choice(self, request):
        args = (*request_scope(request), request.path_params["request_id"])
        if request.method in ("GET", "HEAD"):
            return JSONResponse(await to_thread(self.login.choices, *args))
        data = await self.read_body(request, self.choice_model)
        return JSONResponse(await to_thread(lambda: self.login.choose(*args, **data)))

    def routes(self, connection_path, complete_path):
        return [
            Route(connection_path + "/login", self.start, methods=["POST"]),
            Route(connection_path + "/login/{request_id}", self.choice, methods=["GET", "POST"]),
            Route(complete_path, self.complete, methods=["POST"]),
        ]
