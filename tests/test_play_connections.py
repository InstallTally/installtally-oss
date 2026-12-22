"""Customer-owned credential custody, source fencing and actual recurring imports."""

import base64
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.connectors.google_play_download import (
    DownloadedReport,
    DownloadError,
    GooglePlayDownloader,
)
from fpmeasure.play_connections import CredentialKeys, PlayConnections
from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs
from fpmeasure.sync_worker import run_batch
from fpmeasure.worker_runtime import RuntimeWorker

PACKAGE = "com.example.orbit"
BUCKET = "pubsite_prod_rev_1234567890"


def keys(active="first", **extra):
    return CredentialKeys.from_config(
        {
            "active_key": active,
            "keys": {"first": base64.urlsafe_b64encode(b"a" * 32).decode(), **extra},
        }
    )


@pytest.fixture(scope="module")
def private_key():
    return (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


@pytest.fixture
def setup(tmp_path, private_key):
    service = Service(tmp_path / "connections.sqlite", "https://api.example.test")
    accounts = Accounts(service)
    owner, editor, viewer, outsider = [
        accounts._account_for_verified_identity("https://id.example.test", sub)["id"]
        for sub in ("owner", "editor", "viewer", "outsider")
    ]
    ws = accounts.create_workspace(owner, "Orbit")["id"]
    other = accounts.create_workspace(outsider, "Other")["id"]
    accounts.set_member(owner, ws, editor, "editor")
    accounts.set_member(owner, ws, viewer, "viewer")
    product = service.create_product(ws, "orbit", "Orbit", android_package=PACKAGE)[
        "id"
    ]
    foreign = service.create_product(other, "orbit", "Other", android_package=PACKAGE)[
        "id"
    ]
    info = {
        "type": "service_account",
        "client_email": "reader@fixture-project.iam.gserviceaccount.com",
        "private_key": private_key,
        "private_key_id": "key-1",
        "token_uri": "https://oauth2.googleapis.com/token",
        "project_id": "unused-secret-project",
        "client_x509_cert_url": "https://ignored.example.test",
    }
    calls = []
    clock = [int(time.time())]

    def factory(data):
        GooglePlayDownloader(data)  # actual validation/signing, no Google transport

        def fetch(**selection):
            calls.append((data, selection))
            body = (
                "Date,Package name,Country,Store listing acquisitions,"
                "Store listing visitors,Store listing conversion rate\n"
                f"{selection['month']}-01,{PACKAGE},PL,1,10,0.1\n"
            ).encode()
            return DownloadedReport(body, "1", "2026-11-01T00:00:00Z", clock[0])

        return SimpleNamespace(fetch=fetch)

    vault = PlayConnections(
        accounts, keys(), clock=lambda: clock[0], downloader_factory=factory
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
        info=info,
        vault=vault,
        clock=clock,
        calls=calls,
        factory=factory,
    )


def connect(s, **changes):
    args = {
        "account_id": s.owner,
        "workspace": s.ws,
        "product_id": s.product,
        "source_id": "play",
        "bucket": BUCKET,
        "credentials": s.info,
        "expected_revision": 0,
        "months_back": 1,
        "breakdowns": ["country"],
    }
    return s.vault.connect(**(args | changes))


def row(s, product=None):
    with s.service.db() as db:
        return dict(
            db.execute(
                "SELECT * FROM provider_credentials WHERE product_id=? AND source_id=?",
                (product or s.product, "play"),
            ).fetchone()
        )


def dump(s):
    with s.service.db() as db:
        return "\n".join(db.iterdump())


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"active_key": "missing", "keys": {}},
        {"active_key": "first", "keys": {"first": "short"}},
        {
            "active_key": "first",
            "keys": {"first": base64.urlsafe_b64encode(b"a" * 16).decode()},
        },
        {
            "active_key": "first",
            "keys": {"first": base64.urlsafe_b64encode(b"a" * 32).decode()},
            "extra": True,
        },
    ],
)
def test_invalid_encryption_configuration_is_safe(bad):
    with pytest.raises(ValueError) as error:
        CredentialKeys.from_config(bad)
    assert str(error.value) == "Invalid provider encryption configuration"


def test_connect_encrypts_only_needed_fields_and_makes_no_provider_request(setup):
    s = setup
    result = connect(s)
    stored = row(s)
    assert (
        result["credential_revision"] == 1
        and result["credential_state"] == "configured"
    )
    assert result["access_verification"] == "not_asserted"
    assert stored["ciphertext"] and len(stored["nonce"]) == 12
    assert not s.calls
    serialized = dump(s) + json.dumps(result) + repr(s.vault) + repr(s.vault.keys)
    for secret in (
        s.info["private_key"],
        s.info["client_email"],
        s.info["private_key_id"],
        "unused-secret-project",
    ):
        assert secret not in serialized
    assert s.vault.get(s.owner, s.ws, s.product, "play") == result


