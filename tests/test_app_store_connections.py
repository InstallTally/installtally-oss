"""Owner-only Apple key custody with real encryption and synthetic keys/providers."""

import asyncio
import base64
import json
import sqlite3
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from test_app_store_reports import APP, payload, row

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.app_store_connections import AppleConnections, AppleCredentialKeys
from fpmeasure.app_store_jobs import LeaseLost
from fpmeasure.connectors.app_store import parse_download_instance
from fpmeasure.connectors.app_store_download import (
    AppleDownloader,
    AppleDownloadError,
    DownloadedInstance,
)
from fpmeasure.service import Service, ServiceError

ISSUER = "12345678-1234-1234-1234-123456789012"


def keys(active="first", **extra):
    return AppleCredentialKeys.from_config(
        dict(
            active_key=active,
            keys={"first": base64.urlsafe_b64encode(b"a" * 32).decode(), **extra},
        )
    )


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "apple.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, editor, viewer, outsider = [
        accounts._account_for_verified_identity("https://id.example.test", sub)["id"]
        for sub in ("owner", "editor", "viewer", "outsider")
    ]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    other = accounts.create_workspace(outsider, "Other")["id"]
    accounts.set_member(owner, ws, editor, "editor")
    accounts.set_member(owner, ws, viewer, "viewer")
    product = service.create_product(ws, "orbit", "Orbit", ios_app_id=APP)["id"]
    foreign = service.create_product(other, "orbit", "Other", ios_app_id=APP)["id"]
    now, calls = [1_800_000_000], []
    private = (
        ec.generate_private_key(ec.SECP256R1())
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    info = dict(issuer_id=ISSUER, key_id="ABCDEFGHIJ", private_key=private)

    def factory(**kwargs):
        AppleDownloader(**kwargs)  # real local ES256 key validation, no Apple I/O

        class Provider:
            async def list_requests(self, app_id):
                calls.append(("requests", app_id))
                return [
                    dict(request_id="request-1", access_type="ONGOING", stopped=False)
                ]

            async def list_reports(self, app_id, request_id):
                calls.append(("reports", app_id, request_id))
                return [dict(report_id="report-1", variant="standard")]

            async def list_instances(self, **selection):
                calls.append(("instances", selection))
                return [
                    dict(
                        instance_id="instance-1",
                        processing_date="2026-11-01",
                        granularity="DAILY",
                    )
                ]

            async def fetch(self, **selection):
                calls.append(("fetch", selection))
                segments = {"part-1": payload([row()])}
                report = parse_download_instance(
                    segments,
                    app_id=APP,
                    instance_id="instance-1",
                    expected_segment_ids=["part-1"],
                    processing_date="2026-11-01",
                )
                return DownloadedInstance(report, now[0], segments)

        return Provider()

    vault = AppleConnections(
        accounts, keys(), clock=lambda: now[0], downloader_factory=factory
    )
    return SimpleNamespace(
        service=service,
        accounts=accounts,
        owner=owner,
        editor=editor,
        viewer=viewer,
        outsider=outsider,
        ws=ws,
        other=other,
        product=product,
        foreign=foreign,
        now=now,
        calls=calls,
        info=info,
        vault=vault,
        factory=factory,
    )


def connect(s, **changes):
    return s.vault.connect(
        **(
            dict(
                account_id=s.owner,
                workspace=s.ws,
                product_id=s.product,
                source_id="apple",
                request_id="request-1",
                report_id="report-1",
                credentials=s.info,
                expected_revision=0,
            )
            | changes
        )
    )


def stored(s):
    with s.service.db() as db:
        return dict(
            db.execute(
                "SELECT * FROM app_store_credentials "
                "WHERE product_id=? AND source_id='apple'",
                (s.product,),
            ).fetchone()
        )


def dump(s):
    with s.service.db() as db:
        return "\n".join(db.iterdump())


def authority(s):
    return s.vault.worker_source(s.ws, s.product, "apple")


def run(s, auth):
    async def scenario():
        await s.vault.jobs.discover(
            auth.downloader,
            s.ws,
            s.product,
            "apple",
            expected_binding_revision=auth.binding_revision,
        )
        return await s.vault.jobs.run_one(
            auth.downloader,
            s.ws,
            s.product,
            "apple",
            expected_binding_revision=auth.binding_revision,
        )

    return asyncio.run(scenario())


def test_owner_connection_encrypts_key_and_returns_only_safe_metadata(state):
    result = connect(state)
    assert result["credential_revision"] == 1
    assert result["credential_state"] == "configured"
    assert result["access_verification"] == "not_asserted"
    assert stored(state)["ciphertext"] and len(stored(state)["nonce"]) == 12
    assert state.calls == []
    content = (
        dump(state)
        + json.dumps(result)
        + repr(authority(state))
        + repr(state.vault.keys)
    )
    for secret in state.info.values():
        assert secret not in content
    assert state.vault.get(state.owner, state.ws, state.product, "apple") == result
    assert run(state, authority(state))["status"] == "succeeded"
    assert (
        state.vault.reports.read_period(state.ws, state.product, "apple", "2026-10-30")[
            "rows"
        ][0]["count"]
        == 10
    )


@pytest.mark.parametrize("role", ["editor", "viewer", "outsider"])
def test_only_current_owner_can_connect_read_or_disconnect(state, role):
    before = dump(state)
    with pytest.raises(PermissionDenied):
        connect(state, account_id=getattr(state, role))
    assert dump(state) == before
    connect(state)
    with pytest.raises(PermissionDenied):
        state.vault.get(getattr(state, role), state.ws, state.product, "apple")
    with pytest.raises(PermissionDenied):
        state.vault.disconnect(
            getattr(state, role), state.ws, state.product, "apple", expected_revision=1
        )
    assert stored(state)["revision"] == 1


@pytest.mark.parametrize(
    "change",
    [
        dict(source_id="../bad"),
        dict(request_id="https://attacker.example"),
        dict(report_id="../other"),
        dict(variant="detailed", granularity="YEARLY"),
        dict(granularity="MONTHLY"),
        dict(expected_revision=True),
        dict(
            credentials={
                "issuer_id": ISSUER,
                "key_id": "ABCDEFGHIJ",
                "private_key": "private-invalid-key",
            }
        ),
        dict(credentials={"path": "/private/key.p8"}),
    ],
)
def test_invalid_connection_never_leaves_source_or_ciphertext(state, change):
    before = dump(state)
    with pytest.raises(ServiceError) as error:
        connect(state, **change)
    assert dump(state) == before and state.calls == []
    assert "private-invalid-key" not in str(error.value)


def test_operator_source_or_foreign_product_cannot_be_adopted(state):
    with pytest.raises(ServiceError):
        connect(state, product_id=state.foreign)
    state.vault.reports.bind(
        state.ws, state.product, "apple", APP, "request-1", "report-1"
    )
    with pytest.raises(ServiceError, match="operator"):
        connect(state)
    with state.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM app_store_credentials").fetchone()[0] == 0
        )


