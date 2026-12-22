"""Read-only, bounded Google Play export download using explicit service credentials.

No ambient ADC, delegated subject, arbitrary endpoint, redirect, proxy, retry loop
or auxiliary metadata URL. The job boundary owns retry scheduling and permissions.
"""

from __future__ import annotations

import base64
import binascii
import json
import gzip
import io
import zlib
import os
import re
import stat
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import quote

import google_crc32c
import httpx
from google.auth.credentials import TokenState
from google.auth import impersonated_credentials
from google.auth.exceptions import GoogleAuthError, TransportError
from google.oauth2.service_account import Credentials

from fpmeasure.connectors.google_play import MAX_BYTES
from fpmeasure.connectors.google_play_sales import MAX_ARCHIVE
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import _selection, _timestamp

TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/devstorage.read_only"
MAX_METADATA = 65536


class DownloadError(ServiceError):
    def __init__(self, code, *, retryable=False):
        self.code = code
        self.retryable = retryable
        super().__init__(f"Google Play report download failed: {code}")


@dataclass(frozen=True)
class DownloadedReport:
    data: bytes | None = field(repr=False)  # None: the object is still the one the caller knows
    generation: str
    object_updated_at: str
    retrieved_at: int


def _json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError("Invalid JSON constant")

    try:
        result = json.loads(
            data, object_pairs_hook=pairs, parse_constant=invalid_constant
        )
        if not isinstance(result, dict):
            raise ValueError()
        return result
    except (ValueError, UnicodeError, RecursionError):
        raise DownloadError("invalid_response") from None


def _number(value, *, maximum, minimum=0):
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,19}", value):
        raise DownloadError("invalid_response")
    number = int(value)
    if not minimum <= number <= maximum:
        raise DownloadError("invalid_response")
    return number


def _status(status, *, token=False):
    if status == 200:
        return
    if status == 401 or (token and status == 400):
        raise DownloadError("authentication")
    if status == 403:
        raise DownloadError("permission_denied")
    if status == 404:
        raise DownloadError("report_not_ready", retryable=True)
    if status == 412:
        raise DownloadError("source_changed", retryable=True)
    if status in (408, 429) or 500 <= status <= 599:
        raise DownloadError("provider_unavailable", retryable=True)
    raise DownloadError("invalid_response")


