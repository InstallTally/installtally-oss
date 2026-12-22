"""Real Google signing/checksum libraries over synthetic HTTP and credentials."""

import base64
import json
import os
import subprocess
import sys
from urllib.parse import parse_qs

import google_crc32c
import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from fpmeasure.connectors.google_play_download import (
    DownloadError,
    GooglePlayDownloader,
)
from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs
from fpmeasure.sync_worker import prepare, run_batch

TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/devstorage.read_only"
BUCKET = "pubsite_prod_rev_1234567890"
PACKAGE = "com.example.orbit"
NAME = "stats/store_performance/store_performance_com.example.orbit_202610_country.csv"
DATA = (
    "Date,Package name,Country,Store listing acquisitions,"
    "Store listing visitors,Store listing conversion rate\n"
    "2026-10-01,com.example.orbit,UK,12,120,0.1\n"
).encode("utf-16")


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def info(key):
    return {
        "type": "service_account",
        "project_id": "fixture-project",
        "private_key_id": "fixture-key-id",
        "private_key": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
        "client_email": "reports@fixture-project.iam.gserviceaccount.com",
        "token_uri": TOKEN_URI,
        "universe_domain": "googleapis.com",
        "client_x509_cert_url": "https://never-fetch.example.test/cert",
    }


def response(status, *, content=None, json_body=None, headers=None):
    data = json.dumps(json_body).encode() if json_body is not None else content
    return httpx.Response(
        status,
        stream=httpx.ByteStream(data),
        headers={"content-length": str(len(data))} | (headers or {}),
    )


class Provider:
    def __init__(self, key):
        self.key = key
        self.requests = []
        self.claims = []
        self.data = DATA
        self.token_status = self.metadata_status = self.media_status = 200
        self.token_json = {
            "access_token": "fixture-token-private",
            "token_type": "Bearer",
            "expires_in": 3600,
        }
        self.token_headers = {}
        self.metadata_changes = {}
        self.metadata_headers = {}
        self.media_headers = {}
        self.metadata_bytes = None
        self.media_hook = None

    def handle(self, request):
        self.requests.append(request)
        assert request.headers["accept-encoding"] == "identity"
        assert "cookie" not in request.headers
        assert "x-goog-user-project" not in request.headers
        if str(request.url) == TOKEN_URI:
            assert request.method == "POST"
            form = parse_qs(request.content.decode())
            assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
            signed = form["assertion"][0]
            header, payload, signature = signed.split(".")
            self.key.public_key().verify(
                base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)),
                f"{header}.{payload}".encode(),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            claims = json.loads(
                base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
            )
            assert claims["scope"] == SCOPE
            assert claims["aud"] == TOKEN_URI
            assert "sub" not in claims
            self.claims.append(claims)
            return response(
                self.token_status, json_body=self.token_json, headers=self.token_headers
            )
        assert request.url.host == "storage.googleapis.com"
        assert request.method == "GET"
        assert request.headers["authorization"] == "Bearer fixture-token-private"
        assert request.url.path == f"/storage/v1/b/{BUCKET}/o/{NAME}"
        if request.url.params.get("alt") == "media":
            assert request.url.params["ifGenerationMatch"] == "987"
            assert (
                "generation" not in request.url.params
            )  # latest, conditional on observed version
            if self.media_hook:
                self.media_hook()
            return response(
                self.media_status,
                content=self.data,
                headers={"x-goog-generation": "987"} | self.media_headers,
            )
        assert request.url.params.get("fields")
        metadata = (
            dict(
                bucket=BUCKET,
                name=NAME,
                generation="987",
                size=str(len(DATA)),
                updated="2026-11-01T10:20:30.123456789Z",
                crc32c=base64.b64encode(
                    google_crc32c.value(DATA).to_bytes(4, "big")
                ).decode(),
                mediaLink="https://never-fetch.example.test/data",
            )
            | self.metadata_changes
        )
        if self.metadata_bytes is not None:
            return response(
                self.metadata_status,
                content=self.metadata_bytes,
                headers=self.metadata_headers,
            )
        return response(
            self.metadata_status, json_body=metadata, headers=self.metadata_headers
        )


@pytest.fixture
def provider(key):
    return Provider(key)


def downloader(info, provider, **kwargs):
    return GooglePlayDownloader(
        info, transport=httpx.MockTransport(provider.handle), **kwargs
    )


