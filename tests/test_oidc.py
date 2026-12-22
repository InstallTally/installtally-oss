"""Exercise real Authlib token validation against a signed, isolated OIDC provider."""

import asyncio
import base64
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import pytest
from joserfc import jwt
from joserfc.jwk import RSAKey

from fpmeasure.accounts import AccountError, Accounts
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.service import Service


class Provider:
    def __init__(self):
        self.issuer = "https://identity.example.test"
        self.key = RSAKey.generate_key(2048, {"kid": "fixture-key"})
        self.claim_changes = {}
        self.omit = []
        self.bad_signature = False
        self.no_id_token = False
        self.discovery_issuer = self.issuer
        self.token_requests = []
        self.authorization = None

    def request(self, request):
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": self.discovery_issuer,
                    "authorization_endpoint": self.issuer + "/authorize",
                    "token_endpoint": self.issuer + "/token",
                    "jwks_uri": self.issuer + "/jwks",
                    "response_types_supported": ["code"],
                    "subject_types_supported": ["public"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        if request.url.path == "/jwks":
            return httpx.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        if request.url.path == "/token":
            data = parse_qs(request.content.decode())
            self.token_requests.append(data)
            assert request.headers["authorization"].startswith("Basic ")
            assert data["grant_type"] == ["authorization_code"]
            assert data["redirect_uri"] == ["https://app.example.test/auth/callback"]
            verifier = data["code_verifier"][0]
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .rstrip(b"=")
                .decode()
            )
            assert challenge == self.authorization["code_challenge"][0]
            assert verifier not in self.authorization["code_challenge"]
            if data["code"] == ["provider-rejected"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            claims = {
                "iss": self.issuer,
                "sub": "customer-123",
                "aud": "fixture-client",
                "iat": int(time.time()),
                "exp": int(time.time()) + 300,
                "nonce": self.authorization["nonce"][0],
            } | self.claim_changes
            for key in self.omit:
                claims.pop(key, None)
            signing_key = (
                RSAKey.generate_key(2048, {"kid": "fixture-key"})
                if self.bad_signature
                else self.key
            )
            token = jwt.encode(
                {"alg": "RS256", "kid": "fixture-key"}, claims, signing_key
            )
            response = {
                "access_token": "fixture-provider-access-token",
                "token_type": "Bearer",
                "id_token": token,
            }
            if self.no_id_token:
                response.pop("id_token")
            return httpx.Response(200, json=response)
        raise AssertionError(f"Unexpected provider request: {request.url.path}")


@pytest.fixture
def login(tmp_path):
    service = Service(tmp_path / "identity.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    provider = Provider()
    config = OidcConfig(
        issuer=provider.issuer,
        client_id="fixture-client",
        client_secret="fixture-client-secret",
        app_origin="https://app.example.test",
    )
    flow = OidcLogin(accounts, config, transport=httpx.MockTransport(provider.request))
    return flow, provider


def start(flow, provider):
    begun = asyncio.run(flow.begin())
    provider.authorization = parse_qs(urlsplit(begun.url).query)
    return begun, provider.authorization["state"][0]


def finish(flow, begun, state, **kwargs):
    return asyncio.run(
        flow.complete(
            state=state, binding=begun.binding, code="provider-code", **kwargs
        )
    )


def assert_no_identity(flow):
    with flow.accounts.service.db() as db:
        assert db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0] == 0


def test_code_flow_uses_pkce_minimal_scope_verified_identity_and_fresh_session(login):
    flow, provider = login
    begun, state = start(flow, provider)
    assert urlsplit(begun.url).netloc == "identity.example.test"
    assert provider.authorization["scope"] == ["openid email"]
    assert provider.authorization["response_type"] == ["code"]
    assert provider.authorization["code_challenge_method"] == ["S256"]
    assert "fixture-client-secret" not in begun.url
    assert begun.binding not in begun.url
    with flow.accounts.service.db() as db:
        rows = json.dumps(
            [dict(row) for row in db.execute("SELECT * FROM login_flows")]
        )
        assert begun.binding not in rows and state not in rows
    session = finish(flow, begun, state)
    account_id = flow.accounts.authenticate(session.token)
    assert flow.accounts.list_workspaces(account_id) == []
    assert len(provider.token_requests) == 1
    with flow.accounts.service.db() as db:
        row = db.execute(
            "SELECT issuer, subject, account_id FROM account_identities"
        ).fetchone()
        assert tuple(row) == (provider.issuer, "customer-123", account_id)
        assert db.execute("SELECT COUNT(*) FROM login_flows").fetchone()[0] == 0
        assert "fixture-provider-access-token" not in "\n".join(db.iterdump())
    with pytest.raises(AccountError):
        finish(flow, begun, state)
    assert len(provider.token_requests) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "https://evil.example.test"},
        {"aud": "another-client"},
        {"nonce": "not-the-login-nonce"},
        {"exp": 1},
        {"iat": 9_999_999_999},
        {"azp": "other-client"},
        {"aud": ["fixture-client", "other-client"]},
        {"sub": ""},
        {"sub": 123},
        {"aud": "another-client", "azp": "fixture-client"},
        {"aud": []},
        {"aud": ""},
    ],
)
def test_invalid_signed_claims_never_create_an_account_or_session(login, changes):
    flow, provider = login
    provider.claim_changes = changes
    begun, state = start(flow, provider)
    with pytest.raises(AccountError, match="Login could not be verified"):
        finish(flow, begun, state)
    assert_no_identity(flow)


