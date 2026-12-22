"""Read-only Apple Analytics discovery and complete, bounded instance downloads.

No credential persistence or runtime activation. Every operation establishes the
app -> request -> report -> instance relationship using fixed Apple API paths.
Signed storage URLs exist only in memory and never receive an API bearer token.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import time
import uuid
import zlib
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from urllib.parse import parse_qsl, urlencode, urlsplit

import anyio
import httpcore
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from joserfc import jwt
from joserfc.jwk import ECKey

from fpmeasure.cimd import PublicNetworkBackend, _public_ip
from fpmeasure.connectors.app_store import (
    MAX_BYTES,
    MAX_INSTANCE_BYTES,
    MAX_SEGMENTS,
    DownloadInstance,
    _date,
    _identifier,
    parse_download_instance,
)

BASE = "https://api.appstoreconnect.apple.com"
MAX_API_BYTES = 512 * 1024
MAX_COMPRESSED_BYTES = 16 * 1024 * 1024
MAX_PAGES = 16
MAX_ITEMS = 1000
PAGE_SIZE = 200
MAX_OPERATION_SECONDS = 60
# Apple's live API uses "App Downloads ..." in category COMMERCE (seen
# 2026-11-29); earlier documentation used "App Store Downloads ..." in
# APP_STORE_COMMERCE. Accept both pairs, nothing else.
REPORT_NAMES = {
    "App Store Downloads Standard": "standard",
    "App Store Downloads Detailed": "detailed",
    "App Downloads Standard": "standard",
    "App Downloads Detailed": "detailed",
}
REPORT_CATEGORIES = frozenset({"APP_STORE_COMMERCE", "COMMERCE"})

# HTTPCore debug traces include response headers (including signed Location
# URLs). Suppress those records only in this async operation's context; do not
# globally disable other clients' debugging or change transport internals.
_PRIVATE_HTTP = ContextVar("fpmeasure_apple_private_http", default=False)


class _PrivateTransportFilter(logging.Filter):
    def filter(self, record):
        return not _PRIVATE_HTTP.get()


for _logger_name in ("httpcore.connection", "httpcore.http11", "httpcore.http2"):
    logging.getLogger(_logger_name).addFilter(_PrivateTransportFilter())


class AppleDownloadError(ValueError):
    """Safe failure for future jobs; never includes provider bodies or URLs."""

    def __init__(self, code="invalid_report", *, retryable=False):
        self.code, self.retryable = code, retryable
        super().__init__(f"Apple report request failed ({code})")


@dataclass(frozen=True)
class DownloadedInstance:
    report: DownloadInstance
    retrieved_at: int
    segments: dict[str, bytes] = field(repr=False)


def _json(body):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError()
            result[key] = value
        return result

    def constant(value):
        raise ValueError()

    result = json.loads(body, object_pairs_hook=pairs, parse_constant=constant)
    if not isinstance(result, dict):
        raise ValueError()
    return result


def _status(status):
    if status == 200:
        return
    code = {401: "authentication", 403: "permission", 404: "not_ready"}.get(
        status, "http_response"
    )
    raise AppleDownloadError(
        code, retryable=status in (404, 408, 429) or 500 <= status <= 599
    )


def _storage_url(value):
    if (
        not isinstance(value, str)
        or len(value) > 16384
        or any(ord(c) <= 32 or ord(c) > 126 for c in value)
        or "\\" in value
    ):
        raise ValueError()
    parsed = urlsplit(value)
    host = parsed.hostname
    if (
        parsed.scheme != "https"
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or not host
        or host.endswith(".")
        or "." not in host
        or not parsed.path.startswith("/")
        or parsed.path == "/"
    ):
        raise ValueError()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[a-z0-9]+(?:[a-z0-9.-]*[a-z0-9])?", host):
            raise ValueError() from None
    else:
        _public_ip(host)
    return value


def _decode_segment(body):
    inflater = zlib.decompressobj(wbits=31)
    data = inflater.decompress(body, MAX_BYTES + 1)
    if (
        len(data) > MAX_BYTES
        or inflater.unconsumed_tail
        or not inflater.eof
        or inflater.unused_data
    ):
        raise ValueError()
    return data


@asynccontextmanager
async def _operation():
    private_context = _PRIVATE_HTTP.set(True)
    try:
        with anyio.fail_after(MAX_OPERATION_SECONDS):
            yield
    except AppleDownloadError:
        raise
    except (
        httpcore.NetworkError,
        httpcore.ProtocolError,
        httpcore.TimeoutException,
        OSError,
        TimeoutError,
    ):
        raise AppleDownloadError("transport", retryable=True) from None
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        zlib.error,
    ):
        raise AppleDownloadError() from None
    finally:
        _PRIVATE_HTTP.reset(private_context)


class AppleDownloader:
    """Team API key only; no Admin operations, proxies, redirects or cookies.

    network_backend is a trusted test seam. Production defaults resolve and pin
    only public addresses with TLS hostname verification for API and storage.
    """

    def __init__(
        self, *, issuer_id, key_id, private_key, network_backend=None, clock=time.time
    ):
        try:
            if (
                str(uuid.UUID(issuer_id)) != issuer_id
                or not isinstance(key_id, str)
                or not re.fullmatch(r"[A-Z0-9]{10}", key_id)
                or not isinstance(private_key, bytes)
                or len(private_key) > 16384
            ):
                raise ValueError()
            parsed = serialization.load_pem_private_key(private_key, password=None)
            if not isinstance(parsed, ec.EllipticCurvePrivateKey) or not isinstance(
                parsed.curve, ec.SECP256R1
            ):
                raise ValueError()
            self._key = ECKey.import_key(parsed)
        except (ValueError, TypeError, AttributeError):
            raise AppleDownloadError("credential_configuration") from None
        self._issuer, self._key_id = issuer_id, key_id
        self._backend, self._clock = network_backend, clock

    def _token(self, target):
        now = int(self._clock())
        return jwt.encode(
            dict(alg="ES256", kid=self._key_id, typ="JWT"),
            dict(
                iss=self._issuer,
                iat=now,
                exp=now + 120,
                aud="appstoreconnect-v1",
                scope=["GET " + target],
            ),
            self._key,
            algorithms=["ES256"],
        )

    async def _get(self, url, *, api=False, max_bytes=MAX_API_BYTES):
        headers = {
            "Accept-Encoding": "identity",
            "User-Agent": "fpmeasure-apple-reports/1",
        }
        if api:
            if not url.startswith(BASE + "/v1/"):
                raise ValueError()
            headers.update(
                {
                    "Accept": "application/json",
                    "Authorization": "Bearer " + self._token(url[len(BASE) :]),
                }
            )
        else:
            _storage_url(url)
            headers["Accept"] = "application/octet-stream"
        async with httpcore.AsyncConnectionPool(
            network_backend=self._backend or PublicNetworkBackend(),
            max_connections=1,
            max_keepalive_connections=0,
            retries=0,
        ) as pool:
            async with pool.stream(
                "GET",
                url,
                headers=headers,
                extensions={
                    "timeout": {
                        kind: 5.0 for kind in ("connect", "read", "write", "pool")
                    }
                },
            ) as response:
                if not api and response.status in (403, 404):
                    raise AppleDownloadError("segment_unavailable", retryable=True)
                _status(response.status)
                values = {}
                for key, value in response.headers:
                    key = key.lower()
                    values[key] = (
                        values[key] + b", " + value if key in values else value
                    )
                length = values.get(b"content-length")
                if (
                    values.get(b"content-encoding", b"identity").lower() != b"identity"
                    or (
                        length is not None
                        and (not length.isdigit() or int(length) > max_bytes)
                    )
                    or (
                        api
                        and values.get(b"content-type", b"")
                        .split(b";", 1)[0]
                        .strip()
                        .lower()
                        != b"application/json"
                    )
                ):
                    raise ValueError()
                body = bytearray()
                async for chunk in response.aiter_stream():
                    if len(body) + len(chunk) > max_bytes:
                        raise ValueError()
                    body.extend(chunk)
                if length is not None and len(body) != int(length):
                    raise ValueError()
                return bytes(body)

    async def _pages(self, path, kind, *, filters=None, max_items=MAX_ITEMS):
        query = {"limit": str(PAGE_SIZE)} | (filters or {})
        url = BASE + path + "?" + urlencode(query)
        seen_urls, identities, results = set(), set(), []
        expected_total = None
        for _ in range(MAX_PAGES):
            if url in seen_urls:
                raise ValueError()
            seen_urls.add(url)
            document = _json(await self._get(url, api=True))
            rows = document.get("data")
            links = document.get("links")
            if (
                not isinstance(rows, list)
                or len(rows) > PAGE_SIZE
                or not isinstance(links, dict)
            ):
                raise ValueError()
            if "meta" in document:
                total = document["meta"]["paging"]["total"]
                if (
                    type(total) is not int
                    or total < 0
                    or total > max_items
                    or (expected_total is not None and total != expected_total)
                ):
                    raise ValueError()
                expected_total = total
            for resource in rows:
                if (
                    not isinstance(resource, dict)
                    or resource.get("type") != kind
                    or not isinstance(resource.get("attributes"), dict)
                ):
                    raise ValueError()
                identity = resource.get("id")
                _identifier(identity)
                if identity in identities:
                    raise ValueError()
                identities.add(identity)
                results.append(resource)
                if len(results) > max_items:
                    raise ValueError()
            if expected_total is not None and len(results) > expected_total:
                raise ValueError()
            following = links.get("next")
            if following is None:
                if expected_total is not None and len(results) != expected_total:
                    raise ValueError()
                return results
            if (
                not rows
                or not isinstance(following, str)
                or len(following) > 8192
                or any(ord(c) <= 32 or ord(c) > 126 for c in following)
            ):
                raise ValueError()
            parsed = urlsplit(following)
            pairs = parse_qsl(
                parsed.query,
                keep_blank_values=True,
                strict_parsing=True,
                max_num_fields=8,
            )
            params = dict(pairs)
            if (
                parsed.scheme != "https"
                or parsed.netloc != "api.appstoreconnect.apple.com"
                or parsed.path != path
                or parsed.fragment
                or len(pairs) != len(params)
                or set(params) != set(query) | {"cursor"}
                or any(params.get(k) != v for k, v in query.items())
                or not params["cursor"]
                or len(params["cursor"]) > 4096
            ):
                raise ValueError()
            url = BASE + path + "?" + urlencode(query | {"cursor": params["cursor"]})
        raise AppleDownloadError("pagination_limit")

    def _selection(
        self,
        app_id,
        request_id=None,
        report_id=None,
        instance_id=None,
        *,
        variant="standard",
        granularity="DAILY",
    ):
        if not isinstance(app_id, str) or not re.fullmatch(r"[1-9][0-9]{4,19}", app_id):
            raise ValueError()
        for value in (request_id, report_id, instance_id):
            if value is not None:
                _identifier(value)
        if (
            variant not in REPORT_NAMES.values()
            or granularity not in ("DAILY", "WEEKLY", "MONTHLY")
            or (variant == "standard" and granularity != "DAILY")
        ):
            raise ValueError()

    async def _requests(self, app_id):
        resources = await self._pages(
            f"/v1/apps/{app_id}/analyticsReportRequests", "analyticsReportRequests"
        )
        results = []
        for resource in resources:
            attrs = resource["attributes"]
            if (
                attrs.get("accessType") not in ("ONGOING", "ONE_TIME_SNAPSHOT")
                or type(attrs.get("stoppedDueToInactivity")) is not bool
            ):
                raise ValueError()
            results.append(
                dict(
                    request_id=resource["id"],
                    access_type=attrs["accessType"],
                    stopped=attrs["stoppedDueToInactivity"],
                )
            )
        return results

    async def list_requests(self, app_id):
        async with _operation():
            self._selection(app_id)
            return await self._requests(app_id)

    async def _reports(self, app_id, request_id):
        requests = await self._requests(app_id)
        if not any(
            r["request_id"] == request_id and not r["stopped"] for r in requests
        ):
            raise AppleDownloadError("request_unavailable")
        resources = await self._pages(
            f"/v1/analyticsReportRequests/{request_id}/reports", "analyticsReports"
        )
        return [
            dict(report_id=r["id"], variant=REPORT_NAMES[r["attributes"]["name"]])
            for r in resources
            if r["attributes"].get("name") in REPORT_NAMES
            and r["attributes"].get("category") in REPORT_CATEGORIES
        ]

    async def list_reports(self, app_id, request_id):
        async with _operation():
            self._selection(app_id, request_id)
            return await self._reports(app_id, request_id)

    async def _instances(self, app_id, request_id, report_id, variant, granularity):
        reports = await self._reports(app_id, request_id)
        if not any(
            r["report_id"] == report_id and r["variant"] == variant for r in reports
        ):
            raise AppleDownloadError("report_unavailable")
        resources = await self._pages(
            f"/v1/analyticsReports/{report_id}/instances",
            "analyticsReportInstances",
            filters={"filter[granularity]": granularity},
        )
        results = []
        for resource in resources:
            attrs = resource["attributes"]
            _date(attrs.get("processingDate"))
            if attrs.get("granularity") != granularity:
                raise ValueError()
            results.append(
                dict(
                    instance_id=resource["id"],
                    processing_date=attrs["processingDate"],
                    granularity=granularity,
                )
            )
        return results

    async def list_instances(
        self, app_id, request_id, report_id, *, variant="standard", granularity="DAILY"
    ):
        async with _operation():
            self._selection(
                app_id, request_id, report_id, variant=variant, granularity=granularity
            )
            return await self._instances(
                app_id, request_id, report_id, variant, granularity
            )

    async def fetch_report_segments(self, *, app_id, request_id, names, granularity, skip, limit):
        """New instances of one named report under this app's request, oldest first.

        Returns decoded segment bytes per instance; parsing is the caller's job.
        A report the request does not include gives an empty list.
        """
        self._selection(app_id, request_id, variant="detailed", granularity=granularity)
        if (
            not isinstance(names, (set, frozenset))
            or not 1 <= len(names) <= 4
            or any(not isinstance(n, str) or not 1 <= len(n) <= 120 for n in names)
            or type(limit) is not int
            or not 1 <= limit <= 50
        ):
            raise ValueError()
        async with _operation():
            requests = await self._requests(app_id)
            if not any(r["request_id"] == request_id and not r["stopped"] for r in requests):
                raise AppleDownloadError("request_unavailable")
            reports = [
                r for r in await self._pages(
                    f"/v1/analyticsReportRequests/{request_id}/reports", "analyticsReports"
                )
                if r["attributes"].get("name") in names
            ]
            if not reports:
                return []
            if len(reports) != 1:
                raise ValueError()
            resources = await self._pages(
                f"/v1/analyticsReports/{reports[0]['id']}/instances",
                "analyticsReportInstances",
                filters={"filter[granularity]": granularity},
            )
            pending = []
            for resource in resources:
                attrs = resource["attributes"]
                _date(attrs.get("processingDate"))
                if attrs.get("granularity") != granularity:
                    raise ValueError()
                if resource["id"] not in skip:
                    pending.append((attrs["processingDate"], resource["id"]))
        results = []
        for processing_date, instance_id in sorted(pending)[:limit]:
            async with _operation():
                segments = await self._pages(
                    f"/v1/analyticsReportInstances/{instance_id}/segments",
                    "analyticsReportSegments",
                    max_items=MAX_SEGMENTS,
                )
                if not segments:
                    continue  # not ready yet; it is listed again on the next pass
                decoded, total = [], 0
                for resource in sorted(segments, key=lambda r: r["id"]):
                    attrs = resource["attributes"]
                    _storage_url(attrs.get("url"))
                    size, checksum = attrs.get("sizeInBytes"), attrs.get("checksum")
                    if (
                        type(size) is not int
                        or not 0 < size <= MAX_COMPRESSED_BYTES
                        or not isinstance(checksum, str)
                        or not re.fullmatch(r"[a-fA-F0-9]{32}", checksum)
                    ):
                        raise ValueError()
                    body = await self._get(attrs["url"], max_bytes=size)
                    if (
                        len(body) != size
                        or hashlib.md5(body, usedforsecurity=False).hexdigest() != checksum.lower()
                    ):
                        raise AppleDownloadError("integrity")
                    data = _decode_segment(body)
                    total += len(data)
                    if total > MAX_INSTANCE_BYTES:
                        raise ValueError()
                    decoded.append(data)
            results.append(
                dict(instance_id=instance_id, processing_date=processing_date, segments=decoded)
            )
        return results

    async def fetch(
        self,
        *,
        app_id,
        request_id,
        report_id,
        instance_id,
        variant="standard",
        granularity="DAILY",
    ):
        async with _operation():
            self._selection(
                app_id,
                request_id,
                report_id,
                instance_id,
                variant=variant,
                granularity=granularity,
            )
            instances = await self._instances(
                app_id, request_id, report_id, variant, granularity
            )
            selected = next(
                (i for i in instances if i["instance_id"] == instance_id), None
            )
            if selected is None:
                raise AppleDownloadError("instance_unavailable", retryable=True)
            resources = await self._pages(
                f"/v1/analyticsReportInstances/{instance_id}/segments",
                "analyticsReportSegments",
                max_items=MAX_SEGMENTS,
            )
            if not resources:
                raise AppleDownloadError("segments_unavailable", retryable=True)
            encoded_total = 0
            for resource in resources:
                attrs = resource["attributes"]
                _storage_url(attrs.get("url"))
                size, checksum = attrs.get("sizeInBytes"), attrs.get("checksum")
                if (
                    type(size) is not int
                    or not 0 < size <= MAX_COMPRESSED_BYTES
                    or not isinstance(checksum, str)
                    or not re.fullmatch(r"[a-fA-F0-9]{32}", checksum)
                ):
                    raise ValueError()
                encoded_total += size
            if encoded_total > MAX_INSTANCE_BYTES:
                raise ValueError()
            segments, decoded_total = {}, 0
            for resource in resources:
                attrs = resource["attributes"]
                body = await self._get(attrs["url"], max_bytes=attrs["sizeInBytes"])
                if (
                    len(body) != attrs["sizeInBytes"]
                    or hashlib.md5(body, usedforsecurity=False).hexdigest()
                    != attrs["checksum"].lower()
                ):
                    raise AppleDownloadError("integrity")
                data = _decode_segment(body)
                decoded_total += len(data)
                if decoded_total > MAX_INSTANCE_BYTES:
                    raise ValueError()
                segments[resource["id"]] = data
            report = await anyio.to_thread.run_sync(
                partial(
                    parse_download_instance,
                    segments,
                    app_id=app_id,
                    instance_id=instance_id,
                    expected_segment_ids=[r["id"] for r in resources],
                    processing_date=selected["processing_date"],
                    variant=variant,
                    granularity=granularity,
                ),
                abandon_on_cancel=True,
            )
            return DownloadedInstance(report, int(self._clock()), segments)