def fetch(client, **changes):
    return client.fetch(
        **(
            dict(
                bucket=BUCKET,
                package_name=PACKAGE,
                month="2026-10",
                breakdown="country",
            )
            | changes
        )
    )


def test_signed_readonly_grant_and_verified_fixed_host_download(
    info, provider, monkeypatch
):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/must-not-be-read.json")
    client = downloader(info, provider)
    result = fetch(client)
    assert result.data == DATA
    assert result.generation == "987"
    assert result.object_updated_at == "2026-11-01T10:20:30.123456789Z"
    assert type(result.retrieved_at) is int
    assert "com.example.orbit" not in repr(result)
    assert len(provider.requests) == 3
    fetch(client)
    assert len(provider.claims) == 1  # in-memory access token reused
    assert len(provider.requests) == 5


@pytest.mark.parametrize(
    "changes",
    [
        {"token_uri": "https://attacker.test/token"},
        {"token_uri": TOKEN_URI + "?x=1"},
        {"universe_domain": "attacker.test"},
        {"type": "authorized_user"},
        {"client_email": "bad\r\nemail"},
        {"private_key": "not-a-key"},
    ],
)
def test_untrusted_credential_configuration_is_rejected_before_network(
    info, provider, changes
):
    with pytest.raises(DownloadError) as caught:
        downloader(info | changes, provider)
    assert caught.value.code == "configuration"
    assert provider.requests == []
    assert info["private_key"] not in str(caught.value)


@pytest.mark.parametrize(
    "changes",
    [
        {"bucket": "attacker.test"},
        {"bucket": BUCKET + "/../x"},
        {"package_name": "../another"},
        {"month": "2026-13"},
        {"breakdown": "all"},
    ],
)
def test_invalid_report_selection_never_makes_a_request(info, provider, changes):
    with pytest.raises(DownloadError):
        fetch(downloader(info, provider), **changes)
    assert provider.requests == []


@pytest.mark.parametrize(
    "changes",
    [
        {"bucket": "another-bucket"},
        {"name": NAME + ".wrong"},
        {"generation": "0"},
        {"generation": "01"},
        {"generation": 987},
        {"size": "999999999"},
        {"size": "-1"},
        {"crc32c": "not-base64"},
        {"crc32c": ""},
        {"contentEncoding": "br"},
        {"updated": "invalid"},
    ],
)
def test_metadata_mismatch_or_unsupported_object_never_downloads(
    info, provider, changes
):
    provider.metadata_changes = changes
    with pytest.raises(DownloadError):
        fetch(downloader(info, provider))
    assert len(provider.requests) == 2


@pytest.mark.parametrize(
    "body", [b"{}", b'{"size":"1","size":"2"}', b"[]", b'{"value":NaN}']
)
def test_invalid_metadata_json_is_rejected(info, provider, body):
    provider.metadata_bytes = body
    with pytest.raises(DownloadError):
        fetch(downloader(info, provider))
    assert len(provider.requests) == 2


@pytest.mark.parametrize(
    "kind", ["checksum", "short", "long", "version", "compression", "partial"]
)
def test_bad_download_is_never_returned_as_a_report(info, provider, kind):
    if kind == "checksum":
        provider.data = bytes([DATA[0] ^ 1]) + DATA[1:]
    if kind == "short":
        provider.data = DATA[:-2]
    if kind == "long":
        provider.data = DATA + b"extra"
    if kind == "version":
        provider.media_headers = {"x-goog-generation": "other"}
    if kind == "compression":
        provider.media_headers = {"content-encoding": "gzip"}
    if kind == "partial":
        provider.media_status = 206
    with pytest.raises(DownloadError):
        fetch(downloader(info, provider))


@pytest.mark.parametrize(
    "stage,status,code,retryable",
    [
        ("token", 400, "authentication", False),
        ("token", 503, "provider_unavailable", True),
        ("metadata", 401, "authentication", False),
        ("metadata", 403, "permission_denied", False),
        ("metadata", 404, "report_not_ready", True),
        ("metadata", 429, "provider_unavailable", True),
        ("media", 412, "source_changed", True),
        ("media", 500, "provider_unavailable", True),
        ("metadata", 302, "invalid_response", False),
        ("token", 302, "invalid_response", False),
    ],
)
def test_errors_are_safe_classified_and_not_retried_inside_fetch(
    info, provider, stage, status, code, retryable
):
    setattr(provider, stage + "_status", status)
    provider.token_json["error_description"] = "private-provider-error"
    provider.token_headers["location"] = "https://never-fetch.example.test/token"
    provider.metadata_headers["location"] = "https://never-fetch.example.test/report"
    with pytest.raises(DownloadError) as caught:
        fetch(downloader(info, provider))
    assert caught.value.code == code
    assert caught.value.retryable is retryable
    assert "private-provider-error" not in str(caught.value)
    assert "fixture-token-private" not in str(caught.value)
    assert len(provider.requests) == {"token": 1, "metadata": 2, "media": 3}[stage]


