"""Synthetic Apple HTTP conversations, real ES256 and gzip; no provider access."""

import asyncio
import gzip
import hashlib
import json
import logging

import httpcore
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from joserfc import jwt
from joserfc.jwk import ECKey
from test_app_store_reports import APP, payload, row

from fpmeasure.connectors.app_store_download import AppleDownloader, AppleDownloadError

BASE = "https://api.appstoreconnect.apple.com"
REQUESTS = f"/v1/apps/{APP}/analyticsReportRequests"
REPORTS = "/v1/analyticsReportRequests/request-1/reports"
INSTANCES = "/v1/analyticsReports/report-1/instances"
SEGMENTS = "/v1/analyticsReportInstances/instance-1/segments"
SECRET = "private-signed-query"
URL = f"https://storage.example/part.txt.gz?signature={SECRET}"
ISSUER = "12345678-1234-1234-1234-123456789012"


def item(kind, identity, **attributes):
    return dict(type=kind, id=identity, attributes=attributes)


def page(items, next_url=None, total=None):
    return dict(
        data=items,
        links=dict(next=next_url),
        meta=dict(paging=dict(total=len(items) if total is None else total)),
    )


class Wire(httpcore.AsyncMockStream):
    def __init__(self, data):
        super().__init__([data])
        self.sent = []
        self.tls = []

    async def write(self, buffer, timeout=None):
        self.sent.append(buffer)

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.tls.append((server_hostname, ssl_context.check_hostname))
        return self


class Network(httpcore.AsyncNetworkBackend):
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.streams = []
        self.hosts = []

    async def connect_tcp(self, host, port, **kwargs):
        assert port == 443
        self.hosts.append(host)
        body = self.bodies.pop(0)
        status, headers = 200, b""
        if isinstance(body, tuple):
            status, headers, body = body
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers += b"Content-Type: application/json\r\n"
        stream = Wire(
            f"HTTP/1.1 {status} Result\r\nContent-Length: {len(body)}\r\n".encode()
            + headers
            + b"Connection: close\r\n\r\n"
            + body
        )
        self.streams.append(stream)
        return stream


@pytest.fixture
def key():
    return ec.generate_private_key(ec.SECP256R1())


def downloader(key, bodies):
    net = Network(bodies)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return AppleDownloader(
        issuer_id=ISSUER,
        key_id="ABCDEFGHIJ",
        private_key=pem,
        network_backend=net,
        clock=lambda: 1793664000,
    ), net


def conversation(*, compressed=None):
    compressed = gzip.compress(payload([row()])) if compressed is None else compressed
    return [
        page(
            [
                item(
                    "analyticsReportRequests",
                    "request-1",
                    accessType="ONGOING",
                    stoppedDueToInactivity=False,
                )
            ]
        ),
        page(
            [
                item(
                    "analyticsReports",
                    "report-1",
                    name="App Store Downloads Standard",
                    category="APP_STORE_COMMERCE",
                )
            ]
        ),
        page(
            [
                item(
                    "analyticsReportInstances",
                    "instance-1",
                    processingDate="2026-11-01",
                    granularity="DAILY",
                )
            ]
        ),
        page(
            [
                item(
                    "analyticsReportSegments",
                    "part-1",
                    checksum=hashlib.md5(compressed, usedforsecurity=False).hexdigest(),
                    sizeInBytes=len(compressed),
                    url=URL,
                )
            ]
        ),
        compressed,
    ]


def fetch(client, **changes):
    return asyncio.run(
        client.fetch(
            **(
                dict(
                    app_id=APP,
                    request_id="request-1",
                    report_id="report-1",
                    instance_id="instance-1",
                )
                | changes
            )
        )
    )