def test_credential_write_failure_rolls_back_source_and_audit(state):
    with state.service.db() as db:
        db.execute(
            "CREATE TRIGGER reject_key BEFORE INSERT ON app_store_credentials "
            "BEGIN SELECT RAISE(ABORT,'synthetic'); END"
        )
    before = dump(state)
    with pytest.raises(sqlite3.DatabaseError):
        connect(state)
    assert dump(state) == before


def test_rotation_compare_and_swap_fences_old_key_snapshot_and_job(state):
    connect(state)
    old = authority(state)
    asyncio.run(
        state.vault.jobs.discover(
            old.downloader,
            state.ws,
            state.product,
            "apple",
            expected_binding_revision=1,
        )
    )
    lease = state.vault.jobs.claim(state.ws, state.product, "apple")
    body = asyncio.run(
        old.downloader.fetch(
            app_id=APP,
            request_id="request-1",
            report_id="report-1",
            instance_id="instance-1",
            variant="standard",
            granularity="DAILY",
        )
    )
    result = connect(state, expected_revision=1)
    assert (
        result["credential_revision"] == 2 and result["source"]["binding_revision"] == 2
    )
    with pytest.raises(ServiceError):
        connect(state, expected_revision=1)
    calls = len(state.calls)
    with pytest.raises(ServiceError):
        run(state, old)
    assert len(state.calls) == calls
    with pytest.raises(LeaseLost):
        state.vault.jobs.complete(lease, body)
    assert run(state, authority(state))["status"] == "succeeded"