@pytest.mark.parametrize("role", ["editor", "viewer", "outsider"])
def test_only_current_workspace_owner_can_supply_replace_or_remove_credentials(
    setup, role
):
    s = setup
    before = dump(s)
    with pytest.raises(PermissionDenied):
        connect(s, account_id=getattr(s, role))
    assert dump(s) == before
    connect(s)
    for action in ("get", "disconnect"):
        with pytest.raises(PermissionDenied):
            getattr(s.vault, action)(
                getattr(s, role),
                s.ws,
                s.product,
                "play",
                **({"expected_revision": 1} if action == "disconnect" else {}),
            )
    assert row(s)["revision"] == 1


def test_product_identity_and_existing_operator_source_cannot_be_reassigned(setup):
    s = setup
    before = dump(s)
    with pytest.raises(ServiceError):
        connect(s, product_id=s.foreign)
    assert dump(s) == before
    StoreReports(s.service).bind_google_play(s.ws, s.product, "play", PACKAGE, BUCKET)
    with pytest.raises(ServiceError):
        connect(s)
    with s.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM provider_credentials").fetchone()[0] == 0
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"source_id": "../escape"},
        {"bucket": "https://attacker.invalid/report"},
        {"months_back": 0},
        {"months_back": True},
        {"breakdowns": ["country", "country"]},
        {"breakdowns": ["purchases"]},
        {"expected_revision": True},
        {"credentials": {"type": "authorized_user", "refresh_token": "secret"}},
    ],
)
def test_malformed_selection_or_credentials_leave_no_binding(setup, changes):
    s = setup
    before = dump(s)
    with pytest.raises(ServiceError) as error:
        connect(s, **changes)
    assert dump(s) == before and not s.calls
    assert "secret" not in str(error.value)


def test_membership_is_rechecked_after_local_key_validation(setup, monkeypatch):
    s = setup
    from fpmeasure import play_connections as module

    original = module.GooglePlayDownloader

    def changed(info, **kwargs):
        result = original(info, **kwargs)
        s.accounts.set_member(s.owner, s.ws, s.editor, "owner")
        s.accounts.set_member(s.editor, s.ws, s.owner, "viewer")
        return result

    monkeypatch.setattr(module, "GooglePlayDownloader", changed)
    with pytest.raises(PermissionDenied):
        connect(s)
    with s.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM provider_credentials").fetchone()[0] == 0
        )
        assert db.execute("SELECT count(*) FROM provider_sources").fetchone()[0] == 0


def test_sql_failure_rolls_back_binding_ciphertext_and_audit(setup):
    s = setup
    with s.service.db() as db:
        db.execute(
            "CREATE TRIGGER reject_credential BEFORE INSERT ON provider_credentials "
            "BEGIN SELECT RAISE(ABORT,'fixture'); END"
        )
    before = dump(s)
    with pytest.raises(sqlite3.DatabaseError):
        connect(s)
    assert dump(s) == before


def test_rotation_uses_compare_and_swap_and_fences_old_downloaders_and_jobs(setup):
    s = setup
    connect(s)
    plan = s.vault.worker_plan()
    reports = StoreReports(s.service)
    jobs = SyncJobs(reports)
    month = plan.sources[0].months[0]
    jobs.enqueue(s.ws, s.product, "play", [month], ["country"])
    lease = jobs.claim(s.ws, s.product, "play")
    previous = row(s)
    result = connect(
        s, expected_revision=1, credentials=s.info | {"private_key_id": "key-2"}
    )
    assert result["credential_revision"] == 2
    assert (
        row(s)["nonce"] != previous["nonce"]
        and row(s)["ciphertext"] != previous["ciphertext"]
    )
    with pytest.raises(ServiceError):
        connect(s, expected_revision=1)
    with pytest.raises(DownloadError) as error:
        plan.sources[0].downloader.fetch(
            bucket=BUCKET, package_name=PACKAGE, month=month, breakdown="country"
        )
    assert error.value.code == "source_changed" and not s.calls
    assert jobs.fail(lease, "network") is True
    assert jobs.list_jobs(s.ws, s.product, "play")[0]["state"] == "cancelled"
    assert (
        run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])["results"][0][
            "status"
        ]
        == "succeeded"
    )
    assert s.calls[0][0]["private_key_id"] == "key-2"


