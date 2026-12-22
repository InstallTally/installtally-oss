"""Durable single-object jobs over real SQLite; network adapters are fixture inputs."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from types import SimpleNamespace

import pytest

from fpmeasure.connectors.google_play_download import DownloadedReport, DownloadError
from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import LeaseLost, SyncJobs

PACKAGE = "com.example.orbit"
BUCKET = "pubsite_prod_rev_1234567890"
DATA = (
    "Date,Package name,Country,Store listing acquisitions,"
    "Store listing visitors,Store listing conversion rate\n"
    "2026-10-01,com.example.orbit,UK,12,120,0.1\n"
).encode("utf-16")


@pytest.fixture
def state(tmp_path):
    clock = [1_800_000_000]
    service = Service(tmp_path / "jobs.sqlite", "https://api.example.test")
    product = service.create_product(
        "owner", "orbit", "Orbit", android_package=PACKAGE
    )["id"]
    other = service.create_product(
        "foreign", "orbit", "Foreign", android_package=PACKAGE
    )["id"]
    reports = StoreReports(service, clock=lambda: clock[0])
    reports.bind_google_play("owner", product, "play", PACKAGE, BUCKET)
    reports.bind_google_play("foreign", other, "play", PACKAGE, BUCKET)
    jobs = SyncJobs(reports, clock=lambda: clock[0])
    return SimpleNamespace(
        clock=clock,
        service=service,
        reports=reports,
        jobs=jobs,
        product=product,
        other=other,
    )


def enqueue(s, **changes):
    return s.jobs.enqueue(
        **(
            dict(
                workspace="owner",
                product_id=s.product,
                source_id="play",
                months=["2026-10"],
                breakdowns=["country"],
            )
            | changes
        )
    )


def claim(s, **changes):
    return s.jobs.claim(
        **(dict(workspace="owner", product_id=s.product, source_id="play") | changes)
    )


def listing(s, **changes):
    return s.jobs.list_jobs(
        **(dict(workspace="owner", product_id=s.product, source_id="play") | changes)
    )


def downloaded(s, **changes):
    return DownloadedReport(
        **(
            dict(
                data=DATA,
                generation="900",
                object_updated_at="2026-11-01T12:00:00Z",
                retrieved_at=s.clock[0],
            )
            | changes
        )
    )


def snapshot(s):
    return s.reports.read_snapshot("owner", s.product, "play", "2026-10", "country")


def dump(s):
    with s.service.db() as db:
        return "\n".join(db.iterdump())


def test_enqueue_is_scoped_idempotent_and_metadata_contains_no_lease_or_bucket(state):
    s = state
    first = enqueue(
        s, months=["2026-10", "2026-09"], breakdowns=["country", "traffic_source"]
    )
    assert len(first) == 4
    assert enqueue(s)[0]["id"] in {row["id"] for row in first}
    assert len(listing(s)) == 4
    for row in first:
        assert row["state"] == "queued" and row["attempts"] == 0
        assert "lease_hash" not in row and "bucket" not in row
    with pytest.raises(ServiceError):
        enqueue(s, workspace="foreign")
    with pytest.raises(ServiceError):
        listing(s, workspace="foreign")
    assert listing(s, workspace="foreign", product_id=s.other) == []


def test_invalid_batch_does_not_partially_enqueue(state):
    before = dump(state)
    for changes in (
        {"months": ["2026-10", "bad"]},
        {"months": []},
        {"breakdowns": ["country", "all"]},
        {"months": ["2026-10", "2026-10"]},
        {"force": "true"},
        {"max_attempts": 0},
        {"max_attempts": True},
        {"refresh_after": 0},
    ):
        with pytest.raises(ServiceError):
            enqueue(state, **changes)
        assert dump(state) == before


def test_one_worker_claims_and_proof_is_only_hashed_in_database(state):
    enqueue(state)
    barrier = Barrier(2)

    def worker(_):
        barrier.wait()
        return claim(state)

    with ThreadPoolExecutor(max_workers=2) as pool:
        leases = list(pool.map(worker, range(2)))
    lease = next(item for item in leases if item is not None)
    assert sum(item is not None for item in leases) == 1
    assert lease.token not in repr(lease)
    assert lease.token not in dump(state)
    assert lease.bucket not in repr(lease)
    assert listing(state)[0]["state"] == "running"
    assert listing(state)[0]["attempts"] == 1


def test_success_and_report_commit_in_one_transaction(state):
    enqueue(state)
    lease = claim(state)
    result = state.jobs.complete(lease, downloaded(state))
    assert result["status"] == "created"
    assert snapshot(state)["rows"][0]["acquisitions"] == 12
    job = listing(state)[0]
    assert job["state"] == "succeeded" and job["result_revision"] == 1
    assert job["last_success_at"] == state.clock[0]
    assert job["error_code"] is None and job["lease_until"] is None
    with pytest.raises(LeaseLost):
        state.jobs.complete(lease, downloaded(state))
    assert len(snapshot(state)["rows"]) == 1


def test_job_success_failure_rolls_back_snapshot_not_just_status(state):
    enqueue(state)
    lease = claim(state)
    with state.service.db() as db:
        db.execute("""CREATE TRIGGER reject_job_success
            BEFORE UPDATE ON provider_sync_jobs WHEN NEW.state='succeeded'
            BEGIN SELECT RAISE(ABORT,'fixture failure'); END""")
    with pytest.raises(sqlite3.DatabaseError):
        state.jobs.complete(lease, downloaded(state))
    assert listing(state)[0]["state"] == "running"
    assert (
        state.reports.checkpoint("owner", state.product, "play", "2026-10", "country")[
            "revision"
        ]
        == 0
    )


def test_expired_lease_and_late_worker_cannot_commit_or_fail_new_attempt(state):
    enqueue(state)
    old = claim(state)
    state.clock[0] += SyncJobs.LEASE_SECONDS
    assert listing(state)[0]["state"] == "lease_expired"
    with pytest.raises(LeaseLost):
        state.jobs.complete(old, downloaded(state))
    state.jobs = SyncJobs(state.reports, clock=lambda: state.clock[0])
    new = claim(state)
    assert new.id == old.id and new.token != old.token
    assert listing(state)[0]["attempts"] == 2
    assert state.jobs.fail(old, "network", retryable=True) is False
    with pytest.raises(LeaseLost):
        state.jobs.complete(old, downloaded(state))
    state.jobs.complete(new, downloaded(state))
    assert listing(state)[0]["state"] == "succeeded"


def test_expired_final_attempt_becomes_failed_instead_of_looping_forever(state):
    enqueue(state, max_attempts=1)
    claim(state)
    state.clock[0] += SyncJobs.LEASE_SECONDS
    assert claim(state) is None
    job = listing(state)[0]
    assert job["state"] == "failed" and job["error_code"] == "lease_expired"
    assert enqueue(state)[0]["state"] == "failed"
    assert enqueue(state, force=True)[0]["state"] == "queued"


def test_retry_backoff_is_persisted_bounded_and_not_reset_by_scheduler(state):
    enqueue(state)
    for attempt, delay in [(1, 60), (2, 300), (3, None)]:
        lease = claim(state)
        assert lease is not None
        assert state.jobs.fail(lease, "report_not_ready", retryable=True)
        job = listing(state)[0]
        assert job["attempts"] == attempt
        if delay is None:
            assert job["state"] == "failed"
            assert claim(state) is None
        else:
            assert job["state"] == "retry" and job["due_at"] == state.clock[0] + delay
            assert enqueue(state)[0]["due_at"] == job["due_at"]
            state.jobs = SyncJobs(state.reports, clock=lambda: state.clock[0])
            state.clock[0] += delay - 1
            assert claim(state) is None
            state.clock[0] += 1


def test_permanent_failure_stays_paused_until_explicit_force(state):
    enqueue(state)
    lease = claim(state)
    state.jobs.fail(lease, "permission_denied", retryable=False)
    state.clock[0] += 2 * 86400
    assert enqueue(state)[0]["state"] == "failed"
    assert claim(state) is None
    reset = enqueue(state, force=True)[0]
    assert reset["cycle"] == 2 and reset["attempts"] == 0
    assert claim(state) is not None


def test_unavailable_report_resumes_next_daily_cycle_without_tight_retry_loop(state):
    enqueue(state, max_attempts=1)
    state.jobs.fail(claim(state), "report_not_ready", retryable=True)
    finished = listing(state)[0]
    state.clock[0] += 86399
    assert enqueue(state, max_attempts=1)[0]["state"] == "failed"
    state.clock[0] += 1
    fresh = enqueue(state, max_attempts=1)[0]
    assert fresh["state"] == "queued" and fresh["cycle"] == finished["cycle"] + 1
    state.jobs.complete(claim(state), downloaded(state))
    assert snapshot(state)["rows"][0]["acquisitions"] == 12


def test_periodic_success_refresh_is_due_only_after_interval(state):
    enqueue(state)
    state.jobs.complete(claim(state), downloaded(state))
    first = listing(state)[0]
    state.clock[0] += 86399
    assert enqueue(state)[0]["state"] == "succeeded"
    state.clock[0] += 1
    again = enqueue(state)[0]
    assert again["id"] == first["id"] and again["cycle"] == 2
    assert again["last_success_at"] == first["last_success_at"]
    assert claim(state) is not None


def test_disable_and_reenable_do_not_revive_old_job_or_lease(state):
    enqueue(state)
    old = claim(state)
    state.reports.set_enabled("owner", state.product, "play", False)
    assert listing(state)[0]["state"] == "cancelled"
    assert claim(state) is None
    state.reports.set_enabled("owner", state.product, "play", True)
    assert claim(state) is None
    enqueue(state)
    new = claim(state)
    assert new.cycle == 2
    with pytest.raises(LeaseLost):
        state.jobs.complete(old, downloaded(state))
    state.jobs.complete(new, downloaded(state))
    assert snapshot(state)["rows"][0]["acquisitions"] == 12


def test_cancelled_source_result_never_commits_even_without_reclaim(state):
    enqueue(state)
    lease = claim(state)
    state.reports.set_enabled("owner", state.product, "play", False)
    with pytest.raises(ServiceError):
        state.jobs.complete(lease, downloaded(state))
    assert state.jobs.fail(lease, "source_changed", retryable=True)
    assert listing(state)[0]["state"] == "cancelled"
    with pytest.raises(ServiceError):
        snapshot(state)


def test_failed_new_cycle_retains_previous_success_without_claiming_fresh_data(state):
    enqueue(state)
    state.jobs.complete(claim(state), downloaded(state))
    old = snapshot(state)
    previous = listing(state)[0]["last_success_at"]
    state.clock[0] += 86400
    enqueue(state)
    state.jobs.fail(claim(state), "network", retryable=True)
    assert snapshot(state) == old
    assert listing(state)[0]["last_success_at"] == previous
    assert listing(state)[0]["state"] == "retry"


def test_forced_enqueue_never_steals_live_work_or_resets_attempts(state):
    enqueue(state)
    lease = claim(state)
    assert enqueue(state, force=True)[0]["state"] == "running"
    assert listing(state)[0]["attempts"] == 1
    state.jobs.complete(lease, downloaded(state))


def test_worker_handles_download_error_without_storing_provider_body(state):
    enqueue(state)

    class Provider:
        def fetch(self, **kwargs):
            raise DownloadError("provider_unavailable", retryable=True)

    result = state.jobs.run_one(Provider(), "owner", state.product, "play")
    assert result["status"] == "retry"
    assert listing(state)[0]["error_code"] == "provider_unavailable"

    class Unexpected:
        def fetch(self, **kwargs):
            raise RuntimeError("private-provider-body-token")

    state.clock[0] += 60
    result = state.jobs.run_one(Unexpected(), "owner", state.product, "play")
    assert result["status"] == "failed" and result["error_code"] == "internal"
    assert "private-provider-body-token" not in dump(state)


def test_worker_success_invalid_csv_and_partial_month_failures_are_independent(state):
    enqueue(state, months=["2026-09", "2026-10"])

    class Provider:
        def fetch(self, **kwargs):
            assert kwargs["bucket"] == BUCKET and kwargs["package_name"] == PACKAGE
            if kwargs["month"] == "2026-09":
                return downloaded(state, data=b"invalid csv")
            return downloaded(state)

    first = state.jobs.run_one(Provider(), "owner", state.product, "play")
    second = state.jobs.run_one(Provider(), "owner", state.product, "play")
    assert first["status"] == "failed" and first["error_code"] == "invalid_report"
    assert second["status"] == "succeeded"
    assert {row["state"] for row in listing(state)} == {"failed", "succeeded"}
    assert state.jobs.run_one(Provider(), "owner", state.product, "play") is None


def test_forged_lease_fields_cannot_redirect_commit_to_another_product(state):
    enqueue(state)
    lease = claim(state)
    forged = replace(lease, workspace="foreign", product_id=state.other)
    with pytest.raises(LeaseLost):
        state.jobs.complete(forged, downloaded(state))
    assert listing(state, workspace="foreign", product_id=state.other) == []
    assert state.reports.list_snapshots("foreign", state.other, "play") == []


def test_lease_cannot_be_rebased_to_bypass_source_revocation(state):
    enqueue(state)
    lease = claim(state)
    state.reports.set_enabled("owner", state.product, "play", False)
    state.reports.set_enabled("owner", state.product, "play", True)
    forged = replace(lease, binding_revision=3)
    with pytest.raises(LeaseLost):
        state.jobs.complete(forged, downloaded(state))
    assert (
        state.reports.checkpoint("owner", state.product, "play", "2026-10", "country")[
            "revision"
        ]
        == 0
    )


def test_worker_reports_its_own_success_even_when_scheduler_queues_next_cycle(
    state, monkeypatch
):
    enqueue(state)
    original = state.jobs.complete

    def complete_and_reschedule(lease, report):
        result = original(lease, report)
        enqueue(state, force=True)
        return result

    monkeypatch.setattr(state.jobs, "complete", complete_and_reschedule)

    class Provider:
        def fetch(self, **kwargs):
            return downloaded(state)

    outcome = state.jobs.run_one(Provider(), "owner", state.product, "play")
    assert outcome["status"] == "succeeded"
    assert listing(state)[0]["state"] == "queued"


def test_expiry_during_write_rolls_back_both_snapshot_and_success(state, monkeypatch):
    enqueue(state)
    lease = claim(state)
    original = state.service._audit

    def advance_after_report(db, workspace, product_id, operation):
        original(db, workspace, product_id, operation)
        if operation.startswith("provider_report."):
            state.clock[0] += SyncJobs.LEASE_SECONDS

    monkeypatch.setattr(state.service, "_audit", advance_after_report)
    with pytest.raises(LeaseLost):
        state.jobs.complete(lease, downloaded(state))
    assert (
        state.reports.checkpoint("owner", state.product, "play", "2026-10", "country")[
            "revision"
        ]
        == 0
    )
    assert listing(state)[0]["state"] == "lease_expired"


def test_permission_denial_explains_possible_delay_without_claiming_recovery(state):
    enqueue(state)
    state.jobs.fail(claim(state), 'permission_denied')
    job = listing(state)[0]
    assert job['state'] == 'failed'
    assert job['error_code'] == 'permission_denied'
    guidance = job['guidance']
    assert 'may take time' in guidance
    assert 'not proof' in guidance
    assert 'force=true' in guidance
    assert 'No automatic retry' in guidance
    enqueue(state, force=True)
    assert 'guidance' not in listing(state)[0]
