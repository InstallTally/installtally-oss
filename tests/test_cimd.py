"""CIMD metadata and connection-time SSRF checks with actual HTTPCore parsing."""

import asyncio
import json
import socket
import ssl

import anyio
import httpcore
import pytest
from mcp.shared.auth import InvalidRedirectUriError
from pydantic import AnyUrl

from fpmeasure.cimd import (
    ClientMetadata,
    MetadataError,
    PublicNetworkBackend,
    fetch_document,
    parse_document,
    validate_document_url,
)

URL = "https://client.example/oauth/client.json"
DOCUMENT = dict(
    client_id=URL,
    client_name="Fixture client",
    application_type="native",
    redirect_uris=["http://127.0.0.1/callback", "https://client.example/callback"],
    token_endpoint_auth_method="none",
    grant_types=["authorization_code", "refresh_token"],
)


@pytest.mark.parametrize(
    "url",
    [
        "http://client.example/client.json",
        "https://client.example/",
        "https://client.example",
        URL + "?mode=none",
        URL + "#fragment",
        "https://user:secret@client.example/client.json",
        "https://client.example:8443/client.json",
        "https://client.example/a/../client.json",
        "https://client.example/%2e%2e/client.json",
        "https://client.example/%252e%252e/client.json",
        "https://127.0.0.1/client.json",
        "https://[::1]/client.json",
        "https://localhost/client.json",
        "https://2130706433/client.json",
        "https://client.example./client.json",
        "https://CLIENT.example/client.json",
        "https://client.example\\@127.0.0.1/client.json",
        URL + "\n",
    ],
)
def test_invalid_metadata_url_is_rejected_before_network(url):
    with pytest.raises(MetadataError):
        validate_document_url(url)


@pytest.mark.parametrize(
    "patch",
    [
        {"client_id": URL + "/other"},
        {"client_name": ""},
        {"client_name": "x" * 121},
        {"redirect_uris": []},
        {"redirect_uris": ["https://client.example/cb#code"]},
        {"redirect_uris": ["https://client.example/cb?state=chosen"]},
        {"redirect_uris": ["http://external.example/callback"]},
        {"redirect_uris": ["javascript:alert(1)"]},
        {"redirect_uris": [True]},
        {"token_endpoint_auth_method": "private_key_jwt"},
        {"token_endpoint_auth_methods_supported": ["private_key_jwt"]},
        {"token_endpoint_auth_methods_supported": "none"},
        {"client_secret": "forbidden"},
        {"grant_types": ["client_credentials"]},
        {"response_types": ["token"]},
        {"scope": "fpmeasure:write"},
        {"application_type": "unexpected"},
    ],
)
def test_unusable_or_mismatched_metadata_is_rejected(patch):
    with pytest.raises(MetadataError):
        parse_document(URL, json.dumps(DOCUMENT | patch).encode())


def test_native_loopback_ports_vary_but_callback_identity_does_not():
    client = parse_document(URL, json.dumps(DOCUMENT).encode())
    callback = AnyUrl("http://127.0.0.1:49152/callback")
    assert client.validate_redirect_uri(callback) == callback
    for uri in [
        "http://localhost:49152/callback",
        "http://127.0.0.1:49152/other",
        "http://127.0.0.1:49152/callback?injected=1",
        "https://client.example:49152/callback",
    ]:
        with pytest.raises(InvalidRedirectUriError):
            client.validate_redirect_uri(AnyUrl(uri))
    web = parse_document(
        URL, json.dumps(DOCUMENT | {"application_type": "web"}).encode()
    )
    with pytest.raises(InvalidRedirectUriError):
        web.validate_redirect_uri(callback)


def test_plural_auth_methods_choose_supported_none_without_fetching_logos_or_keys():
    client = parse_document(
        URL,
        json.dumps(
            DOCUMENT
            | {
                "token_endpoint_auth_method": "private_key_jwt",
                "token_endpoint_auth_methods_supported": ["private_key_jwt", "none"],
                "logo_uri": "http://127.0.0.1/private",
                "jwks_uri": "http://169.254.169.254/secret",
            }
        ).encode(),
    )
    assert client.token_endpoint_auth_method == "none"
    assert client.logo_uri is None and client.jwks_uri is None
    assert client.scope == "fpmeasure:read fpmeasure:write"


