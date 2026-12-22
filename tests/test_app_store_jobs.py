"""Durable Apple instance jobs: synthetic provider, real SQLite transactions."""

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace

import pytest
from test_app_store_reports import APP, payload, row

from fpmeasure.app_store_jobs import AppleJobs, LeaseLost
from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.connectors.app_store import parse_download_instance
from fpmeasure.connectors.app_store_download import (
    AppleDownloadError,
    DownloadedInstance,
)
from fpmeasure.service import Service, ServiceError


@pytest.fixture
def state(tmp_path):
    now = [1_800_000_000]
    service = Service(tmp_path / "jobs.sqlite", "https://api.example.test")
    product = service.create_product("owner", "orbit", "Orbit", ios_app_id=APP)["id"]
    foreign = service.create_product("foreign", "orbit", "Other", ios_app_id=APP)["id"]
    reports = AppStoreReports(service, clock=lambda: now[0])
    for workspace, product_id in [("owner", product), ("foreign", foreign)]:
        reports.bind(workspace, product_id, "apple", APP, "request-1", "report-1")
    jobs = AppleJobs(reports, clock=lambda: now[0])
    return SimpleNamespace(
        now=now,
        service=service,
        reports=reports,
        jobs=jobs,
        product=product,
        foreign=foreign,
    )


def instance(identity="instance-1", day="2026-11-01"):
    return dict(instance_id=identity, processing_date=day, granularity="DAILY")


def enqueue(s, **changes):
    return s.jobs.enqueue(
        **(
            dict(
                workspace="owner",
                product_id=s.product,
                source_id="apple",
                instances=[instance()],
                expected_binding_revision=1,
            )
            | changes
        )
    )


def claim(s):
    return s.jobs.claim("owner", s.product, "apple")


def listing(s, **kwargs):
    return s.jobs.list_jobs("owner", s.product, "apple", **kwargs)["jobs"]


def downloaded(s, *, identity="instance-1", day="2026-11-01", count="10"):
    segments = {"part-1": payload([row(**{"Counts": count})])}
    report = parse_download_instance(
        segments,
        app_id=APP,
        instance_id=identity,
        expected_segment_ids=["part-1"],
        processing_date=day,
    )
    return DownloadedInstance(report, s.now[0], segments)


def period(s):
    return s.reports.read_period("owner", s.product, "apple", "2026-10-30")


def dump(s):
    with s.service.db() as db:
        return "\n".join(db.iterdump())


def test_enqueue_persists_exact_instances_and_does_not_repeat_success(state):
    first = enqueue(state)
    assert enqueue(state) == first
    assert first[0]["processing_date"] == "2026-11-01"
    assert first[0]["state"] == "queued"
    state.jobs = AppleJobs(state.reports, clock=lambda: state.now[0])
    lease = claim(state)
    assert lease.instance_id == "instance-1"
    assert lease.token not in repr(lease) + dump(state) + json.dumps(listing(state))
    state.jobs.complete(lease, downloaded(state))
    assert period(state)["rows"][0]["count"] == 10
    before = period(state)
    state.now[0] += 86400
    assert enqueue(state)[0]["state"] == "succeeded"
    assert claim(state) is None
    assert period(state) == before


def test_concurrent_claimers_cannot_share_an_attempt(state):
    enqueue(state)
    barrier = Barrier(2)

    def take():
        barrier.wait()
        return claim(state)

    with ThreadPoolExecutor(max_workers=2) as pool:
        leases = list(pool.map(lambda _: take(), range(2)))
    assert sum(lease is not None for lease in leases) == 1
    assert listing(state)[0]["attempts"] == 1


def test_expired_lease_recovery_rejects_old_worker_and_forged_lease(state):
    enqueue(state)
    old = claim(state)
    state.now[0] += AppleJobs.LEASE_SECONDS
    assert listing(state)[0]["state"] == "lease_expired"
    state.jobs = AppleJobs(state.reports, clock=lambda: state.now[0])
    new = claim(state)
    assert new.id == old.id and new.token != old.token and new.attempt == 2
    for forged in [
        old,
        replace(new, token=old.token),
        replace(new, workspace="foreign", product_id=state.foreign),
        replace(new, processing_date="2026-11-02"),
    ]:
        with pytest.raises(LeaseLost):
            state.jobs.complete(forged, downloaded(state))
    assert not state.jobs.fail(old, "transport", retryable=True)
    state.jobs.complete(new, downloaded(state))