def test_disconnect_retains_reports_and_denies_stale_reconnect(
    setup,
):
    s = setup
    connect(s)
    run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])
    before = StoreReports(s.service).list_snapshots(s.ws, s.product, "play")
    result = s.vault.disconnect(s.owner, s.ws, s.product, "play", expected_revision=1)
    assert (
        result["credential_state"] == "disconnected"
        and result["credential_revision"] == 2
    )
    assert (
        row(s)["ciphertext"] is None
        and row(s)["nonce"] is None
        and row(s)["key_id"] is None
    )
    assert s.vault.worker_plan().sources == ()
    assert StoreReports(s.service).list_snapshots(s.ws, s.product, "play") == before
    with pytest.raises(ServiceError):
        connect(s, expected_revision=1)
    reconnected = connect(s, expected_revision=2)
    assert reconnected["source"]["enabled"] is False  # reconnect is not re-enable
    assert run_batch(s.vault.worker_plan())["attempted"] == 0


def test_rotation_during_fetch_cannot_publish_old_authority(setup):
    s = setup
    connect(s)
    factory = s.vault.downloader_factory

    def rotate(info):
        downloader = factory(info)

        def fetch(**selection):
            result = downloader.fetch(**selection)
            connect(s, expected_revision=1)
            return result

        return SimpleNamespace(fetch=fetch)

    s.vault.downloader_factory = rotate
    result = run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])
    assert result["results"][0]["status"] == "cancelled"
    assert StoreReports(s.service).list_snapshots(s.ws, s.product, "play") == []


def test_ciphertext_swap_fails_without_blocking_other_sources(
    setup,
):
    s = setup
    connect(s)
    connect(s, account_id=s.outsider, workspace=s.other, product_id=s.foreign)
    original = row(s)
    with s.service.db() as db:
        db.execute(
            "UPDATE provider_credentials SET ciphertext=?,nonce=? WHERE product_id=?",
            (original["ciphertext"], original["nonce"], s.foreign),
        )
    result = run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])
    assert sorted(r["status"] for r in result["results"]) == ["failed", "succeeded"]
    assert len(s.calls) == 1
    failed = next(r for r in result["results"] if r["status"] == "failed")
    assert failed["error_code"] == "configuration"
    assert StoreReports(s.service).list_snapshots(s.other, s.foreign, "play") == []


def test_ciphertext_tampering_and_wrong_keys_fail_closed(setup):
    s = setup
    connect(s)
    s.vault.keys = keys("second", second=base64.urlsafe_b64encode(b"b" * 32).decode())
    with s.service.db() as db:
        old = row(s)["ciphertext"]
        db.execute(
            "UPDATE provider_credentials SET ciphertext=?",
            (old[:-1] + bytes([old[-1] ^ 1]),),
        )
    result = run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])
    assert result["results"][0]["error_code"] == "configuration" and not s.calls


def test_encryption_rotation_is_bounded_atomic_and_does_not_change_provider_authority(
    setup,
):
    s = setup
    connect(s)
    connect(s, account_id=s.outsider, workspace=s.other, product_id=s.foreign)
    new_keys = keys("second", second=base64.urlsafe_b64encode(b"b" * 32).decode())
    s.vault.keys = new_keys
    before = dump(s)
    assert s.vault.rewrap(limit=1)["pending"] == 2
    assert dump(s) == before
    assert s.vault.rewrap(limit=1, apply=True)["rewrapped"] == 1
    assert s.vault.rewrap(limit=1, apply=True)["rewrapped"] == 1
    assert s.vault.rewrap()["pending"] == 0
    assert row(s)["revision"] == 1
    s.vault.keys = CredentialKeys.from_config(
        {
            "active_key": "second",
            "keys": {"second": base64.urlsafe_b64encode(b"b" * 32).decode()},
        }
    )
    result = run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])
    assert (
        all(r["status"] == "succeeded" for r in result["results"]) and len(s.calls) == 2
    )


def test_real_runtime_cycle_uses_stored_credentials_and_source_removal(setup):
    s = setup
    connect(s)
    runtime = RuntimeWorker.from_connections(s.vault, interval_seconds=60)
    try:
        assert runtime.step()["results"][0]["status"] == "succeeded"
        assert len(s.calls) == 1
        s.vault.disconnect(s.owner, s.ws, s.product, "play", expected_revision=1)
        assert runtime.step()["attempted"] == 0
    finally:
        runtime.stop()