@pytest.mark.parametrize(
    "body", [b'{"client_id":"x","client_id":"y"}', b"[]", b'{"x":NaN}', b"\xff", b"{"]
)
def test_duplicate_invalid_or_nonobject_json_fails(body):
    with pytest.raises(MetadataError):
        parse_document(URL, body)


class Stream(httpcore.AsyncMockStream):
    def __init__(self, data, peer="8.8.8.8"):
        super().__init__(data)
        self.peer, self.tls, self.sent, self.closed = peer, [], [], False

    def get_extra_info(self, info):
        return (
            (self.peer, 443) if info == "server_addr" else super().get_extra_info(info)
        )

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.tls.append(
            (server_hostname, ssl_context.check_hostname, ssl_context.verify_mode)
        )
        return self

    async def write(self, buffer, timeout=None):
        self.sent.append(buffer)

    async def aclose(self):
        self.closed = True


def network(data, addresses=("8.8.8.8",), peer="8.8.8.8"):
    stream, calls, resolutions = Stream(data, peer), [], []

    class Connector(httpcore.AsyncNetworkBackend):
        async def connect_tcp(self, host, port, **kwargs):
            calls.append((host, port))
            return stream

    async def resolve(host, port, **kwargs):
        resolutions.append((host, port))
        return [
            (
                socket.AF_INET6 if ":" in ip else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (ip, port),
            )
            for ip in addresses
        ]

    return (
        PublicNetworkBackend(resolver=resolve, backend=Connector()),
        stream,
        calls,
        resolutions,
    )


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "192.0.2.1",
        "::1",
        "fc00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
        "2001::1",
    ],
)
def test_all_resolved_addresses_must_be_public_before_connecting(address):
    backend, _, calls, _ = network([], addresses=("8.8.8.8", address))
    with pytest.raises(MetadataError):
        asyncio.run(backend.connect_tcp("client.example", 443))
    assert calls == []


def test_unexpected_connected_peer_is_closed_before_http_or_tls():
    backend, stream, _, _ = network([], peer="127.0.0.1")
    with pytest.raises(MetadataError):
        asyncio.run(backend.connect_tcp("client.example", 443))
    assert stream.closed and not stream.sent and not stream.tls


def response(body, status=200, headers=b""):
    return [
        f"HTTP/1.1 {status} Result\r\n".encode()
        + b"Content-Type: application/json\r\n"
        + headers
        + f"Content-Length: {len(body)}\r\n\r\n".encode(),
        body,
    ]