@pytest.mark.parametrize(
    "changes",
    [
        {"access_token": "bad\r\ntoken"},
        {"expires_in": True},
        {"expires_in": 0},
        {"token_type": "unknown"},
    ],
)
def test_malformed_token_response_never_reaches_storage(info, provider, changes):
    provider.token_json.update(changes)
    with pytest.raises(DownloadError):
        fetch(downloader(info, provider))
    assert len(provider.requests) == 1


def test_metadata_size_and_total_time_budget(info, provider):
    provider.metadata_bytes = b"x" * 65537
    with pytest.raises(DownloadError):
        fetch(downloader(info, provider))
    ticks = iter([0, 61])
    client = downloader(info, Provider(provider.key), monotonic=lambda: next(ticks, 61))
    with pytest.raises(DownloadError) as caught:
        fetch(client)
    assert caught.value.code == "timeout"


def test_private_credential_file_only(info, provider, tmp_path):
    path = tmp_path / "service-account.json"
    path.write_text(json.dumps(info))
    path.chmod(0o600)
    client = GooglePlayDownloader.from_file(
        path, transport=httpx.MockTransport(provider.handle)
    )
    assert fetch(client).data == DATA
    path.chmod(0o644)
    with pytest.raises(DownloadError):
        GooglePlayDownloader.from_file(path)
    path.chmod(0o600)
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(DownloadError):
        GooglePlayDownloader.from_file(link)
    path.write_text("[]")
    with pytest.raises(DownloadError):
        GooglePlayDownloader.from_file(path)


def test_credential_fifo_is_rejected_without_waiting_for_a_writer(tmp_path):
    path = tmp_path / "credentials.fifo"
    os.mkfifo(path, mode=0o600)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from fpmeasure.connectors.google_play_download "
            "import GooglePlayDownloader; "
            "import sys; GooglePlayDownloader.from_file(sys.argv[1])",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=2,
    )
    assert result.returncode != 0
    assert "configuration" in result.stderr


def test_denied_cached_token_is_discarded_before_next_attempt(info, provider):
    client = downloader(info, provider)
    fetch(client)
    provider.metadata_status = 401
    with pytest.raises(DownloadError, match="authentication"):
        fetch(client)
    provider.metadata_status = 200
    fetch(client)
    assert len(provider.claims) == 2


def test_network_timeout_is_safe_and_does_not_retry(info, provider):
    calls = []

    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout("secret-provider-debug-detail", request=request)

    client = GooglePlayDownloader(info, transport=httpx.MockTransport(timeout))
    with pytest.raises(DownloadError) as caught:
        fetch(client)
    assert caught.value.code == "timeout" and caught.value.retryable
    assert "secret-provider-debug-detail" not in str(caught.value)
    assert len(calls) == 1


def test_concurrent_use_has_no_unbounded_waiting_queue(info, provider):
    client = downloader(info, provider)
    client.lock.acquire()
    try:
        with pytest.raises(DownloadError) as caught:
            fetch(client)
        assert caught.value.code == "busy" and caught.value.retryable
        assert not provider.requests
    finally:
        client.lock.release()


def test_fetch_to_store_uses_bound_source_and_rejects_disable_during_network(
    info, provider, tmp_path
):
    service = Service(tmp_path / "reports.sqlite", "https://api.example.test")
    product = service.create_product(
        "owner", "orbit", "Orbit", android_package=PACKAGE
    )["id"]
    reports = StoreReports(service)
    reports.bind_google_play("owner", product, "play", PACKAGE, BUCKET)
    client = downloader(info, provider)
    result = client.sync_month(reports, "owner", product, "play", "2026-10", "country")
    assert result["status"] == "created"
    before = reports.read_snapshot("owner", product, "play", "2026-10", "country")
    assert before["rows"][0]["acquisitions"] == 12
    provider.data = DATA[:-2]
    with pytest.raises(DownloadError):
        client.sync_month(reports, "owner", product, "play", "2026-10", "country")
    assert (
        reports.read_snapshot("owner", product, "play", "2026-10", "country") == before
    )
    provider.data = DATA
    provider.media_hook = lambda: reports.set_enabled("owner", product, "play", False)
    with pytest.raises(ServiceError):
        client.sync_month(reports, "owner", product, "play", "2026-10", "country")
    assert (
        reports.read_snapshot("owner", product, "play", "2026-10", "country")[
            "snapshot"
        ]
        == before["snapshot"]
    )
    count = len(provider.requests)
    with pytest.raises(ServiceError):
        client.sync_month(reports, "foreign", product, "play", "2026-10", "country")
    assert len(provider.requests) == count