def test_complete_chain_verifies_signature_scope_and_never_sends_bearer_to_storage(
    key, caplog
):
    client, net = downloader(key, conversation())
    with caplog.at_level(logging.DEBUG):
        result = fetch(client)
    assert result.report.rows[0].count == 10
    assert result.report.metric == "app_store_download_events"
    assert result.segments == {"part-1": payload([row()])}
    assert result.retrieved_at == 1793664000
    assert SECRET not in repr(result) + repr(client) + caplog.text
    for stream, path in zip(
        net.streams[:4], [REQUESTS, REPORTS, INSTANCES, SEGMENTS], strict=True
    ):
        request = b"".join(stream.sent).decode()
        assert request.startswith(f"GET {path}?")
        token = request.split("Authorization: Bearer ")[1].split("\r\n")[0]
        decoded = jwt.decode(
            token, ECKey.import_key(key.public_key()), algorithms=["ES256"]
        )
        assert decoded.header == dict(alg="ES256", kid="ABCDEFGHIJ", typ="JWT")
        assert decoded.claims == dict(
            iss=ISSUER,
            iat=1793664000,
            exp=1793664120,
            aud="appstoreconnect-v1",
            scope=["GET " + request.split(" ")[1]],
        )
        assert token not in caplog.text
        assert stream.tls == [("api.appstoreconnect.apple.com", True)]
    storage_request = b"".join(net.streams[-1].sent).decode().lower()
    assert all(s not in storage_request for s in ["authorization", "cookie", "referer"])
    assert net.streams[-1].tls == [("storage.example", True)]


def test_discovery_returns_only_safe_download_report_metadata(key):
    bodies = conversation()[:2]
    bodies[1]["data"].append(
        item("analyticsReports", "other", name="App Crashes", category="APP_USAGE")
    )
    bodies[1]["meta"]["paging"]["total"] = 2
    client, _ = downloader(key, bodies)
    assert asyncio.run(client.list_reports(APP, "request-1")) == [
        dict(report_id="report-1", variant="standard")
    ]


# Apple's live API (checked 2026-11-29) names these reports "App Downloads
# Standard/Detailed" in category COMMERCE; earlier documentation used "App Store
# Downloads ..." in APP_STORE_COMMERCE. Both must be recognized.
def test_discovery_recognizes_current_apple_report_names(key):
    bodies = conversation()[:2]
    bodies[1]["data"] = [
        item("analyticsReports", "report-std", name="App Downloads Standard", category="COMMERCE"),
        item("analyticsReports", "report-det", name="App Downloads Detailed", category="COMMERCE"),
        item("analyticsReports", "report-perf", name="Streaming Downloads Performance", category="PERFORMANCE"),
        item("analyticsReports", "report-usage", name="App Downloads Detailed", category="APP_USAGE"),
    ]
    bodies[1]["meta"]["paging"]["total"] = 4
    client, _ = downloader(key, bodies)
    assert asyncio.run(client.list_reports(APP, "request-1")) == [
        dict(report_id="report-std", variant="standard"),
        dict(report_id="report-det", variant="detailed"),
    ]


def test_fetch_accepts_a_report_with_the_current_apple_name(key):
    bodies = conversation()
    bodies[1]["data"][0]["attributes"] = dict(name="App Downloads Standard", category="COMMERCE")
    client, net = downloader(key, bodies)
    result = fetch(client)
    assert result.report.segment_ids == ("part-1",)
    assert "storage.example" in net.hosts


def test_paginated_manifest_is_completed_before_any_storage_request(key):
    bodies = conversation()
    second = gzip.compress(payload([row(**{"Territory": "CAN"})]))
    bodies[3]["links"]["next"] = BASE + SEGMENTS + "?cursor=second&limit=200"
    bodies[3]["meta"]["paging"]["total"] = 2
    bodies.insert(
        4,
        page(
            [
                item(
                    "analyticsReportSegments",
                    "part-2",
                    checksum=hashlib.md5(second, usedforsecurity=False).hexdigest(),
                    sizeInBytes=len(second),
                    url=URL.replace("part.txt", "part2.txt"),
                )
            ],
            total=2,
        ),
    )
    bodies.append(second)
    client, net = downloader(key, bodies)
    result = fetch(client)
    assert result.report.segment_ids == ("part-1", "part-2")
    assert net.hosts == ["api.appstoreconnect.apple.com"] * 5 + ["storage.example"] * 2