@pytest.mark.parametrize("claim", ["iss", "sub", "aud", "exp", "iat", "nonce"])
def test_required_claim_cannot_be_omitted(login, claim):
    flow, provider = login
    provider.omit = [claim]
    begun, state = start(flow, provider)
    with pytest.raises(AccountError):
        finish(flow, begun, state)
    assert_no_identity(flow)


@pytest.mark.parametrize("failure", ["signature", "missing_id_token", "provider_error"])
def test_signature_token_or_exchange_failure_is_closed_and_consumes_flow(
    login, failure
):
    flow, provider = login
    provider.bad_signature = failure == "signature"
    provider.no_id_token = failure == "missing_id_token"
    begun, state = start(flow, provider)
    with pytest.raises(AccountError):
        asyncio.run(
            flow.complete(
                state=state,
                binding=begun.binding,
                code="provider-rejected"
                if failure == "provider_error"
                else "provider-code",
            )
        )
    assert_no_identity(flow)
    with pytest.raises(AccountError):
        finish(flow, begun, state)
    assert len(provider.token_requests) == 1


def test_state_is_bound_to_browser_and_configuration_and_expires(login):
    flow, provider = login
    begun, state = start(flow, provider)
    for state_value, binding in [
        (state, "x" * 43),
        ("x" * 43, begun.binding),
        ("", ""),
    ]:
        with pytest.raises(AccountError):
            asyncio.run(
                flow.complete(state=state_value, binding=binding, code="provider-code")
            )
    assert provider.token_requests == []
    original_clock = flow.accounts.clock
    flow.accounts.clock = lambda: begun.expires_at
    with pytest.raises(AccountError):
        finish(flow, begun, state)
    flow.accounts.clock = original_clock
    assert_no_identity(flow)
    assert provider.token_requests == []


def test_mismatched_discovery_issuer_is_rejected_before_redirect(login):
    flow, provider = login
    provider.discovery_issuer = "https://evil.example.test"
    with pytest.raises(AccountError):
        start(flow, provider)
    assert_no_identity(flow)


def test_repeat_verified_login_keeps_account_and_rotates_existing_session(login):
    flow, provider = login
    begun, state = start(flow, provider)
    first = finish(flow, begun, state)
    account_id = flow.accounts.authenticate(first.token)
    begun, state = start(flow, provider)
    second = finish(flow, begun, state, previous_token=first.token)
    assert flow.accounts.authenticate(second.token) == account_id
    with pytest.raises(AccountError):
        flow.accounts.authenticate(first.token)


def test_concurrent_callbacks_exchange_the_code_only_once(login):
    flow, provider = login
    begun, state = start(flow, provider)
    barrier = Barrier(2)

    def callback():
        barrier.wait()
        try:
            finish(flow, begun, state)
            return "signed-in"
        except AccountError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: callback(), range(2)))
    assert sorted(results) == ["rejected", "signed-in"]
    assert len(provider.token_requests) == 1


def test_an_inflight_login_cannot_move_to_another_client_configuration(login):
    flow, provider = login
    begun, state = start(flow, provider)
    other = OidcLogin(
        flow.accounts,
        OidcConfig(
            issuer=provider.issuer,
            client_id="other-client",
            client_secret="other-secret",
            app_origin=flow.config.app_origin,
        ),
        transport=httpx.MockTransport(provider.request),
    )
    with pytest.raises(AccountError):
        finish(other, begun, state)
    assert provider.token_requests == []
    assert_no_identity(flow)


def test_multiple_audiences_require_this_client_in_audience_and_authorized_party(login):
    flow, provider = login
    provider.claim_changes = {
        "aud": ["fixture-client", "other-client"],
        "azp": "fixture-client",
    }
    begun, state = start(flow, provider)
    session = finish(flow, begun, state)
    assert flow.accounts.authenticate(session.token)


@pytest.mark.parametrize(
    "origin",
    [
        "http://app.example.test",
        "https://app.example.test/path",
        "https://user:pass@app.example.test",
        "https://app.example.test?next=evil",
        "https://app.example.test#fragment",
    ],
)
def test_callback_origin_is_explicit_and_cannot_be_an_open_redirect(origin):
    with pytest.raises(ValueError):
        OidcConfig(
            issuer="https://identity.example.test",
            client_id="client",
            client_secret="secret",
            app_origin=origin,
        )