def test_non_rsa_private_key_fails_at_configuration(info, provider):
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    info["private_key"] = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    with pytest.raises(DownloadError) as caught:
        downloader(info, provider)
    assert caught.value.code == "configuration"
    assert provider.requests == []


def test_durable_job_uses_real_signing_and_checksum_then_pauses_on_revoked_access(
    info, provider, tmp_path
):
    service = Service(tmp_path / "durable.sqlite", "https://api.example.test")
    product = service.create_product(
        "owner", "orbit", "Orbit", android_package=PACKAGE
    )["id"]
    reports = StoreReports(service)
    reports.bind_google_play("owner", product, "play", PACKAGE, BUCKET)
    jobs = SyncJobs(reports)
    client = downloader(info, provider)
    jobs.enqueue("owner", product, "play", ["2026-10"], ["country"])
    assert jobs.run_one(client, "owner", product, "play")["status"] == "succeeded"
    before = reports.read_snapshot("owner", product, "play", "2026-10", "country")
    assert before["rows"][0]["acquisitions"] == 12
    jobs.enqueue("owner", product, "play", ["2026-10"], ["country"], force=True)
    provider.metadata_status = 403
    result = jobs.run_one(client, "owner", product, "play")
    assert result["status"] == "failed"
    assert result["error_code"] == "permission_denied"
    assert (
        reports.read_snapshot("owner", product, "play", "2026-10", "country") == before
    )
    count = len(provider.requests)
    assert jobs.run_one(client, "owner", product, "play") is None
    assert len(provider.requests) == count


def test_operator_check_and_batch_use_private_files_real_signing_and_existing_db(
    info, provider, tmp_path
):
    service = Service(tmp_path / "operator.sqlite", "https://api.example.test")
    product = service.create_product(
        "owner", "orbit", "Orbit", android_package=PACKAGE
    )["id"]
    credential_path = tmp_path / "service-account.json"
    credential_path.write_text(json.dumps(info))
    credential_path.chmod(0o600)
    config_path = tmp_path / "worker.json"
    config_path.write_text(
        json.dumps(
            {
                "version": 1,
                "db_path": service.db_path,
                "public_url": service.public_url,
                "max_jobs": 1,
                "sources": [
                    {
                        "workspace": "owner",
                        "product_id": product,
                        "source_id": "play",
                        "package_name": PACKAGE,
                        "bucket": BUCKET,
                        "credentials_file": str(credential_path),
                        "months_back": 2,
                        "breakdowns": ["country"],
                    }
                ],
            }
        )
    )
    config_path.chmod(0o600)
    # The actual default CLI opens/validates the key, without creating report tables.
    check = subprocess.run(
        [sys.executable, "-m", "fpmeasure.sync_worker", "--config", str(config_path)],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert check.returncode == 0 and not check.stderr
    assert json.loads(check.stdout)["sources"][0]["binding"] == "new"
    assert BUCKET not in check.stdout and "private_key" not in check.stdout
    with service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'provider_%'"
            ).fetchall()
            == []
        )
    plan = prepare(
        config_path,
        now=1793577600,  # 2026-11-02 UTC
        downloader_factory=lambda path: GooglePlayDownloader.from_file(
            path, transport=httpx.MockTransport(provider.handle)
        ),
    )
    assert not provider.requests
    result = run_batch(plan)
    assert result["attempted"] == 1 and result["results"][0]["status"] == "succeeded"
    assert len(provider.requests) == 3 and provider.claims[0]["scope"] == SCOPE
    snapshot = StoreReports(service).read_snapshot(
        "owner", product, "play", "2026-10", "country"
    )
    assert snapshot["rows"][0]["acquisitions"] == 12