@pytest.mark.parametrize(
    "stage,patch",
    [
        (0, dict(id="foreign-request")),
        (0, dict(attributes=dict(accessType="ONGOING", stoppedDueToInactivity=True))),
        (1, dict(id="foreign-report")),
        (
            1,
            dict(
                attributes=dict(
                    name="App Store Downloads Detailed", category="APP_STORE_COMMERCE"
                )
            ),
        ),
        (
            1,
            dict(
                attributes=dict(
                    name="App Store Downloads Standard", category="APP_USAGE"
                )
            ),
        ),
        (2, dict(id="foreign-instance")),
        (2, dict(attributes=dict(processingDate="2026-11-01", granularity="MONTHLY"))),
        (2, dict(attributes=dict(processingDate="2026-11-31", granularity="DAILY"))),
        (3, dict(type="unexpected")),
    ],
)
def test_binding_mismatch_stops_before_download(key, stage, patch):
    bodies = conversation()
    bodies[stage]["data"][0].update(patch)
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert "storage.example" not in net.hosts


@pytest.mark.parametrize(
    "next_url",
    [
        "https://attacker.example" + SEGMENTS + "?cursor=x&limit=200",
        BASE + REPORTS + "?cursor=x&limit=200",
        BASE + SEGMENTS + "?cursor=x&limit=200&include=other",
        BASE + SEGMENTS + "?cursor=x&cursor=y&limit=200",
        BASE + SEGMENTS + "?cursor=x&limit=200#fragment",
        BASE + SEGMENTS + "?limit=200",
        BASE + SEGMENTS + "?cursor=x&limit=1000000",
    ],
)
def test_untrusted_pagination_never_receives_an_api_token(key, next_url):
    bodies = conversation()
    bodies[3]["links"]["next"] = next_url
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert len(net.hosts) == 4


@pytest.mark.parametrize(
    "change", ["missing-page", "duplicate-id", "empty", "wrong-total"]
)
def test_incomplete_or_duplicate_manifest_never_returns_partial_data(key, change):
    bodies = conversation()
    if change == "missing-page":
        bodies[3]["meta"]["paging"]["total"] = 2
    elif change == "duplicate-id":
        bodies[3]["data"] *= 2
        bodies[3]["meta"]["paging"]["total"] = 2
    elif change == "empty":
        bodies[3] = page([])
    else:
        bodies[3]["meta"]["paging"]["total"] = True
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert "storage.example" not in net.hosts


@pytest.mark.parametrize(
    "url",
    [
        "http://storage.example/report.gz",
        "https://user:secret@storage.example/report.gz",
        "https://127.0.0.1/report.gz",
        "https://[::1]/report.gz",
        "https://localhost/report.gz",
        "https://storage.example:8443/report.gz",
        URL + "#fragment",
        URL + "\n",
        "https://storage.example\\@127.0.0.1/report.gz",
    ],
)
def test_invalid_segment_url_rejected_before_transport(key, url):
    bodies = conversation()
    bodies[3]["data"][0]["attributes"]["url"] = url
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert len(net.hosts) == 4


@pytest.mark.parametrize(
    "change",
    ["checksum", "size", "truncated", "trailing", "concat", "not-gzip", "wrong-app"],
)
def test_integrity_and_app_identity_are_required(key, change):
    content = gzip.compress(payload([row()]))
    if change == "truncated":
        content = content[:-3]
    elif change == "trailing":
        content += b"trailing"
    elif change == "concat":
        content += content
    elif change == "not-gzip":
        content = payload([row()])
    elif change == "wrong-app":
        content = gzip.compress(
            payload([row(**{"App Apple Identifier": "9999999999"})])
        )
    bodies = conversation(compressed=content)
    if change == "checksum":
        bodies[3]["data"][0]["attributes"]["checksum"] = "0" * 32
    elif change == "size":
        bodies[3]["data"][0]["attributes"]["sizeInBytes"] += 1
    client, _ = downloader(key, bodies)
    with pytest.raises(AppleDownloadError) as error:
        fetch(client)
    assert SECRET not in str(error.value)