def test_job_success_and_period_replacement_rollback_together(state):
    enqueue(state)
    lease = claim(state)
    with state.service.db() as db:
        db.executescript(
            """CREATE TRIGGER fail_success BEFORE UPDATE OF state
               ON app_store_sync_jobs WHEN NEW.state='succeeded'
               BEGIN SELECT RAISE(ABORT,'synthetic failure'); END;"""
        )
    with pytest.raises(sqlite3.DatabaseError):
        state.jobs.complete(lease, downloaded(state))
    assert listing(state)[0]["state"] == "running"
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM app_store_periods").fetchone()[0] == 0


def test_expiry_during_report_write_rolls_back_receipt_and_job(state, monkeypatch):
    enqueue(state)
    lease = claim(state)
    audit = state.service._audit

    def advance(db, workspace, product_id, operation):
        audit(db, workspace, product_id, operation)
        if operation.startswith("app_store.imported:"):
            state.now[0] += AppleJobs.LEASE_SECONDS

    monkeypatch.setattr(state.service, "_audit", advance)
    with pytest.raises(LeaseLost):
        state.jobs.complete(lease, downloaded(state))
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0


def test_backoff_survives_restart_and_scheduler_cannot_reset_attempts(state):
    enqueue(state)
    for attempt, delay in [(1, 60), (2, 300), (3, None)]:
        lease = claim(state)
        assert lease.attempt == attempt
        assert state.jobs.fail(lease, "segment_unavailable", retryable=True)
        job = listing(state)[0]
        assert enqueue(state)[0] == job
        if delay is None:
            assert job["state"] == "failed"
            assert claim(state) is None
        else:
            assert job["state"] == "retry" and job["due_at"] == state.now[0] + delay
            state.jobs = AppleJobs(state.reports, clock=lambda: state.now[0])
            state.now[0] += delay - 1
            assert claim(state) is None
            state.now[0] += 1


def test_final_attempt_crash_exhausts_without_endless_reclaims(state):
    enqueue(state, max_attempts=1)
    claim(state)
    state.now[0] += AppleJobs.LEASE_SECONDS
    assert claim(state) is None
    assert listing(state)[0]["state"] == "failed"
    assert listing(state)[0]["error_code"] == "lease_expired"
    assert enqueue(state)[0]["state"] == "failed"
    assert enqueue(state, force=True)[0]["cycle"] == 2
    assert claim(state).attempt == 1


def test_forcing_running_work_does_not_steal_or_reset_it(state):
    enqueue(state)
    lease = claim(state)
    assert enqueue(state, force=True)[0]["state"] == "running"
    assert listing(state)[0]["attempts"] == 1
    state.jobs.complete(lease, downloaded(state))
    before = period(state)
    enqueue(state, force=True)
    state.now[0] += 1
    state.jobs.complete(claim(state), downloaded(state))
    assert listing(state)[0]["state"] == "succeeded"
    assert listing(state)[0]["result"]["status"] == "unchanged"
    assert period(state) == before


def test_revocation_blocks_old_work_and_new_discovery_requires_current_epoch(state):
    enqueue(state)
    old = claim(state)
    state.reports.set_enabled("owner", state.product, "apple", False)
    assert listing(state)[0]["state"] == "cancelled"
    assert claim(state) is None
    state.reports.set_enabled("owner", state.product, "apple", True)
    assert claim(state) is None
    with pytest.raises(ServiceError):
        enqueue(state)
    with pytest.raises(ServiceError):
        state.jobs.complete(old, downloaded(state))
    enqueue(state, expected_binding_revision=3)
    current = claim(state)
    assert current.cycle == 2
    with pytest.raises(LeaseLost):
        state.jobs.complete(replace(old, binding_revision=3), downloaded(state))
    state.jobs.complete(current, downloaded(state))


def test_archive_or_foreign_workspace_cannot_enqueue_read_or_commit(state):
    with pytest.raises(ServiceError):
        enqueue(state, workspace="foreign")
    with pytest.raises(ServiceError):
        state.jobs.list_jobs("foreign", state.product, "apple")
    enqueue(state)
    lease = claim(state)
    state.service.archive_product("owner", state.product)
    with pytest.raises(ServiceError):
        state.jobs.complete(lease, downloaded(state))
    assert state.jobs.fail(lease, "invalid_report")
    with state.service.db() as db:
        assert (
            db.execute("SELECT state FROM app_store_sync_jobs").fetchone()[0]
            == "cancelled"
        )


