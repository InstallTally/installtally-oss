"""Configured OIDC code login, using Authlib verification and persisted one-time flows."""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx2 as httpx
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.starlette_client import OAuth
from joserfc.errors import JoseError

from fpmeasure.accounts import AccountError, Accounts, Session
from fpmeasure.contacts import Contacts


def _https_url(value, *, origin=False, local=False):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("Invalid identity configuration URL")
    parsed = urlsplit(value)
    valid_scheme = parsed.scheme == "https" or (
        local
        and parsed.scheme == "http"
        and parsed.hostname in ("localhost", "127.0.0.1", "::1")
    )
    if (
        not valid_scheme
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
        or parsed.query
        or (origin and parsed.path not in ("", "/"))
    ):
        raise ValueError("Identity configuration requires an explicit HTTPS URL")
    return value.rstrip("/") if origin else value


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class OidcConfig:
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    app_origin: str

    def __post_init__(self):
        _https_url(self.issuer)
        object.__setattr__(
            self, "app_origin", _https_url(self.app_origin, origin=True, local=True)
        )
        if (
            not isinstance(self.client_id, str)
            or not self.client_id
            or not isinstance(self.client_secret, str)
            or not self.client_secret
        ):
            raise ValueError("Configure the OIDC client ID and secret")

    @property
    def callback_url(self):
        return self.app_origin + "/auth/callback"


@dataclass(frozen=True)
class LoginStart:
    url: str = field(repr=False)
    binding: str = field(repr=False)
    expires_at: int


class OidcLogin:
    FLOW_LIFETIME = 600

    def __init__(self, accounts: Accounts, config: OidcConfig, *, transport=None):
        self.accounts = accounts
        self.contacts = Contacts(accounts)
        self.config = config
        # Authlib's debug output includes the PKCE verifier. Keep its log level
        # independent of a server's general DEBUG setting.
        logging.getLogger("authlib").setLevel(logging.WARNING)
        kwargs = {
            "scope": "openid email",
            "code_challenge_method": "S256",
            "timeout": 10.0,
            "follow_redirects": False,
        }
        if transport is not None:
            kwargs["transport"] = transport
        self.remote = OAuth().register(
            "identity",
            client_id=config.client_id,
            client_secret=config.client_secret,
            server_metadata_url=config.issuer.rstrip("/")
            + "/.well-known/openid-configuration",
            client_kwargs=kwargs,
        )
        self.provider_key = _digest(
            json.dumps([config.issuer, config.client_id, config.callback_url])
        )
        with accounts.service.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS login_flows (
                state_hash TEXT PRIMARY KEY, binding_hash TEXT NOT NULL,
                provider_key TEXT NOT NULL, nonce TEXT NOT NULL,
                verifier TEXT NOT NULL, expires_at INTEGER NOT NULL)""")

    async def _metadata(self):
        metadata = await self.remote.load_server_metadata()
        if metadata.get("issuer") != self.config.issuer:
            raise AccountError("Login provider configuration is invalid")
        for endpoint in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            _https_url(metadata.get(endpoint))
        algorithms = metadata.get("id_token_signing_alg_values_supported", ["RS256"])
        if not isinstance(algorithms, list):
            raise AccountError("Login provider configuration is invalid")
        allowed = [alg for alg in algorithms if alg in ("RS256", "PS256", "ES256")]
        if not allowed:
            raise AccountError("Login provider configuration is invalid")
        # Never accept none or a symmetric algorithm advertised by metadata.
        metadata["id_token_signing_alg_values_supported"] = allowed

    async def begin(self, *, choose_account=False) -> LoginStart:
        state, binding, nonce, verifier = [secrets.token_urlsafe(32) for _ in range(4)]
        try:
            await self._metadata()
            authorization = await self.remote.create_authorization_url(
                self.config.callback_url,
                state=state,
                nonce=nonce,
                code_verifier=verifier,
                **({"prompt": "select_account"} if choose_account else {}),
            )
        except (
            AuthlibBaseError,
            JoseError,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
        ):
            raise AccountError("Login provider is unavailable") from None
        timestamp = int(self.accounts.clock())
        expires_at = timestamp + self.FLOW_LIFETIME
        with self.accounts.service.db() as db:
            db.execute("DELETE FROM login_flows WHERE expires_at<=?", (timestamp,))
            db.execute(
                "INSERT INTO login_flows VALUES (?, ?, ?, ?, ?, ?)",
                (
                    _digest(state),
                    _digest(binding),
                    self.provider_key,
                    nonce,
                    verifier,
                    expires_at,
                ),
            )
        return LoginStart(authorization["url"], binding, expires_at)

    def _consume(self, state, binding):
        if any(
            not isinstance(value, str) or len(value) != 43 for value in (state, binding)
        ):
            raise AccountError("Invalid or expired login")
        with self.accounts.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT * FROM login_flows WHERE state_hash=? AND binding_hash=?
                   AND provider_key=? AND expires_at>?""",
                (
                    _digest(state),
                    _digest(binding),
                    self.provider_key,
                    int(self.accounts.clock()),
                ),
            ).fetchone()
            if row is None:
                raise AccountError("Invalid or expired login")
            db.execute("DELETE FROM login_flows WHERE state_hash=?", (_digest(state),))
            return dict(row)

    async def complete(
        self, *, state: str, binding: str, code: str, previous_token: str | None = None
    ) -> Session:
        identity, claims = await self._verify(state, binding, code)
        account = self.accounts._account_for_verified_identity(*identity)
        self.contacts.record_sign_in(account["id"], claims)
        return self.accounts._start_session(
            account["id"], previous_token=previous_token
        )

    async def identify(self, *, state: str, binding: str, code: str) -> str | None:
        """Account behind a fresh sign-in; no session, and None for a newcomer."""
        identity, claims = await self._verify(state, binding, code)
        account_id = self.accounts._known_account(*identity)
        if account_id is not None:
            self.contacts.record_sign_in(account_id, claims)
        return account_id

    async def _verify(self, state, binding, code):
        if not isinstance(code, str) or not code or len(code) > 4096:
            raise AccountError("Invalid login response")
        flow = self._consume(state, binding)
        try:
            await self._metadata()
            token = await self.remote.fetch_access_token(
                redirect_uri=self.config.callback_url,
                code=code,
                code_verifier=flow["verifier"],
            )
            claims = await self.remote.parse_id_token(
                token,
                nonce=flow["nonce"],
                leeway=30,
                claims_options={
                    "iss": {"essential": True, "value": self.config.issuer},
                    "aud": {"essential": True, "value": self.config.client_id},
                },
            )
            if claims is None:
                raise AccountError("ID token required")
            identity = self.accounts._check_identity(claims["iss"], claims["sub"])
        except (
            AuthlibBaseError,
            JoseError,
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
        ):
            # Never expose provider responses, claims, authorization codes or secrets.
            raise AccountError("Login could not be verified; start again") from None
        return identity, claims
