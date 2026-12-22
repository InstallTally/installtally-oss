"""MCP SDK OAuth adapter with explicit registrations and optional safe CIMD.

Consent methods are trusted application-server operations, exposed only through
the private BrowserAPI session/CSRF boundary when explicitly configured.
No dynamic registration or token passthrough. CIMD fetching is opt-in and bounded.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from contextvars import ContextVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mcp.server.auth.provider import AuthorizeError, TokenError
from mcp.server.auth.routes import (
    build_metadata,
    cors_middleware,
    create_auth_routes,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull
from pydantic import AnyHttpUrl, AnyUrl
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

from fpmeasure.accounts import AccountError
from fpmeasure.oauth_grants import READ, WRITE, OAuthGrants, _hash, _scopes, _url


class ConsentError(AccountError):
    """Invalid, expired, mismatched or already consumed consent request."""


def _origin(value):
    _url(value)
    parsed = urlsplit(value)
    if parsed.path or parsed.query or str(AnyHttpUrl(value)).rstrip("/") != value:
        raise ValueError("Use an exact origin without a path or trailing slash")
    return value


def _callback(url, **params):
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend((key, value) for key, value in params.items() if value is not None)
    return urlunsplit(parts._replace(query=urlencode(query)))


class OAuthServer:
    REQUEST_LIFETIME = 600
    MAX_PENDING = 1000

    @staticmethod
    def validate_configuration(
        public_url, app_origin, clients, *, allow_metadata=False
    ):
        """Pure validation before optional account/OAuth schema initialization."""
        origin, app = _origin(public_url), _origin(app_origin)
        if (
            not isinstance(clients, list)
            or not (0 if allow_metadata else 1) <= len(clients) <= 100
        ):
            raise ValueError("Configure between one and 100 verified public clients")
        registered = {}
        for raw in clients:
            if not isinstance(raw, dict) or set(raw) - {
                "client_id",
                "client_name",
                "redirect_uris",
                "scope",
            }:
                raise ValueError(
                    "Only explicit public client registrations are supported"
                )
            if (
                not isinstance(raw.get("client_id"), str)
                or not isinstance(raw.get("client_name"), str)
                or not isinstance(raw.get("redirect_uris"), list)
                or any(not isinstance(uri, str) for uri in raw["redirect_uris"])
                or ("scope" in raw and not isinstance(raw["scope"], str))
            ):
                raise ValueError("Invalid public client fields")
            client = OAuthClientInformationFull(
                **raw, token_endpoint_auth_method="none"
            )
            if (
                not client.client_id
                or len(client.client_id) > 2048
                or not client.client_name
                or len(client.client_name) > 120
                or client.client_id in registered
                or not client.redirect_uris
                or len(client.redirect_uris) > 10
            ):
                raise ValueError("Configure distinct named clients with callbacks")
            try:
                _scopes((client.scope or READ).split(" "))
            except TokenError:
                raise ValueError("Invalid client scopes") from None
            client.scope = client.scope or READ
            for supplied, parsed in zip(raw["redirect_uris"], client.redirect_uris):
                _url(supplied)
                if supplied != str(parsed) or any(
                    k in {"code", "error", "state", "iss"}
                    for k, _ in parse_qsl(urlsplit(supplied).query)
                ):
                    raise ValueError(
                        "Use exact canonical callbacks without response fields"
                    )
            registered[client.client_id] = client
        return origin, app, registered

    def __init__(
        self,
        grants: OAuthGrants,
        app_origin: str,
        clients: list[dict],
        *,
        metadata=None,
    ):
        self.grants = grants
        self.origin, self.app_origin, self.clients = self.validate_configuration(
            grants.accounts.service.public_url,
            app_origin,
            clients,
            allow_metadata=metadata is not None,
        )
        self.metadata = metadata
        self.current_client = ContextVar("fpmeasure_oauth_client", default=None)
        self.issuer = str(AnyHttpUrl(self.origin))
        if grants.resource != self.origin + "/mcp":
            raise ValueError("OAuth must use the service's exact MCP resource")
        self.clock = grants.clock
        with grants.accounts.service.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS oauth_requests (
                  request_hash TEXT PRIMARY KEY, issuer TEXT NOT NULL,
                  app_origin TEXT NOT NULL, client_id TEXT NOT NULL,
                  client_fingerprint TEXT NOT NULL, redirect_uri TEXT NOT NULL,
                  state TEXT, scopes TEXT NOT NULL, challenge TEXT NOT NULL,
                  expires_at INTEGER NOT NULL, binding_hash TEXT,
                  account_id TEXT REFERENCES accounts(id), consumed_at INTEGER);
                CREATE INDEX IF NOT EXISTS oauth_requests_expiry
                  ON oauth_requests(expires_at);
            """)

    @staticmethod
    def _fingerprint(client):
        return hashlib.sha256(client.model_dump_json().encode()).hexdigest()

    async def get_client(self, client_id):
        current = self.current_client.get()
        if current is not None and current.client_id == client_id:
            return current.model_copy(deep=True)
        client = self.clients.get(client_id)
        if client:
            return client.model_copy(deep=True)
        return await self.metadata.resolve(client_id) if self.metadata else None

    @staticmethod
    def redirect_allowed(client, value):
        if client is None:
            return False
        try:
            _url(value)
            parsed = AnyUrl(value)
            if str(parsed) != value:
                return False
            return str(client.validate_redirect_uri(parsed)) == value
        except (ValueError, InvalidRedirectUriError):
            return False

    async def client_for_request(self, handle):
        # Fetch outside SQLite transactions. A pending request authorizes only
        # resolution of its already recorded public client ID, never a body URL.
        with self.grants.accounts.service.db() as db:
            row = db.execute(
                "SELECT client_id FROM oauth_requests WHERE request_hash=? "
                "AND issuer=? AND app_origin=? "
                "AND consumed_at IS NULL AND expires_at>?",
                (_hash(handle), self.issuer, self.app_origin, int(self.clock())),
            ).fetchone()
        if row is None:
            raise ConsentError("Authorization request is unavailable")
        client = await self.get_client(row["client_id"])
        if client is None:
            raise ConsentError("Client metadata is unavailable; start again later")
        return client

    async def register_client(self, client_info):
        raise ValueError("Dynamic registration is disabled")

    async def authorize(self, client, params):
        try:
            scopes = _scopes(params.scopes or [READ])
        except TokenError:
            raise AuthorizeError(
                "invalid_scope", "Request read access and optionally write access"
            ) from None
        if params.resource != self.grants.resource:
            raise AuthorizeError(
                "invalid_request", "The exact MCP resource is required"
            )
        if (
            not _hash(params.code_challenge)
            or not params.redirect_uri_provided_explicitly
        ):
            raise AuthorizeError(
                "invalid_request", "Explicit callback and S256 challenge required"
            )
        if not self.redirect_allowed(client, str(params.redirect_uri)):
            raise AuthorizeError("invalid_request", "Unregistered callback")
        handle, failure = secrets.token_urlsafe(32), False
        with self.grants.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM oauth_requests WHERE expires_at<=?", (int(self.clock()),)
            )
            if (
                db.execute(
                    "SELECT count(*) FROM oauth_requests WHERE consumed_at IS NULL"
                ).fetchone()[0]
                >= self.MAX_PENDING
            ):
                failure = True
            else:
                db.execute(
                    "INSERT INTO oauth_requests "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
                    (
                        _hash(handle),
                        self.issuer,
                        self.app_origin,
                        client.client_id,
                        self._fingerprint(client),
                        str(params.redirect_uri),
                        params.state,
                        json.dumps(scopes),
                        params.code_challenge,
                        int(self.clock()) + self.REQUEST_LIFETIME,
                    ),
                )
        if failure:
            raise AuthorizeError("temporarily_unavailable", "Try again later")
        return self.app_origin + "/oauth/authorize?" + urlencode({"request": handle})

    def _request(self, db, handle, client=None):
        row = db.execute(
            "SELECT * FROM oauth_requests "
            "WHERE request_hash=? AND issuer=? AND app_origin=?",
            (_hash(handle), self.issuer, self.app_origin),
        ).fetchone()
        if (
            row is None
            or row["consumed_at"] is not None
            or row["expires_at"] <= int(self.clock())
        ):
            raise ConsentError("Authorization request is unavailable")
        client = client or self.clients.get(row["client_id"])
        if (
            client is None
            or client.client_id != row["client_id"]
            or self._fingerprint(client) != row["client_fingerprint"]
        ):
            raise ConsentError("Client registration changed; start again")
        return row, client

    @staticmethod
    def _bound(row, binding, account):
        hashed = _hash(binding)
        if not hashed or row["binding_hash"] != hashed or row["account_id"] != account:
            raise ConsentError(
                "Authorization request belongs to another browser session"
            )

    def bind_request(self, handle, binding, account_id, *, client=None):
        """Call only behind verified browser-session authentication."""
        if not _hash(binding):
            raise ConsentError("Browser binding is required")
        with self.grants.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, client = self._request(db, handle, client)
            if not db.execute(
                "SELECT 1 FROM accounts WHERE id=?", (account_id,)
            ).fetchone():
                raise ConsentError("Account is unavailable")
            if row["binding_hash"] is not None:
                if row["binding_hash"] != _hash(binding):
                    raise ConsentError(
                        "Authorization request belongs to another browser"
                    )
                if row["account_id"] is not None:
                    self._bound(row, binding, account_id)
            if row["account_id"] is None:
                db.execute(
                    "UPDATE oauth_requests SET binding_hash=?,account_id=? "
                    "WHERE request_hash=?",
                    (_hash(binding), account_id, _hash(handle)),
                )
            return self._description(row, client)

    @staticmethod
    def _description(row, client):
        return dict(
            client_id=client.client_id,
            client_name=client.client_name,
            redirect_uri=row["redirect_uri"],
            scopes=json.loads(row["scopes"]),
            expires_at=row["expires_at"],
        )

    def start_request(self, handle, binding, *, client=None):
        """Trusted app-server call before login; no account or grant is created."""
        hashed = _hash(binding)
        if not hashed:
            raise ConsentError("Browser binding is required")
        with self.grants.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, client = self._request(db, handle, client)
            if row["binding_hash"] is not None and row["binding_hash"] != hashed:
                raise ConsentError("Authorization request belongs to another browser")
            db.execute(
                "UPDATE oauth_requests SET binding_hash=? WHERE request_hash=?",
                (hashed, _hash(handle)),
            )
            return self._description(row, client)

    def list_grants(self, account_id):
        """Own consent history, with live access distinguished from original scope."""
        now, result = int(self.clock()), []
        with self.grants.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.grants.accounts._account(db, account_id)
            rows = db.execute(
                "SELECT * FROM oauth_grants WHERE account_id=? AND resource=? "
                "ORDER BY created_at DESC,id",
                (account_id, self.grants.resource),
            ).fetchall()
            for row in rows:
                grant = self.grants._grant(db, row["id"])
                scopes = []
                # An ended connection shows what it used last. Names stay hidden
                # for workspaces this account can no longer open.
                workspaces = [
                    dict(id=ws.id, name=ws.name, role=ws.role)
                    for ws in grant["workspaces"]
                ] if grant else [
                    dict(ws)
                    for ws in db.execute(
                        """SELECT c.workspace_id AS id, w.name, m.role
                           FROM oauth_grant_workspaces c
                           LEFT JOIN memberships m
                             ON m.workspace_id=c.workspace_id AND m.account_id=?
                           LEFT JOIN workspaces w ON w.id=m.workspace_id
                           WHERE c.grant_id=? AND c.removed_at IS NULL
                           ORDER BY c.workspace_id!=?, c.rowid""",
                        (account_id, row["id"], row["workspace_id"]),
                    )
                ]
                if grant:
                    tokens = db.execute(
                        "SELECT scopes FROM oauth_tokens WHERE grant_id=? "
                        "AND consumed_at IS NULL AND expires_at>?",
                        (row["id"], now),
                    ).fetchall()
                    if tokens:
                        status = "active"
                        scopes = sorted(
                            {
                                s
                                for token in tokens
                                for s in self.grants._effective(grant, token["scopes"])
                            }
                        )
                    elif db.execute(
                        "SELECT 1 FROM oauth_codes WHERE grant_id=? "
                        "AND consumed_at IS NULL AND expires_at>?",
                        (row["id"], now),
                    ).fetchone():
                        status = "pending"
                        scopes = self.grants._effective(grant, row["scopes"])
                    else:
                        status = "expired"
                else:
                    status = "expired" if row["expires_at"] <= now else "revoked"
                client = self.clients.get(row["client_id"])
                result.append(
                    dict(
                        id=row["id"],
                        workspace_id=row["workspace_id"],
                        workspace_name=next(
                            (
                                ws["name"]
                                for ws in workspaces
                                if ws["id"] == row["workspace_id"]
                            ),
                            None,
                        ),
                        workspaces=workspaces,
                        client_id=row["client_id"],
                        client_name=client.client_name if client else row["client_id"],
                        scopes=json.loads(row["scopes"]),
                        effective_scopes=scopes,
                        status=status,
                        created_at=row["created_at"],
                        expires_at=row["expires_at"],
                    )
                )
        return result

    def _decide(
        self, handle, binding, account, workspaces=None, scopes=None, *, client=None, prepare=None
    ):
        with self.grants.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, _ = self._request(db, handle, client)
            self._bound(row, binding, account)
            params = {"state": row["state"], "iss": self.issuer}
            if workspaces is None:
                params["error"] = "access_denied"
            else:
                if not set(scopes).issubset(json.loads(row["scopes"])):
                    raise ConsentError("Cannot grant more access than requested")
                if prepare:
                    prepare(db)
                result = self.grants._issue_code(
                    db,
                    account,
                    workspaces,
                    row["client_id"],
                    row["redirect_uri"],
                    row["challenge"],
                    scopes,
                )
                if isinstance(result, TokenError):
                    raise ConsentError(result.error_description)
                params["code"] = result
            db.execute(
                "UPDATE oauth_requests SET consumed_at=? WHERE request_hash=?",
                (int(self.clock()), _hash(handle)),
            )
            return _callback(row["redirect_uri"], **params)

    def approve(
        self, handle, binding, account_id, workspace_ids, scopes, *, client=None, prepare=None
    ):
        """`prepare(db)` runs in the same transaction, before access is checked."""
        try:
            scopes = _scopes(scopes)
        except TokenError:
            raise ConsentError("Invalid consent scopes") from None
        if not workspace_ids:
            raise ConsentError("Select a workspace")
        return self._decide(
            handle, binding, account_id, workspace_ids, scopes, client=client, prepare=prepare
        )

    def deny(self, handle, binding, account_id, *, client=None):
        return self._decide(handle, binding, account_id, client=client)

    async def load_authorization_code(self, client, code):
        return self.grants.load_code(client.client_id, code)

    async def exchange_authorization_code(self, client, code):
        return self.grants.exchange_code(client.client_id, code.code)

    async def load_refresh_token(self, client, token):
        return self.grants.load_refresh(client.client_id, token)

    async def exchange_refresh_token(self, client, token, scopes):
        return self.grants.refresh(client.client_id, token.token, scopes)

    async def load_access_token(self, token):
        return self.grants.load_access(token)

    async def revoke_token(self, token):
        self.grants.revoke_token(token.client_id, token.token)

    def routes(self):
        registration = ClientRegistrationOptions(valid_scopes=[READ, WRITE])
        revocation = RevocationOptions(enabled=True)
        metadata = build_metadata(
            AnyHttpUrl(self.issuer), None, registration, revocation
        ).model_dump(mode="json", exclude_none=True)
        metadata.update(
            token_endpoint_auth_methods_supported=["none"],
            revocation_endpoint_auth_methods_supported=["none"],
            authorization_response_iss_parameter_supported=True,
        )
        if self.metadata is not None:
            metadata["client_id_metadata_document_supported"] = True

        async def discover(request):
            return JSONResponse(metadata)

        routes = [
            *create_auth_routes(
                self,
                AnyHttpUrl(self.issuer),
                client_registration_options=registration,
                revocation_options=revocation,
            ),
            *create_protected_resource_routes(
                AnyHttpUrl(self.grants.resource),
                [AnyHttpUrl(self.issuer)],
                [READ, WRITE],
                "InstallTally",
            ),
        ]
        routes[0] = Route(
            "/.well-known/oauth-authorization-server",
            cors_middleware(discover, ["GET", "OPTIONS"]),
            methods=["GET", "OPTIONS"],
        )
        for route in routes:
            route.app = OAuthEndpoint(route.app, self, route.path)
        return routes