def test_encrypted_authority_is_bound_to_immutable_report_bucket(setup):
    s = setup
    connect(s)
    with s.service.db() as db:
        db.execute(
            "UPDATE provider_sources SET bucket=? WHERE product_id=?",
            ("pubsite_prod_rev_999", s.product),
        )
    result = run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])
    assert result["results"][0]["status"] == "failed"
    assert result["results"][0]["error_code"] == "configuration" and not s.calls


def test_missing_or_wrong_encryption_key_never_contacts_provider(setup):
    s = setup
    connect(s)
    s.vault.keys = CredentialKeys.from_config(
        {
            "active_key": "first",
            "keys": {"first": base64.urlsafe_b64encode(b"z" * 32).decode()},
        }
    )
    result = run_batch(s.vault.worker_plan(), clock=lambda: s.clock[0])
    assert result["results"][0]["error_code"] == "configuration" and not s.calls
    s.vault.keys = CredentialKeys.from_config(
        {
            "active_key": "second",
            "keys": {"second": base64.urlsafe_b64encode(b"b" * 32).decode()},
        }
    )
    with pytest.raises(DownloadError):
        s.vault.rewrap(apply=True)
    assert row(s)["key_id"] == "first"


def test_failed_encryption_rotation_rolls_back_all_rewrapped_records(setup):
    s = setup
    connect(s)
    connect(s, account_id=s.outsider, workspace=s.other, product_id=s.foreign)
    with s.service.db() as db:
        last = db.execute(
            "SELECT product_id,ciphertext FROM provider_credentials "
            "ORDER BY product_id DESC LIMIT 1"
        ).fetchone()
        bad = last["ciphertext"][:-1] + bytes([last["ciphertext"][-1] ^ 1])
        db.execute(
            "UPDATE provider_credentials SET ciphertext=? WHERE product_id=?",
            (bad, last["product_id"]),
        )
    s.vault.keys = keys("second", second=base64.urlsafe_b64encode(b"b" * 32).decode())
    before = dump(s)
    with pytest.raises(DownloadError):
        s.vault.rewrap(apply=True)
    assert dump(s) == before


def test_encrypted_backup_restore_requires_separate_key_material(setup, tmp_path):
    s = setup
    connect(s)
    copy = tmp_path / "restored.sqlite"
    with s.service.db() as db, sqlite3.connect(copy) as target:
        db.backup(target)
    restored = Service(copy, s.service.public_url)
    vault = PlayConnections(Accounts(restored), keys(), downloader_factory=s.factory)
    assert vault.get(s.owner, s.ws, s.product, "play") == s.vault.get(
        s.owner, s.ws, s.product, "play"
    )
    assert run_batch(vault.worker_plan())["results"][0]["status"] == "succeeded"
    assert s.info["private_key"].encode() not in copy.read_bytes()


def test_credential_audit_identifies_actor_workspace_source_without_secrets(
    setup,
):
    s = setup
    connect(s)
    s.vault.disconnect(s.owner, s.ws, s.product, "play", expected_revision=1)
    with s.service.db() as db:
        events = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM account_audit "
                "WHERE operation LIKE 'provider_credentials.%' ORDER BY id"
            )
        ]
    assert len(events) == 2
    assert all(
        e["actor_id"] == s.owner
        and e["workspace_id"] == s.ws
        and e["subject_id"] == s.product + ":play"
        for e in events
    )
    assert s.info["client_email"] not in json.dumps(events)


def test_connection_capacity_cannot_disable_all_customers_worker(setup, monkeypatch):
    s = setup
    monkeypatch.setattr(PlayConnections, "MAX_CONNECTIONS", 2, raising=False)
    connect(s)
    connect(s, source_id="second")
    before = dump(s)
    with pytest.raises(ServiceError, match="capacity"):
        connect(s, source_id="third")
    assert dump(s) == before
    connect(s, expected_revision=1)  # rotation does not consume a new slot
    s.vault.disconnect(s.owner, s.ws, s.product, "second", expected_revision=1)
    connect(s, source_id="third")
    with pytest.raises(ServiceError, match="capacity"):
        connect(s, source_id="second", expected_revision=2)


def test_stored_sources_share_small_batches_fairly_across_cycles_and_restart(setup):
    s = setup
    for source in ("a", "b", "c"):
        connect(s, source_id=source, months_back=2)
    first = RuntimeWorker.from_connections(s.vault, interval_seconds=60, max_jobs=1)
    observed = []
    for _ in range(2):
        observed.append(first.step()["results"][0]["source_id"])
    first.stop()
    replacement = RuntimeWorker.from_connections(
        s.vault, interval_seconds=60, max_jobs=1
    )
    observed.append(replacement.step()["results"][0]["source_id"])
    replacement.stop()
    assert observed == ["a", "b", "c"]
