"""Bounded public-HTTPS client metadata; no credentials or auxiliary URL fetching."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from collections import OrderedDict
from urllib.parse import parse_qsl, unquote, urlsplit

import anyio
import httpcore
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyHttpUrl

from fpmeasure.oauth_grants import READ, WRITE, _url


class MetadataError(ValueError):
    """Unusable metadata, without leaking a fetched body or network details."""


def _public_ip(value):
    try:
        ip = ipaddress.ip_address(value)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError()
        if ip.version == 6 and (
            ip.ipv4_mapped
            or ip.sixtofour
            or ip.teredo
            or ip in ipaddress.ip_network("64:ff9b::/96")
            or ip in ipaddress.ip_network("64:ff9b:1::/48")
            or "%" in value
        ):
            raise ValueError()
        return ip
    except ValueError:
        raise MetadataError("Metadata requires a public network destination") from None


def validate_document_url(value):
    try:
        _url(value)
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or parsed.port not in (None, 443)
            or parsed.query
            or parsed.fragment
            or parsed.path in ("", "/")
            or parsed.hostname.endswith(".")
            or "." not in parsed.hostname
            or "\\" in value
            or str(AnyHttpUrl(value)) != value
        ):
            raise ValueError()
        # Encoded separators/dot segments are unnecessary in a stable client ID.
        decoded = value
        for _ in range(3):
            decoded = unquote(decoded)
            if any(part in (".", "..") for part in urlsplit(decoded).path.split("/")):
                raise ValueError()
        try:
            ipaddress.ip_address(parsed.hostname)
        except ValueError:
            pass
        else:
            _public_ip(parsed.hostname)
        return value
    except (ValueError, TypeError, AttributeError):
        raise MetadataError(
            "Use a canonical public HTTPS client document URL"
        ) from None


class PublicNetworkBackend(httpcore.AsyncNetworkBackend):
    """Resolve once, validate every address, and dial only a numeric approved IP.

    HTTPCore retains the original URL host for TLS/SNI/certificate verification.
    The backend seam is public HTTPCore API; no connection-pool internals change.
    """

    def __init__(self, *, resolver=anyio.getaddrinfo, backend=None):
        self.resolver = resolver
        self.backend = backend or httpcore.AnyIOBackend()

    async def connect_tcp(
        self, host, port, timeout=None, local_address=None, socket_options=None
    ):
        if port != 443:
            raise MetadataError("Metadata uses HTTPS on port 443")
        with anyio.fail_after(min(timeout or 3, 3)):
            results = await self.resolver(host, port, type=socket.SOCK_STREAM)
            addresses = {str(_public_ip(row[4][0])) for row in results}
            if not addresses or len(addresses) > 16:
                raise MetadataError("Unusable metadata DNS response")
            for address in sorted(addresses):
                try:
                    stream = await self.backend.connect_tcp(
                        address,
                        port,
                        timeout=timeout,
                        local_address=local_address,
                        socket_options=socket_options,
                    )
                except httpcore.ConnectError:
                    continue
                peer = stream.get_extra_info("server_addr")
                if (
                    not peer
                    or str(ipaddress.ip_address(peer[0])) != address
                    or peer[1] != port
                ):
                    await stream.aclose()
                    raise MetadataError("Unexpected metadata connection destination")
                return stream
        raise MetadataError("Metadata connection unavailable")


async def fetch_document(url, *, network_backend=None):
    validate_document_url(url)
    try:
        with anyio.fail_after(5):
            async with httpcore.AsyncConnectionPool(
                network_backend=network_backend or PublicNetworkBackend(),
                max_connections=1,
                max_keepalive_connections=0,
                retries=0,
            ) as pool:
                async with pool.stream(
                    "GET",
                    url,
                    headers={
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                        "User-Agent": "fpmeasure-client-metadata/1",
                    },
                    extensions={
                        "timeout": {
                            kind: 3.0 for kind in ("connect", "read", "write", "pool")
                        }
                    },
                ) as response:
                    headers = {}
                    for key, value in response.headers:
                        key = key.lower()
                        headers[key] = (
                            headers[key] + b", " + value if key in headers else value
                        )
                    if (
                        response.status != 200
                        or headers.get(b"content-type", b"")
                        .split(b";", 1)[0]
                        .strip()
                        .lower()
                        != b"application/json"
                        or headers.get(b"content-encoding", b"identity").lower()
                        != b"identity"
                        or int(headers.get(b"content-length", b"0")) > 65536
                    ):
                        raise MetadataError("Unusable metadata HTTP response")
                    body = bytearray()
                    async for chunk in response.aiter_stream():
                        if len(body) + len(chunk) > 65536:
                            raise MetadataError("Metadata document is too large")
                        body.extend(chunk)
                    return headers, bytes(body)
    except (
        httpcore.NetworkError,
        httpcore.ProtocolError,
        httpcore.TimeoutException,
        OSError,
        TimeoutError,
        ValueError,
    ):
        raise MetadataError("Client metadata is unavailable") from None


class MetadataClient(OAuthClientInformationFull):
    application_type: str = "web"

    def validate_redirect_uri(self, redirect_uri):
        if redirect_uri is not None and self.application_type == "native":
            supplied = urlsplit(str(redirect_uri))
            if supplied.scheme == "http" and supplied.hostname in (
                "127.0.0.1",
                "localhost",
                "::1",
            ):
                for registered in self.redirect_uris or []:
                    base = urlsplit(str(registered))
                    # RFC 8252 changes only the port, never host/path/query.
                    if (
                        (
                            base.scheme,
                            base.hostname,
                            base.path,
                            base.query,
                            base.fragment,
                        )
                        == (
                            supplied.scheme,
                            supplied.hostname,
                            supplied.path,
                            supplied.query,
                            supplied.fragment,
                        )
                        and not supplied.username
                        and not supplied.password
                    ):
                        return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def parse_document(url, body):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError()
        return data

    def invalid_constant(_):
        raise ValueError()

    try:
        validate_document_url(url)
        if len(body) > 65536:
            raise ValueError()
        raw = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=invalid_constant,
        )
        if (
            not isinstance(raw, dict)
            or raw.get("client_id") != url
            or "client_secret" in raw
        ):
            raise ValueError()
        name, redirects = raw.get("client_name"), raw.get("redirect_uris")
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 120
            or any(ord(c) < 32 for c in name)
            or not isinstance(redirects, list)
            or not 1 <= len(redirects) <= 10
        ):
            raise ValueError()
        for uri in redirects:
            _url(uri)
            if str(AnyHttpUrl(uri)) != uri or any(
                k in {"code", "state", "error", "iss"}
                for k, _ in parse_qsl(urlsplit(uri).query)
            ):
                raise ValueError()
        methods = raw.get(
            "token_endpoint_auth_methods_supported",
            [raw.get("token_endpoint_auth_method", "none")],
        )
        if (
            not isinstance(methods, list)
            or not all(isinstance(m, str) for m in methods)
            or "none" not in methods
        ):
            raise ValueError()
        declared = raw.get("grant_types", ["authorization_code", "refresh_token"])
        if (
            not isinstance(declared, list)
            or not all(isinstance(g, str) for g in declared)
            or "authorization_code" not in declared
        ):
            raise ValueError()
        # Clients may declare grants this server never issues (Claude lists the
        # JWT bearer grant). Keep only the supported ones instead of refusing.
        grants = [g for g in ("authorization_code", "refresh_token") if g in declared]
        if raw.get("response_types", ["code"]) != ["code"]:
            raise ValueError()
        application = raw.get("application_type", "web")
        if application not in ("native", "web"):
            raise ValueError()
        scope = raw.get("scope", f"{READ} {WRITE}")
        if not isinstance(scope, str) or scope not in (
            READ,
            f"{READ} {WRITE}",
            f"{WRITE} {READ}",
        ):
            raise ValueError()
        return MetadataClient(
            client_id=url,
            client_name=name,
            redirect_uris=redirects,
            scope=" ".join(sorted(scope.split())),
            grant_types=grants,
            token_endpoint_auth_method="none",
            application_type=application,
        )
    except (ValueError, TypeError, RecursionError):
        raise MetadataError("Invalid client metadata document") from None


class ClientMetadata:
    """Small process cache; stale entries never authorize after refresh failure."""

    def __init__(self, *, fetch=fetch_document, clock=time.monotonic):
        self.fetch, self.clock = fetch, clock
        self.cache = OrderedDict()
        self.limiter = anyio.CapacityLimiter(4)

    async def resolve(self, client_id):
        try:
            validate_document_url(client_id)
            cached = self.cache.get(client_id)
            if cached and cached[0] > self.clock():
                self.cache.move_to_end(client_id)
                return cached[1].model_copy(deep=True)
            self.cache.pop(client_id, None)
            self.limiter.acquire_nowait()
            try:
                headers, body = await self.fetch(client_id)
            finally:
                self.limiter.release()
            client = parse_document(client_id, body)
            control = headers.get(b"cache-control", b"").decode("ascii").lower()
            maximum = re.search(
                r"(?:^|,)\s*max-age\s*=\s*\"?(\d+)\"?\s*(?:,|$)", control
            )
            lifetime = min(300, int(maximum[1]) if maximum else 60)
            lifetime = max(0, lifetime - max(0, int(headers.get(b"age", b"0"))))
            if "no-store" in control or "no-cache" in control:
                lifetime = 0
            if lifetime:
                self.cache[client_id] = (self.clock() + lifetime, client)
                while len(self.cache) > 128:
                    self.cache.popitem(last=False)
            return client.model_copy(deep=True)
        except (MetadataError, ValueError, UnicodeError, anyio.WouldBlock):
            return None