def test_disconnect_erases_live_ciphertext_fences_work_and_preserves_report(state):
    connect(state)
    run(state, authority(state))
    old = authority(state)
    before = state.vault.reports.read_period(
        state.ws, state.product, "apple", "2026-10-30"
    )
    result = state.vault.disconnect(
        state.owner, state.ws, state.product, "apple", expected_revision=1
    )
    assert (
        result["credential_state"] == "disconnected"
        and result["source"]["enabled"] is False
    )
    assert all(stored(state)[k] is None for k in ("key_id", "nonce", "ciphertext"))
    after = state.vault.reports.read_period(
        state.ws, state.product, "apple", "2026-10-30"
    )
    assert after["snapshot"] == before["snapshot"] and after["rows"] == before["rows"]
    with pytest.raises(ServiceError):
        authority(state)
    with pytest.raises(ServiceError):
        run(state, old)
    result = connect(state, expected_revision=2)
    assert result["credential_revision"] == 3 and result["source"]["enabled"] is False


def test_owner_is_rechecked_after_local_key_validation(state, monkeypatch):
    import fpmeasure.app_store_connections as module

    original = module.AppleDownloader

    def demote(**kwargs):
        result = original(**kwargs)
        state.accounts.set_member(state.owner, state.ws, state.editor, "owner")
        state.accounts.set_member(state.editor, state.ws, state.owner, "viewer")
        return result

    monkeypatch.setattr(module, "AppleDownloader", demote)
    with pytest.raises(PermissionDenied):
        connect(state)
    with state.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM app_store_credentials").fetchone()[0] == 0
        )
        assert db.execute("SELECT count(*) FROM app_store_sources").fetchone()[0] == 0


def test_ciphertext_cannot_be_moved_to_another_source_or_revision(state):
    connect(state)
    connect(state, source_id="other")
    original = stored(state)
    with state.service.db() as db:
        db.execute(
            "UPDATE app_store_credentials SET nonce=?,ciphertext=? "
            "WHERE source_id='other'",
            (original["nonce"], original["ciphertext"]),
        )
    other = state.vault.worker_source(state.ws, state.product, "other")
    with pytest.raises(AppleDownloadError):
        asyncio.run(
            other.downloader.list_instances(
                app_id=APP,
                request_id="request-1",
                report_id="report-1",
                variant="standard",
                granularity="DAILY",
            )
        )
    assert state.calls == []
    with state.service.db() as db:
        db.execute(
            "UPDATE app_store_credentials SET revision=revision+1 "
            "WHERE source_id='apple'"
        )
    with pytest.raises(AppleDownloadError):
        run(state, authority(state))


def test_operator_rewrap_preserves_provider_revision_and_key_snapshot(state):
    connect(state)
    old = authority(state)
    replacement = keys("second", second=base64.urlsafe_b64encode(b"b" * 32).decode())
    state.vault.keys = replacement
    assert state.vault.rewrap() == dict(pending=1, rewrapped=0)
    assert state.vault.rewrap(apply=True) == dict(pending=0, rewrapped=1)
    assert stored(state)["key_id"] == "second" and stored(state)["revision"] == 1
    assert run(state, old)["status"] == "succeeded"


def test_owner_can_discover_requests_and_reports_without_saving_key(state):
    before = dump(state)
    requests = asyncio.run(
        state.vault.discover_requests(state.owner, state.ws, state.product, state.info)
    )
    reports = asyncio.run(
        state.vault.discover_reports(
            state.owner, state.ws, state.product, state.info, "request-1"
        )
    )
    assert (
        requests[0]["request_id"] == "request-1"
        and reports[0]["report_id"] == "report-1"
    )
    assert dump(state) == before
    for role in (state.editor, state.viewer, state.outsider):
        with pytest.raises(PermissionDenied):
            asyncio.run(
                state.vault.discover_requests(role, state.ws, state.product, state.info)
            )
    assert len(state.calls) == 2


def test_provider_key_rotation_during_network_discards_result(state):
    connect(state)
    auth = authority(state)
    original = state.factory

    def rotating(**kwargs):
        provider = original(**kwargs)
        fetch = provider.fetch

        async def changed(**selection):
            result = await fetch(**selection)
            connect(state, expected_revision=1)
            return result

        provider.fetch = changed
        return provider

    state.vault.downloader_factory = rotating
    result = run(state, auth)
    assert result["status"] == "cancelled"
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0


def test_discovery_rechecks_owner_after_local_validation_before_network(
    state, monkeypatch
):
    import fpmeasure.app_store_connections as module

    original = module.AppleDownloader

    def demote(**kwargs):
        result = original(**kwargs)
        state.accounts.set_member(state.owner, state.ws, state.editor, "owner")
        state.accounts.set_member(state.editor, state.ws, state.owner, "viewer")
        return result

    monkeypatch.setattr(module, "AppleDownloader", demote)
    with pytest.raises(PermissionDenied):
        asyncio.run(
            state.vault.discover_requests(
                state.owner, state.ws, state.product, state.info
            )
        )
    assert state.calls == []