def test_fetch_uses_pinned_ip_original_host_and_verified_tls_without_proxy(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    backend, stream, calls, resolutions = network(
        response(json.dumps(DOCUMENT).encode())
    )
    headers, body = asyncio.run(fetch_document(URL, network_backend=backend))
    assert json.loads(body) == DOCUMENT
    assert resolutions == [("client.example", 443)]
    assert calls == [("8.8.8.8", 443)]
    assert stream.tls == [("client.example", True, ssl.CERT_REQUIRED)]
    assert b"Host: client.example\r\n" in b"".join(stream.sent)
    assert b"Authorization" not in b"".join(stream.sent)
    assert stream.closed


@pytest.mark.parametrize(
    "status,headers,body",
    [
        (302, b"Location: http://127.0.0.1/private\r\n", b"{}"),
        (200, b"Content-Encoding: gzip\r\n", b"compressed"),
        (200, b"", b"x" * 65537),
    ],
)
def test_fetch_refuses_redirects_encoding_and_oversized_body(status, headers, body):
    backend, stream, calls, _ = network(response(body, status, headers))
    with pytest.raises(MetadataError):
        asyncio.run(fetch_document(URL, network_backend=backend))
    assert len(calls) == 1 and stream.closed


def test_cache_honors_expiry_age_no_store_and_never_returns_stale_on_failure():
    now, calls, control, failing = [10], [], ["max-age=600"], [False]

    async def fetch(url):
        calls.append(url)
        if failing[0]:
            raise MetadataError("Unavailable")
        return {b"cache-control": control[0].encode(), b"age": b"10"}, json.dumps(
            DOCUMENT | {"client_id": url}
        ).encode()

    async def scenario():
        resolver = ClientMetadata(fetch=fetch, clock=lambda: now[0])
        a = await resolver.resolve(URL)
        a.client_name = "Mutated caller copy"
        assert (await resolver.resolve(URL)).client_name == DOCUMENT["client_name"]
        assert len(calls) == 1
        now[0] += 301
        failing[0] = True
        assert await resolver.resolve(URL) is None
        failing[0] = False
        control[0] = "no-store"
        assert await resolver.resolve(URL)
        assert await resolver.resolve(URL)
        assert len(calls) == 4
        control[0] = "max-age=300"
        for i in range(140):
            await resolver.resolve(URL + f"/{i}")
        assert len(resolver.cache) <= 128

    asyncio.run(scenario())


def test_negative_age_cannot_extend_cache_past_its_upper_bound():
    now, calls = [0], []

    async def fetch(url):
        calls.append(url)
        return {b"cache-control": b"max-age=300", b"age": b"-999"}, json.dumps(
            DOCUMENT
        ).encode()

    async def scenario():
        resolver = ClientMetadata(fetch=fetch, clock=lambda: now[0])
        await resolver.resolve(URL)
        now[0] = 301
        await resolver.resolve(URL)
        assert len(calls) == 2

    asyncio.run(scenario())


def test_repeated_cache_headers_preserve_no_store():
    backend, _, _, _ = network(
        response(
            json.dumps(DOCUMENT).encode(),
            headers=b"Cache-Control: no-store\r\nCache-Control: max-age=300\r\n",
        )
    )
    headers, _ = asyncio.run(fetch_document(URL, network_backend=backend))
    assert b"no-store" in headers[b"cache-control"]


def test_chunked_body_limit_does_not_depend_on_content_length():
    body = b"x" * 65537
    backend, stream, _, _ = network(
        [
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n",
            f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n",
        ]
    )
    with pytest.raises(MetadataError):
        asyncio.run(fetch_document(URL, network_backend=backend))
    assert stream.closed


def test_network_timeout_is_a_controlled_metadata_failure():
    class Unavailable(httpcore.AsyncNetworkBackend):
        async def connect_tcp(self, *args, **kwargs):
            raise httpcore.ConnectTimeout("Sensitive network details")

    with pytest.raises(MetadataError) as failure:
        asyncio.run(fetch_document(URL, network_backend=Unavailable()))
    assert "Sensitive" not in str(failure.value)


def test_outbound_work_is_bounded_without_waiting_queue():
    async def scenario():
        release, started, calls = anyio.Event(), anyio.Event(), []

        async def fetch(url):
            calls.append(url)
            if len(calls) == 4:
                started.set()
            await release.wait()
            return {}, json.dumps(DOCUMENT | {"client_id": url}).encode()

        registry = ClientMetadata(fetch=fetch)
        async with anyio.create_task_group() as tasks:
            for i in range(4):
                tasks.start_soon(registry.resolve, URL + f"/{i}")
            await started.wait()
            assert await registry.resolve(URL + "/overflow") is None
            assert len(calls) == 4
            release.set()
        assert await registry.resolve(URL + "/after-release") is not None

    asyncio.run(scenario())


# Claude's published client document, fetched 2026-11-29. Claude lists an extra
# grant type we do not support; that must not block its authorization-code flow.
CLAUDE_URL = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CLAUDE_DOCUMENT = (
    '{"client_id":"https://claude.ai/oauth/mcp-oauth-client-metadata","client_name":"Claude",'
    '"client_uri":"https://claude.ai","redirect_uris":["https://claude.ai/api/mcp/auth_callback"],'
    '"grant_types":["authorization_code","refresh_token","urn:ietf:params:oauth:grant-type:jwt-bearer"],'
    '"response_types":["code"],"token_endpoint_auth_method":"none"}'
)


def test_claude_metadata_is_accepted_and_unsupported_grants_are_ignored():
    client = parse_document(CLAUDE_URL, CLAUDE_DOCUMENT.encode())
    assert client.client_name == "Claude"
    assert [str(u) for u in client.redirect_uris] == ["https://claude.ai/api/mcp/auth_callback"]
    assert client.grant_types == ["authorization_code", "refresh_token"]


@pytest.mark.parametrize(
    "grants",
    [["urn:ietf:params:oauth:grant-type:jwt-bearer"], ["refresh_token"], "authorization_code", [True]],
)
def test_metadata_without_a_usable_authorization_code_grant_is_rejected(grants):
    with pytest.raises(MetadataError):
        parse_document(URL, json.dumps(DOCUMENT | {"grant_types": grants}).encode())