@pytest.mark.parametrize(
    "status,retryable",
    [(301, False), (401, False), (403, False), (404, True), (429, True), (503, True)],
)
def test_provider_errors_are_safe_and_do_not_follow_redirects(key, status, retryable):
    client, net = downloader(
        key, [(status, b"Location: https://attacker.example/\r\n", SECRET.encode())]
    )
    with pytest.raises(AppleDownloadError) as error:
        fetch(client)
    assert error.value.retryable is retryable
    assert SECRET not in str(error.value)
    assert len(net.hosts) == 1


@pytest.mark.parametrize(
    "argument,value",
    [
        ("app_id", "../apps"),
        ("request_id", "../other"),
        ("instance_id", "https://attacker.example"),
        ("variant", "unknown"),
        ("granularity", "MONTHLY"),
    ],
)
def test_invalid_caller_inputs_make_no_request(key, argument, value):
    client, net = downloader(key, [])
    with pytest.raises(AppleDownloadError):
        fetch(client, **{argument: value})
    assert not net.hosts


def test_resource_bounds_reject_expansion_and_large_manifest(key, monkeypatch):
    import fpmeasure.connectors.app_store_download as module

    monkeypatch.setattr(module, "MAX_BYTES", 100)
    client, _ = downloader(key, conversation())
    with pytest.raises(AppleDownloadError):
        fetch(client)
    monkeypatch.setattr(module, "MAX_SEGMENTS", 1)
    bodies = conversation()
    bodies[3]["meta"]["paging"]["total"] = 2
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert len(net.hosts) == 4


@pytest.mark.parametrize("identity", [".", ".."])
def test_dot_resource_ids_are_rejected_before_network(key, identity):
    client, net = downloader(key, conversation())
    with pytest.raises(AppleDownloadError):
        fetch(client, request_id=identity)
    assert not net.hosts


def test_expired_storage_url_is_retryable_by_refetching_manifest(key):
    bodies = conversation()
    bodies[-1] = (403, b"", b"expired " + SECRET.encode())
    client, _ = downloader(key, bodies)
    with pytest.raises(AppleDownloadError) as error:
        fetch(client)
    assert error.value.retryable is True
    assert error.value.code == "segment_unavailable"


def test_zero_total_with_next_page_is_rejected_before_following(key):
    bodies = conversation()
    bodies[3]["meta"]["paging"]["total"] = 0
    bodies[3]["links"]["next"] = BASE + SEGMENTS + "?cursor=second&limit=200"
    bodies[4] = page([])
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert len(net.hosts) == 4


@pytest.mark.parametrize(
    "body", [b'{"data":[],"data":[]}', b'{"data":NaN}', b"[]", b"\xff"]
)
def test_malformed_json_stops_discovery_without_echoing_response(key, body):
    client, _ = downloader(key, [(200, b"Content-Type: application/json\r\n", body)])
    with pytest.raises(AppleDownloadError):
        fetch(client)


@pytest.mark.parametrize(
    "changes",
    [
        dict(issuer_id="invalid"),
        dict(key_id="../key"),
        dict(private_key=b"secret-invalid-key"),
    ],
)
def test_invalid_credentials_fail_safely(key, changes):
    values = dict(
        issuer_id=ISSUER,
        key_id="ABCDEFGHIJ",
        private_key=key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )
    with pytest.raises(AppleDownloadError) as error:
        AppleDownloader(**(values | changes))
    assert str(error.value) == "Apple report request failed (credential_configuration)"


def test_detailed_weekly_data_stays_separate_and_noised(key):
    bodies = conversation(
        compressed=gzip.compress(
            payload(
                [row(**{"Date": "2026-10-26", "Counts": "-1", "Campaign": "launch"})],
                detailed=True,
            )
        )
    )
    bodies[1]["data"][0]["attributes"]["name"] = "App Store Downloads Detailed"
    bodies[2]["data"][0]["attributes"]["granularity"] = "WEEKLY"
    client, _ = downloader(key, bodies)
    report = fetch(client, variant="detailed", granularity="WEEKLY").report
    assert report.privacy == "thresholded_and_noised"
    assert report.rows[0].period_end == "2026-11-01"
    assert report.rows[0].count == -1