def test_discovery_discards_result_if_owner_is_removed_during_network(state):
    original = state.factory

    def factory(**kwargs):
        provider = original(**kwargs)
        request = provider.list_requests

        async def demote(app_id):
            result = await request(app_id)
            state.accounts.set_member(state.owner, state.ws, state.editor, "owner")
            state.accounts.set_member(state.editor, state.ws, state.owner, "viewer")
            return result

        provider.list_requests = demote
        return provider

    state.vault.downloader_factory = factory
    with pytest.raises(PermissionDenied):
        asyncio.run(
            state.vault.discover_requests(
                state.owner, state.ws, state.product, state.info
            )
        )


def test_rotation_during_provider_construction_stops_before_network(state):
    connect(state)
    auth = authority(state)
    original = state.factory

    def rotated(**kwargs):
        provider = original(**kwargs)
        connect(state, expected_revision=1)
        return provider

    state.vault.downloader_factory = rotated
    with pytest.raises(ServiceError):
        asyncio.run(
            state.vault.jobs.discover(
                auth.downloader,
                state.ws,
                state.product,
                "apple",
                expected_binding_revision=1,
            )
        )
    assert state.calls == []


@pytest.mark.parametrize(
    "tamper",
    [
        "workspace",
        "app_id",
        "request_id",
        "report_id",
        "variant",
        "granularity",
        "key_id",
        "nonce",
    ],
)
def test_ciphertext_authenticates_all_binding_dimensions(state, tamper):
    connect(state)
    with state.service.db() as db:
        data = dict(state.vault._row(db, state.ws, state.product, "apple"))
    data[tamper] = b"x" * 12 if tamper == "nonce" else "different"
    with pytest.raises(AppleDownloadError, match="credential_configuration"):
        state.vault.keys.open(data)


def test_rewrap_missing_old_key_or_tampered_row_rolls_back_entire_batch(state):
    connect(state, source_id="a")
    connect(state, source_id="z")
    state.vault.keys = keys(
        "second", second=base64.urlsafe_b64encode(b"b" * 32).decode()
    )
    with state.service.db() as db:
        db.execute(
            "UPDATE app_store_credentials SET ciphertext=x'00' WHERE source_id='z'"
        )
    before = dump(state)
    with pytest.raises(AppleDownloadError):
        state.vault.rewrap(apply=True)
    assert dump(state) == before


def test_paused_source_rotation_preserves_pause_and_binding_identity(state):
    connect(state, variant="detailed", granularity="WEEKLY")
    state.vault.reports.set_enabled(state.ws, state.product, "apple", False)
    rotated = connect(
        state,
        expected_revision=1,
        variant=None,
        granularity=None,
        request_id=None,
        report_id=None,
    )
    assert rotated["source"]["enabled"] is False
    assert (
        rotated["source"]["variant"] == "detailed"
        and rotated["source"]["granularity"] == "WEEKLY"
    )
    before = dump(state)
    with pytest.raises(ServiceError):
        connect(
            state,
            expected_revision=2,
            report_id="different",
            variant="detailed",
            granularity="WEEKLY",
        )
    assert dump(state) == before


def test_owner_pause_resume_checks_both_revisions_and_requires_credentials(state):
    connect(state)
    paused = state.vault.set_enabled(
        state.owner,
        state.ws,
        state.product,
        "apple",
        False,
        expected_revision=1,
        expected_binding_revision=1,
    )
    assert not paused["source"]["enabled"] and paused["source"]["binding_revision"] == 2
    with pytest.raises(ServiceError):
        state.vault.set_enabled(
            state.owner,
            state.ws,
            state.product,
            "apple",
            True,
            expected_revision=1,
            expected_binding_revision=1,
        )
    with pytest.raises(PermissionDenied):
        state.vault.set_enabled(
            state.editor,
            state.ws,
            state.product,
            "apple",
            True,
            expected_revision=1,
            expected_binding_revision=2,
        )
    enabled = state.vault.set_enabled(
        state.owner,
        state.ws,
        state.product,
        "apple",
        True,
        expected_revision=1,
        expected_binding_revision=2,
    )
    assert enabled["source"]["enabled"] and enabled["source"]["binding_revision"] == 3
    state.vault.disconnect(
        state.owner, state.ws, state.product, "apple", expected_revision=1
    )
    with pytest.raises(ServiceError):
        state.vault.set_enabled(
            state.owner,
            state.ws,
            state.product,
            "apple",
            True,
            expected_revision=2,
            expected_binding_revision=4,
        )