def test_conflicting_instance_date_fails_whole_enqueue_batch(state):
    enqueue(state)
    before = dump(state)
    with pytest.raises(ServiceError):
        enqueue(state, instances=[instance("other"), instance(day="2026-11-02")])
    assert dump(state) == before


@pytest.mark.parametrize(
    "instances",
    [
        None,
        [instance(), instance()],
        [instance() | {"granularity": "WEEKLY"}],
        [instance() | {"url": "private"}],
        [instance(day="2026-02-30")],
        [instance("../bad")],
        [instance(str(i)) for i in range(1001)],
    ],
)
def test_invalid_instance_selection_never_writes(state, instances):
    before = dump(state)
    with pytest.raises(ServiceError):
        enqueue(state, instances=instances)
    assert dump(state) == before


def test_empty_discovery_is_not_a_zero_report(state):
    assert enqueue(state, instances=[]) == []
    assert listing(state) == []
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_periods").fetchone()[0] == 0


def test_job_pages_have_stable_date_and_id_cursor(state):
    enqueue(
        state, instances=[instance("a"), instance("b"), instance("c", "2026-11-02")]
    )
    first = state.jobs.list_jobs("owner", state.product, "apple", limit=2)
    second = state.jobs.list_jobs(
        "owner", state.product, "apple", limit=2, before=first["next_before"]
    )
    assert [j["instance_id"] for j in first["jobs"] + second["jobs"]] == ["c", "b", "a"]
    assert second["next_before"] is None
    assert "lease_hash" not in json.dumps(first)


def test_late_correction_and_older_instance_jobs_preserve_processing_order(state):
    enqueue(state, instances=[instance("new", "2026-11-02")])
    state.jobs.complete(
        claim(state), downloaded(state, identity="new", day="2026-11-02", count="12")
    )
    enqueue(state)
    state.jobs.complete(claim(state), downloaded(state))
    assert period(state)["rows"][0]["count"] == 12
    assert {j["state"] for j in listing(state)} == {"succeeded"}


def test_worker_classifies_safe_errors_and_does_not_store_provider_body(state):
    enqueue(state)

    class Provider:
        async def fetch(self, **kwargs):
            raise AppleDownloadError("segment_unavailable", retryable=True)

    assert (
        asyncio.run(
            state.jobs.run_one(
                Provider(), "owner", state.product, "apple", expected_binding_revision=1
            )
        )["status"]
        == "retry"
    )
    state.now[0] += 60

    class Unexpected:
        async def fetch(self, **kwargs):
            raise RuntimeError("private-provider-body-and-token")

    outcome = asyncio.run(
        state.jobs.run_one(
            Unexpected(), "owner", state.product, "apple", expected_binding_revision=1
        )
    )
    assert outcome["status"] == "failed" and outcome["error_code"] == "internal"
    assert "private-provider-body-and-token" not in dump(state)


def test_discovery_uses_bound_identity_and_fences_mid_discovery_revoke(state):
    class Provider:
        async def list_instances(self, **kwargs):
            assert kwargs == dict(
                app_id=APP,
                request_id="request-1",
                report_id="report-1",
                variant="standard",
                granularity="DAILY",
            )
            state.reports.set_enabled("owner", state.product, "apple", False)
            state.reports.set_enabled("owner", state.product, "apple", True)
            return [instance()]

    with pytest.raises(ServiceError):
        asyncio.run(
            state.jobs.discover(
                Provider(), "owner", state.product, "apple", expected_binding_revision=1
            )
        )
    assert listing(state) == []


def test_worker_download_and_atomic_success(state):
    class Provider:
        async def list_instances(self, **kwargs):
            return [instance()]

        async def fetch(self, **kwargs):
            assert kwargs == dict(
                app_id=APP,
                request_id="request-1",
                report_id="report-1",
                instance_id="instance-1",
                variant="standard",
                granularity="DAILY",
            )
            return downloaded(state)

    provider = Provider()
    asyncio.run(
        state.jobs.discover(
            provider, "owner", state.product, "apple", expected_binding_revision=1
        )
    )
    assert (
        asyncio.run(
            state.jobs.run_one(
                provider, "owner", state.product, "apple", expected_binding_revision=1
            )
        )["status"]
        == "succeeded"
    )
    assert (
        asyncio.run(
            state.jobs.run_one(
                provider, "owner", state.product, "apple", expected_binding_revision=1
            )
        )
        is None
    )
    assert period(state)["rows"][0]["count"] == 10