class OAuthEndpoint:
    """Bound inputs and close inspected SDK 1.30.0 integration gaps.

    The SDK still validates client, scope, code expiry, redirect and S256 proof,
    authenticates token/revocation requests and performs protocol serialization.
    """

    def __init__(self, app, server, path):
        self.app, self.server, self.path = app, server, path

    def error(self, values, error="invalid_request", *, status=400):
        client = self.server.current_client.get() or self.server.clients.get(
            values.get("client_id")
        )
        redirect = values.get("redirect_uri")
        if (
            self.path == "/authorize"
            and client is not None
            and client.client_id == values.get("client_id")
            and self.server.redirect_allowed(client, redirect)
        ):
            return RedirectResponse(
                _callback(
                    redirect,
                    error=error,
                    state=values.get("state"),
                    iss=self.server.issuer,
                ),
                status_code=302,
            )
        return JSONResponse({"error": error}, status_code=status)

    async def __call__(self, scope, receive, send):
        token = self.server.current_client.set(None)
        try:
            return await self.handle(scope, receive, send)
        finally:
            self.server.current_client.reset(token)

    async def handle(self, scope, receive, send):
        original_send = send

        async def secure_send(message):
            if message["type"] == "http.response.start":
                headers = dict(message.get("headers", []))
                headers.update(
                    {
                        b"cache-control": b"no-store",
                        b"pragma": b"no-cache",
                        b"referrer-policy": b"no-referrer",
                    }
                )
                if self.path != "/authorize":
                    headers[b"access-control-allow-origin"] = b"*"
                # SDK error callbacks need the same issuer as successful consent.
                if self.path == "/authorize" and b"location" in headers:
                    location = headers[b"location"].decode("latin1")
                    query = dict(parse_qsl(urlsplit(location).query))
                    if "error" in query and "iss" not in query:
                        headers[b"location"] = _callback(
                            location, iss=self.server.issuer
                        ).encode("latin1")
                message["headers"] = list(headers.items())
            await original_send(message)

        send = secure_send
        if scope["method"] == "OPTIONS" or self.path.startswith("/.well-known/"):
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        body = await request.body()
        if len(body) > 8192 or len(scope.get("query_string", b"")) > 8192:
            return await self.error({}, status=413)(scope, receive, send)
        if request.method == "POST":
            if (
                request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                != "application/x-www-form-urlencoded"
            ):
                return await self.error({}, status=415)(scope, receive, send)
            if scope.get("query_string"):
                return await self.error({})(scope, receive, send)
            encoded = body
        else:
            if body:
                return await self.error({})(scope, receive, send)
            encoded = scope.get("query_string", b"")
        try:
            raw = encoded.decode("ascii")
            if re.search(r"%(?![0-9a-fA-F]{2})", raw):
                raise ValueError("Invalid form encoding")
            pairs = parse_qsl(
                raw, keep_blank_values=True, errors="strict", max_num_fields=32
            )
            values = dict(pairs)
            if len(values) != len(pairs):
                raise ValueError("Duplicate OAuth parameters")
        except (ValueError, UnicodeError):
            return await self.error({})(scope, receive, send)

        client = await self.server.get_client(values.get("client_id"))
        self.server.current_client.set(client)
        if self.path == "/authorize":
            if not self.server.redirect_allowed(client, values.get("redirect_uri")):
                return await self.error({})(scope, receive, send)
            if values.get("resource") != self.server.grants.resource:
                return await self.error(values, "invalid_target")(scope, receive, send)
            if values.get("code_challenge_method") != "S256" or not _hash(
                values.get("code_challenge")
            ):
                return await self.error(values)(scope, receive, send)
            try:
                _scopes(values.get("scope", READ).split(" "))
            except TokenError:
                return await self.error(values, "invalid_scope")(scope, receive, send)
        elif self.path == "/token":
            grant = values.get("grant_type")
            if (
                grant in ("authorization_code", "refresh_token")
                and values.get("resource") != self.server.grants.resource
            ):
                return await self.error(values, "invalid_target")(scope, receive, send)
            if grant == "authorization_code" and client is not None:
                if not self.server.redirect_allowed(
                    client, values.get("redirect_uri")
                ) or not re.fullmatch(
                    r"[A-Za-z0-9._~-]{43,128}", values.get("code_verifier", "")
                ):
                    return await self.error(values)(scope, receive, send)
            if "scope" in values:
                try:
                    _scopes(values["scope"].split(" "))
                except TokenError:
                    return await self.error(values, "invalid_scope")(
                        scope, receive, send
                    )
        elif self.path == "/revoke" and "client_secret" not in values:
            # SDK RevocationRequest declares nullable client_secret as required.
            # Only registered public clients are enabled; an empty field is not
            # authentication and ClientAuthenticator still validates client_id.
            body = urlencode(pairs + [("client_secret", "")]).encode()

        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        forwarded = dict(scope)
        forwarded["headers"] = [
            (k, v) for k, v in scope["headers"] if k != b"content-length"
        ] + [(b"content-length", str(len(body)).encode())]
        return await self.app(forwarded, replay, send)