def test_competing_rotations_have_one_winner_and_one_source_epoch(state):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    connect(state)
    barrier = Barrier(2)

    def rotate():
        barrier.wait()
        try:
            return connect(state, expected_revision=1)["credential_revision"]
        except ServiceError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(lambda _: rotate(), range(2)))
    assert result.count(2) == 1 and result.count("conflict") == 1
    assert authority(state).binding_revision == 2


def test_same_keys_are_required_to_restore_encrypted_source(state, tmp_path):
    connect(state)
    path = tmp_path / "restore.sqlite"
    with state.service.db() as original, sqlite3.connect(path) as backup:
        original.backup(backup)
    restored = Service(path, "https://api.example.test")
    restored_accounts = Accounts(restored)
    vault = AppleConnections(
        restored_accounts, keys(), downloader_factory=state.factory
    )
    auth = vault.worker_source(state.ws, state.product, "apple")
    assert asyncio.run(
        auth.downloader.list_instances(
            app_id=APP,
            request_id="request-1",
            report_id="report-1",
            variant="standard",
            granularity="DAILY",
        )
    )
    vault.keys = AppleCredentialKeys.from_config(
        dict(
            active_key="other",
            keys={"other": base64.urlsafe_b64encode(b"b" * 32).decode()},
        )
    )
    with pytest.raises(AppleDownloadError):
        asyncio.run(
            auth.downloader.list_instances(
                app_id=APP,
                request_id="request-1",
                report_id="report-1",
                variant="standard",
                granularity="DAILY",
            )
        )


@pytest.mark.parametrize(
    "schema_change",
    [
        ("PRIMARY KEY(product_id,source_id),", ""),
        ("nonce BLOB", "nonce TEXT"),
        ("workspace TEXT NOT NULL", "workspace TEXT"),
        (
            "REFERENCES app_store_sources(product_id,source_id)",
            "REFERENCES app_store_sources(source_id,product_id)",
        ),
    ],
)
def test_conflicting_custody_schema_fails_without_new_apple_tables(
    state, tmp_path, schema_change
):
    with state.service.db() as db:
        sql = db.execute(
            "SELECT sql FROM sqlite_master WHERE name='app_store_credentials'"
        ).fetchone()[0]
    service = Service(tmp_path / "conflict.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    assert schema_change[0] in sql
    with service.db() as db:
        db.execute(sql.replace(*schema_change))
    with pytest.raises(sqlite3.DatabaseError):
        AppleConnections(accounts, keys())
    with service.db() as db:
        assert [
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name LIKE 'app_store_%'"
            )
        ] == ["app_store_credentials"]


def test_read_only_construction_and_wrong_provider_keyring_never_initialize(
    state, tmp_path
):
    from fpmeasure.play_connections import CredentialKeys

    service = Service(tmp_path / "default.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    AppleConnections(accounts, keys(), initialize=False)
    with pytest.raises(ValueError):
        AppleConnections(accounts, CredentialKeys("first", {"first": b"a" * 32}))
    with service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'app_store_%'"
            ).fetchall()
            == []
        )


def test_missing_request_selection_does_not_fall_back_to_listing_requests(state):
    with pytest.raises(ServiceError):
        asyncio.run(
            state.vault.discover_reports(
                state.owner, state.ws, state.product, state.info, None
            )
        )
    assert state.calls == []


def test_keyring_extraction_retains_existing_google_ciphertext_contract():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    from fpmeasure.play_connections import CredentialKeys

    # Original Google v1 context, independently assembled in its persisted order.
    aad = (
        b'["fpmeasure-provider-v1","google_play","service_account","ws",'
        b'"product","play",1,"first","com.example.app","bucket"]'
    )
    plain = b'{"type":"service_account","client_email":"fixture@example.test"}'
    nonce = b"n" * 12
    ciphertext = AESGCM(b"a" * 32).encrypt(nonce, plain, aad)
    legacy = dict(
        workspace="ws",
        product_id="product",
        source_id="play",
        revision=1,
        key_id="first",
        package_name="com.example.app",
        bucket="bucket",
        nonce=nonce,
        ciphertext=ciphertext,
    )
    assert CredentialKeys("first", {"first": b"a" * 32}).open(legacy) == json.loads(
        plain
    )