def test_mismatched_downloaded_instance_or_processing_date_never_imports(state):
    enqueue(state)
    lease = claim(state)
    for report in [
        downloaded(state, identity="other"),
        downloaded(state, day="2026-11-02"),
    ]:
        with pytest.raises(ServiceError):
            state.jobs.complete(lease, report)
    assert listing(state)[0]["state"] == "running"
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0


def test_claim_does_not_block_other_async_work(state, monkeypatch):
    from threading import Event

    enqueue(state)
    original = state.jobs.claim
    ready, observed = Event(), []

    def slow(*args, **kwargs):
        observed.append(ready.wait(0.5))
        return original(*args, **kwargs)

    class Provider:
        async def fetch(self, **kwargs):
            return downloaded(state)

    async def release():
        await asyncio.sleep(0.1)
        ready.set()

    async def scenario():
        await asyncio.gather(
            state.jobs.run_one(
                Provider(), "owner", state.product, "apple", expected_binding_revision=1
            ),
            release(),
        )

    monkeypatch.setattr(state.jobs, "claim", slow)
    asyncio.run(scenario())
    assert observed == [True]


@pytest.mark.parametrize(
    "schema_change",
    [
        ("id TEXT NOT NULL PRIMARY KEY", "id TEXT NOT NULL"),
        ("instance_id TEXT NOT NULL", "instance_id INTEGER NOT NULL"),
        (
            "attempts INTEGER NOT NULL CHECK(attempts>=0)",
            "attempts INTEGER CHECK(attempts>=0)",
        ),
        ("UNIQUE(product_id,source_id,instance_id),", ""),
        (
            "REFERENCES app_store_sources(product_id,source_id)",
            "REFERENCES app_store_sources(source_id,product_id)",
        ),
    ],
)
def test_incompatible_job_schema_is_rejected_without_new_indexes(state, schema_change):
    with state.service.db() as db:
        sql = db.execute(
            "SELECT sql FROM sqlite_master WHERE name='app_store_sync_jobs'"
        ).fetchone()[0]
        assert schema_change[0] in sql
        db.execute("DROP TABLE app_store_sync_jobs")
        db.execute(sql.replace(*schema_change))
    with pytest.raises(sqlite3.DatabaseError):
        AppleJobs(state.reports)
    with state.service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='app_store_sync_due'"
            ).fetchone()
            is None
        )


def test_credential_errors_never_retry_even_if_caller_requests_it(state):
    enqueue(state)
    state.jobs.fail(claim(state), "authentication", retryable=True)
    assert listing(state)[0]["state"] == "failed"
    enqueue(state, force=True)
    state.jobs.fail(claim(state), "private-provider-error", retryable=True)
    assert listing(state)[0]["error_code"] == "internal"
    assert "private-provider-error" not in dump(state)


def test_cancellation_during_network_recovers_only_after_lease_expiry(state):
    enqueue(state)

    class Provider:
        async def fetch(self, **kwargs):
            raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            state.jobs.run_one(
                Provider(), "owner", state.product, "apple", expected_binding_revision=1
            )
        )
    assert listing(state)[0]["state"] == "running"
    assert claim(state) is None
    state.now[0] += AppleJobs.LEASE_SECONDS
    assert claim(state).attempt == 2


def test_receipt_replay_does_not_mark_expired_lease_success(state):
    enqueue(state)
    state.jobs.complete(claim(state), downloaded(state))
    before = period(state)
    enqueue(state, force=True)
    lease = claim(state)
    state.now[0] += AppleJobs.LEASE_SECONDS
    with pytest.raises(LeaseLost):
        state.jobs.complete(lease, downloaded(state))
    assert period(state) == before


def test_real_signed_http_fixture_discovery_job_and_storage(state):
    from cryptography.hazmat.primitives.asymmetric import ec
    from test_app_store_download import conversation, downloader

    client, network = downloader(
        ec.generate_private_key(ec.SECP256R1()), conversation()[:3] + conversation()
    )
    asyncio.run(
        state.jobs.discover(
            client, "owner", state.product, "apple", expected_binding_revision=1
        )
    )
    result = asyncio.run(
        state.jobs.run_one(
            client, "owner", state.product, "apple", expected_binding_revision=1
        )
    )
    assert result["status"] == "succeeded"
    assert period(state)["rows"][0]["count"] == 10
    assert len(network.streams) == 8 and network.bodies == []