def test_production_network_default_pins_public_ip_and_verifies_storage_tls(
    key, monkeypatch
):
    from test_cimd import network, response

    import fpmeasure.connectors.app_store_download as module

    backend, stream, calls, resolutions = network(response(b"compressed"))
    monkeypatch.setattr(module, "PublicNetworkBackend", lambda: backend)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    client, _ = downloader(key, [])
    client._backend = None
    assert asyncio.run(client._get(URL, max_bytes=100)) == b"compressed"
    assert calls == [("8.8.8.8", 443)]
    assert resolutions == [("storage.example", 443)]
    assert stream.tls[0][:2] == ("storage.example", True)
    assert b"Authorization" not in b"".join(stream.sent)


def test_storage_dns_with_any_private_answer_is_rejected_before_connect(key):
    from test_cimd import network

    backend, stream, calls, _ = network([], addresses=("8.8.8.8", "169.254.169.254"))
    client, _ = downloader(key, [])
    client._backend = backend
    with pytest.raises(ValueError):
        asyncio.run(client._get(URL))
    assert not calls and not stream.sent


@pytest.fixture
def store(tmp_path):
    from fpmeasure.app_store_reports import AppStoreReports
    from fpmeasure.service import Service

    service = Service(tmp_path / "apple.sqlite", "https://api.example.test")
    product = service.create_product("owner", "orbit", "Orbit", ios_app_id=APP)
    store = AppStoreReports(service)
    store.bind("owner", product["id"], "apple", APP, "request-1", "report-1")
    return store, product["id"]


def test_verified_download_import_is_atomic_and_idempotent(key, store):
    store, product = store
    for expected in ("imported", "unchanged"):
        client, _ = downloader(key, conversation())
        result = asyncio.run(
            store.download_instance(
                "owner", product, "apple", instance_id="instance-1", downloader=client
            )
        )
        assert result["status"] == expected
    period = store.read_period("owner", product, "apple", "2026-10-30")
    assert period["rows"][0]["count"] == 10
    assert period["snapshot"]["revision"] == 1


@pytest.mark.parametrize("action", ["foreign", "disabled", "archive"])
def test_invalid_source_authority_stops_before_apple_network(key, store, action):
    from fpmeasure.service import ServiceError

    store, product = store
    workspace = "owner"
    if action == "foreign":
        workspace = "foreign"
    elif action == "disabled":
        store.set_enabled("owner", product, "apple", enabled=False)
    else:
        store.service.archive_product("owner", product)
    client, net = downloader(key, conversation())
    with pytest.raises(ServiceError):
        asyncio.run(
            store.download_instance(
                workspace, product, "apple", instance_id="instance-1", downloader=client
            )
        )
    assert not net.hosts


def test_disable_and_reenable_during_download_fences_commit(key, store):
    from fpmeasure.service import ServiceError

    store, product = store
    client, _ = downloader(key, conversation())
    original = client.fetch

    async def revoked(**kwargs):
        result = await original(**kwargs)
        store.set_enabled("owner", product, "apple", enabled=False)
        store.set_enabled("owner", product, "apple", enabled=True)
        return result

    client.fetch = revoked
    with pytest.raises(ServiceError, match="Source changed"):
        asyncio.run(
            store.download_instance(
                "owner", product, "apple", instance_id="instance-1", downloader=client
            )
        )
    with store.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0