class _AuthRequest:
    """google-auth's public Request protocol over our bounded HTTPX transport."""

    def __init__(self, fetcher, client, deadline):
        self.fetcher, self.client, self.deadline = fetcher, client, deadline
        self.error = None

    def __call__(
        self, url, method="GET", body=None, headers=None, timeout=None, **kwargs
    ):
        try:
            if url == getattr(self.fetcher, "_iam_endpoint", None):
                return self._impersonate(url, method, body, headers, kwargs)
            if url != TOKEN_URI or method != "POST" or kwargs:
                raise DownloadError("configuration")
            data, _ = self.fetcher._request(
                self.client,
                method,
                url,
                deadline=self.deadline,
                maximum=MAX_METADATA,
                token=True,
                content=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            response = _json(data)
            token = response.get("access_token")
            expiry = response.get("expires_in")
            if (
                not isinstance(token, str)
                or not re.fullmatch(r"[!-~]{1,4096}", token)
                or type(expiry) is not int
                or not 1 <= expiry <= 86400
                or str(response.get("token_type", "")).lower() != "bearer"
            ):
                raise DownloadError("invalid_response")
            # SDK receives only needed success fields, never provider error text.
            safe = {
                key: response[key]
                for key in ("access_token", "expires_in", "token_type")
            }
            return SimpleNamespace(
                status=200, headers={}, data=json.dumps(safe).encode()
            )
        except DownloadError as error:
            self.error = error
            # Raising stops SDK-internal backoff; the durable job will own retries.
            raise TransportError("Google token request failed") from None

    def _impersonate(self, url, method, body, headers, kwargs):
        if method != "POST" or kwargs or _json(body) != {
            "delegates": None, "scope": [self.fetcher.scope], "lifetime": "3600s"
        }:
            raise DownloadError("configuration")
        authorization = (headers or {}).get("authorization")
        if not isinstance(authorization, str) or not re.fullmatch(r"Bearer [!-~]{1,4096}", authorization):
            raise DownloadError("configuration")
        data, _ = self.fetcher._request(
            self.client, "POST", url, deadline=self.deadline,
            maximum=MAX_METADATA, token=True, content=body,
            headers={"Content-Type": "application/json", "Authorization": authorization},
        )
        result = _json(data)
        token, expiry = result.get("accessToken"), result.get("expireTime")
        try:
            expires = datetime.strptime(expiry, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
            if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,4096}", token) or not 0 < expires - self.fetcher.clock() <= 3600:
                raise ValueError()
        except (ValueError, TypeError):
            raise DownloadError("invalid_response") from None
        return SimpleNamespace(status=200, headers={}, data=json.dumps({"accessToken":token,"expireTime":expiry}).encode())


class GooglePlayDownloader:
    scope = SCOPE  # the only permission a reader of this kind ever requests

    @classmethod
    def for_managed_reader(cls, operator_info, *, operator_project, target_email, **kwargs):
        """Trusted server composition only; callers must authorize the exact reader binding.

        No ambient credentials or customer-controlled impersonation target. The
        operator bootstrap must have narrow IAM authority on the selected reader.
        This constructor does not provision identities or grant Play access.
        """
        if (not isinstance(operator_project, str)
            or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", operator_project)
            or not isinstance(target_email, str)
            or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@" + re.escape(operator_project) + r"\.iam\.gserviceaccount\.com", target_email)
            or not isinstance(operator_info, dict)
            or not str(operator_info.get("client_email", "")).endswith("@" + operator_project + ".iam.gserviceaccount.com")
            or target_email == operator_info.get("client_email")):
            raise DownloadError("configuration")
        obj = cls(operator_info, **kwargs)
        obj._iam_endpoint = f"https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{target_email}:generateAccessToken"
        obj.credentials = impersonated_credentials.Credentials(
            source_credentials=obj.credentials,
            target_principal=target_email, target_scopes=[cls.scope], lifetime=3600,
        )
        return obj

    def __init__(
        self, info, *, transport=None, clock=time.time, monotonic=time.monotonic
    ):
        self.clock, self.monotonic = clock, monotonic
        self.transport = transport
        self.lock = threading.Lock()
        self.credentials = self._open(info)

    def _open(self, info):
        """The signer of a service account; everything else is refused."""
        try:
            if (
                not isinstance(info, dict)
                or info.get("type") != "service_account"
                or info.get("token_uri") != TOKEN_URI
                or info.get("universe_domain", "googleapis.com") != "googleapis.com"
                or not isinstance(info.get("client_email"), str)
                or not re.fullmatch(
                    r"[a-zA-Z0-9._-]+@[a-zA-Z0-9-]+\.iam\.gserviceaccount\.com",
                    info["client_email"],
                )
                or not isinstance(info.get("private_key"), str)
                or not 1 <= len(info["private_key"]) <= 16384
            ):
                raise ValueError()
            # Ignore auxiliary URLs, trust boundary, claims and delegation options.
            safe = {
                key: info[key] for key in ("client_email", "private_key", "token_uri")
            }
            if isinstance(info.get("private_key_id"), str):
                safe["private_key_id"] = info["private_key_id"]
            credentials = Credentials.from_service_account_info(
                safe,
                scopes=[self.scope],
                always_use_jwt_access=False,
            )
            credentials.sign_bytes(b"fpmeasure credential validation")
            return credentials
        except (ValueError, TypeError, GoogleAuthError):
            raise DownloadError("configuration") from None

    @classmethod
    def from_file(cls, path, **kwargs):
        """Operator-supplied regular private file; not a customer path parameter."""
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_mode & 0o077
                    or info.st_uid != os.getuid()
                    or info.st_size > MAX_METADATA
                ):
                    raise ValueError()
                data = stream.read(MAX_METADATA + 1)
                if len(data) > MAX_METADATA:
                    raise ValueError()
                return cls(_json(data), **kwargs)
        except (OSError, ValueError):
            raise DownloadError("configuration") from None

    def _check(self, response, token):
        _status(response.status_code, token=token)

    def _remaining(self, deadline):
        remaining = deadline - self.monotonic()
        if remaining <= 0:
            raise DownloadError("timeout", retryable=True)
        return min(5, remaining)

    def _request(
        self,
        client,
        method,
        url,
        *,
        deadline,
        maximum,
        headers=None,
        token=False,
        expected_encoding="identity",
        **kwargs,
    ):
        timeout = self._remaining(deadline)
        client.cookies.clear()
        try:
            with client.stream(
                method,
                url,
                headers={"Accept-Encoding": "identity"} | (headers or {}),
                timeout=timeout,
                **kwargs,
            ) as response:
                self._check(response, token)
                if (
                    response.headers.get("content-encoding", "identity").lower()
                    not in {"identity", expected_encoding}
                    or "content-range" in response.headers
                ):
                    raise DownloadError("invalid_response")
                size = response.headers.get("content-length")
                expected = _number(size, maximum=maximum) if size is not None else None
                chunks, length = [], 0
                for chunk in response.iter_raw():
                    self._remaining(deadline)
                    length += len(chunk)
                    if length > maximum:
                        raise DownloadError("invalid_response")
                    chunks.append(chunk)
                self._remaining(deadline)
                if expected is not None and length != expected:
                    raise DownloadError("invalid_response")
                return b"".join(chunks), response.headers
        except httpx.TimeoutException:
            raise DownloadError("timeout", retryable=True) from None
        except httpx.HTTPError:
            raise DownloadError("network", retryable=True) from None

    def fetch(self, *, bucket, package_name, month, breakdown):
        try:
            _selection(month, breakdown)
            if (
                not isinstance(package_name, str)
                or len(package_name) > 255
                or not re.fullmatch(
                    r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", package_name
                )
            ):
                raise ValueError()
        except ValueError:
            raise DownloadError("configuration") from None
        return self._object(
            bucket,
            f"stats/store_performance/store_performance_{package_name}_"
            f"{month.replace('-', '')}_{breakdown}.csv",
        )

    def fetch_sales(self, *, bucket, month, known_generation=None):
        """The account's estimated sales of one month. `data` is None while the known archive is still current."""
        try:
            _selection(month, "country")
        except ValueError:
            raise DownloadError("configuration") from None
        return self._object(bucket, f"sales/salesreport_{month.replace('-', '')}.zip", known_generation, MAX_ARCHIVE)

    def _object(self, bucket, name, known_generation=None, maximum=None):
        if not isinstance(bucket, str) or not re.fullmatch(
            r"pubsite_prod_(?:rev_)?[0-9]{1,40}", bucket
        ):
            raise DownloadError("configuration")
        if not self.lock.acquire(blocking=False):
            raise DownloadError("busy", retryable=True)
        try:
            return self._fetch(bucket, name, known_generation, maximum or MAX_BYTES)
        except DownloadError as error:
            if error.code in ("authentication", "permission_denied"):
                self.credentials.token = None
            raise
        finally:
            self.lock.release()

    def _fetch(self, bucket, name, known_generation, maximum):
        deadline = self.monotonic() + 60
        url = f"https://storage.googleapis.com/storage/v1/b/{bucket}/o/" + quote(
            name, safe=""
        )
        with httpx.Client(
            transport=self.transport, trust_env=False, follow_redirects=False, timeout=5
        ) as client:
            auth = _AuthRequest(self, client, deadline)
            if self.credentials.token_state is not TokenState.FRESH:
                try:
                    self.credentials.refresh(auth)
                except GoogleAuthError:
                    raise auth.error or DownloadError("authentication") from None
            headers = {"Authorization": "Bearer " + self.credentials.token}
            data, _ = self._request(
                client,
                "GET",
                url,
                deadline=deadline,
                maximum=MAX_METADATA,
                headers=headers,
                params={
                    "fields": (
                        "bucket,name,generation,size,updated,crc32c,contentEncoding"
                    )
                },
            )
            meta = _json(data)
            if (
                meta.get("bucket") != bucket
                or meta.get("name") != name
                or meta.get("contentEncoding", "identity") not in {"identity", "gzip"}
            ):
                raise DownloadError("invalid_response")
            generation = meta.get("generation")
            _number(generation, maximum=2**63 - 1, minimum=1)
            size = _number(meta.get("size"), maximum=maximum, minimum=1)
            try:
                updated = _timestamp(meta.get("updated"))
                crc = meta.get("crc32c")
                expected = base64.b64decode(crc, validate=True)
                if len(expected) != 4 or base64.b64encode(expected).decode() != crc:
                    raise ValueError()
            except (ValueError, TypeError, binascii.Error):
                raise DownloadError("invalid_response") from None
            if generation == known_generation:
                return DownloadedReport(None, generation, updated, int(self.clock()))
            encoding = meta.get("contentEncoding", "identity")
            data, response_headers = self._request(
                client,
                "GET",
                url,
                deadline=deadline,
                maximum=size,
                headers=headers | {"Accept-Encoding": encoding},
                expected_encoding=encoding,
                params={"alt": "media", "ifGenerationMatch": generation},
            )
            if (
                len(data) != size
                or response_headers.get("x-goog-generation", generation) != generation
            ):
                raise DownloadError("invalid_response")
            if google_crc32c.value(data).to_bytes(4, "big") != expected:
                raise DownloadError("integrity")
            if encoding == "gzip":
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                        data = stream.read(maximum + 1)
                    if not data or len(data) > maximum:
                        raise ValueError()
                except (OSError, EOFError, ValueError, zlib.error):
                    raise DownloadError("invalid_response") from None
            return DownloadedReport(data, generation, updated, int(self.clock()))

    def sync_month(self, reports, workspace, product_id, source_id, month, breakdown):
        context = reports._fetch_context(
            workspace, product_id, source_id, month, breakdown
        )
        result = self.fetch(
            bucket=context["bucket"],
            package_name=context["package_name"],
            month=month,
            breakdown=breakdown,
        )
        return reports.replace_google_play(
            workspace,
            product_id,
            source_id,
            month,
            breakdown,
            data=result.data,
            generation=result.generation,
            object_updated_at=result.object_updated_at,
            retrieved_at=result.retrieved_at,
            expected_revision=context["revision"],
            expected_binding_revision=context["binding_revision"],
        )