def test_queue_backup_restore_and_job_result_survive_restart(state, tmp_path):
    enqueue(state)
    path = tmp_path / "restored.sqlite"
    with state.service.db() as source, sqlite3.connect(path) as destination:
        source.backup(destination)
    service = Service(path, "https://api.example.test")
    reports = AppStoreReports(service)
    jobs = AppleJobs(reports, clock=lambda: state.now[0])
    lease = jobs.claim("owner", state.product, "apple")
    jobs.complete(lease, downloaded(state))
    assert (
        jobs.list_jobs("owner", state.product, "apple")["jobs"][0]["state"]
        == "succeeded"
    )
    assert listing(state)[0]["state"] == "queued"


@pytest.mark.parametrize("operation", ["discover", "run_one"])
def test_outdated_credential_authority_cannot_adopt_current_source_epoch(
    state, operation
):
    state.reports.set_enabled("owner", state.product, "apple", False)
    state.reports.set_enabled("owner", state.product, "apple", True)
    enqueue(state, expected_binding_revision=3)
    calls = []

    class OldCredential:
        async def list_instances(self, **kwargs):
            calls.append(kwargs)
            return [instance()]

        async def fetch(self, **kwargs):
            calls.append(kwargs)
            return downloaded(state)

    with pytest.raises(ServiceError, match="authority changed"):
        asyncio.run(
            getattr(state.jobs, operation)(
                OldCredential(),
                "owner",
                state.product,
                "apple",
                expected_binding_revision=1,
            )
        )
    assert calls == []
    assert listing(state)[0]["state"] == "queued"


def test_lease_lost_while_download_completes_cannot_replace_new_worker_result(state):
    enqueue(state)

    class SlowProvider:
        async def fetch(self, **kwargs):
            state.now[0] += AppleJobs.LEASE_SECONDS
            fresh = claim(state)
            state.jobs.complete(fresh, downloaded(state, count="12"))
            return downloaded(state, count="10")

    outcome = asyncio.run(
        state.jobs.run_one(
            SlowProvider(), "owner", state.product, "apple", expected_binding_revision=1
        )
    )
    assert outcome["status"] == "lease_lost"
    assert listing(state)[0]["state"] == "succeeded"
    assert period(state)["rows"][0]["count"] == 12


def test_worker_storage_failure_rolls_back_and_persists_retry(state):
    enqueue(state)
    with state.service.db() as db:
        db.execute("""CREATE TRIGGER fail_period BEFORE INSERT ON app_store_periods
                      BEGIN SELECT RAISE(ABORT,'synthetic storage failure'); END""")

    class Provider:
        async def fetch(self, **kwargs):
            return downloaded(state)

    result = asyncio.run(
        state.jobs.run_one(
            Provider(), "owner", state.product, "apple", expected_binding_revision=1
        )
    )
    assert result["status"] == "retry" and result["error_code"] == "storage"
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0
        db.execute("DROP TRIGGER fail_period")
    state.now[0] += 60
    assert (
        asyncio.run(
            state.jobs.run_one(
                Provider(), "owner", state.product, "apple", expected_binding_revision=1
            )
        )["status"]
        == "succeeded"
    )


def test_job_status_stays_bounded_for_large_correction_history(state):
    from datetime import date, timedelta

    enqueue(state)
    segments = {
        "part-1": payload(
            [
                row(**{"Date": (date(2020, 1, 1) + timedelta(days=i)).isoformat()})
                for i in range(1000)
            ]
        )
    }
    report = parse_download_instance(
        segments,
        app_id=APP,
        instance_id="instance-1",
        expected_segment_ids=["part-1"],
        processing_date="2026-11-01",
    )

    class Provider:
        async def fetch(self, **kwargs):
            return DownloadedInstance(report, state.now[0], segments)

    outcome = asyncio.run(
        state.jobs.run_one(
            Provider(), "owner", state.product, "apple", expected_binding_revision=1
        )
    )
    assert len(json.dumps(listing(state))) < 2048
    assert len(json.dumps(outcome)) < 2048
    with state.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM app_store_periods").fetchone()[0] == 1000
        )


def test_no_queue_or_report_tables_created_by_default_service(tmp_path):
    service = Service(tmp_path / "default.sqlite", "https://api.example.test")
    reports = AppStoreReports(service, initialize=False)
    AppleJobs(reports, initialize=False)
    with service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'app_store_%'"
            ).fetchall()
            == []
        )