def test_failed_second_segment_preserves_existing_period(key, store):
    store, product = store
    client, _ = downloader(key, conversation())
    asyncio.run(
        store.download_instance(
            "owner", product, "apple", instance_id="instance-1", downloader=client
        )
    )
    bodies = conversation()
    bodies[3]["data"].append(
        item(
            "analyticsReportSegments",
            "part-2",
            checksum="0" * 32,
            sizeInBytes=4,
            url=URL.replace("part.txt", "part2.txt"),
        )
    )
    bodies[3]["meta"]["paging"]["total"] = 2
    bodies.append(b"fail")
    client, _ = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        asyncio.run(
            store.download_instance(
                "owner", product, "apple", instance_id="instance-1", downloader=client
            )
        )
    period = store.read_period("owner", product, "apple", "2026-10-30")
    assert period["rows"][0]["count"] == 10
    assert period["snapshot"]["revision"] == 1


def test_transport_debug_never_logs_signed_response_headers(key, caplog):
    bodies = conversation()
    bodies[-1] = (302, f"Location: {URL}\r\n".encode(), b"")
    client, _ = downloader(key, bodies)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AppleDownloadError):
            fetch(client)
        logging.getLogger("httpcore.http11").debug("unrelated request remains visible")
    assert SECRET not in caplog.text
    assert "unrelated request remains visible" in caplog.text


def test_paginated_api_cycle_stops_without_unbounded_requests(key):
    bodies = conversation()
    bodies[3]["links"]["next"] = BASE + SEGMENTS + "?cursor=second&limit=200"
    bodies[3]["meta"]["paging"]["total"] = 3
    following = json.loads(json.dumps(bodies[3]))
    following["data"][0]["id"] = "part-2"
    bodies.insert(4, following)
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert len(net.hosts) == 5


def test_api_page_limit_never_yields_partial_manifest(key, monkeypatch):
    import fpmeasure.connectors.app_store_download as module

    monkeypatch.setattr(module, "MAX_PAGES", 1)
    bodies = conversation()
    bodies[3]["links"]["next"] = BASE + SEGMENTS + "?cursor=second&limit=200"
    bodies[3]["meta"]["paging"]["total"] = 2
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError, match="pagination_limit"):
        fetch(client)
    assert len(net.hosts) == 4


def test_decoded_instance_budget_is_cumulative(key, monkeypatch):
    import fpmeasure.connectors.app_store_download as module

    bodies = conversation()
    second = gzip.compress(payload([row(**{"Territory": "CAN"})]))
    bodies[3]["data"].append(
        item(
            "analyticsReportSegments",
            "part-2",
            checksum=hashlib.md5(second, usedforsecurity=False).hexdigest(),
            sizeInBytes=len(second),
            url=URL.replace("part.txt", "part2.txt"),
        )
    )
    bodies[3]["meta"]["paging"]["total"] = 2
    bodies.append(second)
    monkeypatch.setattr(module, "MAX_INSTANCE_BYTES", len(payload([row()])) * 2 - 1)
    client, net = downloader(key, bodies)
    with pytest.raises(AppleDownloadError):
        fetch(client)
    assert len(net.hosts) == 6


def test_whole_operation_deadline_cancels_slow_transport(key, monkeypatch):
    import anyio

    import fpmeasure.connectors.app_store_download as module

    monkeypatch.setattr(module, "MAX_OPERATION_SECONDS", 0.01)
    client, net = downloader(key, [])
    cancelled = []

    async def slow(*args, **kwargs):
        try:
            await anyio.sleep_forever()
        finally:
            cancelled.append(True)

    net.connect_tcp = slow
    with pytest.raises(AppleDownloadError, match="transport") as error:
        fetch(client)
    assert error.value.retryable and cancelled == [True]


def test_parser_keeps_other_async_operations_responsive(key, monkeypatch):
    from threading import Event

    import fpmeasure.connectors.app_store_download as module

    original = module.parse_download_instance
    ready, observed = Event(), []

    def slow(*args, **kwargs):
        observed.append(ready.wait(0.5))
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "parse_download_instance", slow)
    client, _ = downloader(key, conversation())

    async def release():
        await asyncio.sleep(0.1)
        ready.set()

    async def scenario():
        await asyncio.gather(
            client.fetch(
                app_id=APP,
                request_id="request-1",
                report_id="report-1",
                instance_id="instance-1",
            ),
            release(),
        )

    asyncio.run(scenario())
    assert observed == [True]
