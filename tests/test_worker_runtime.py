"""Same-volume recurring worker ownership, lifecycle and truthful source status."""

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from fpmeasure.connectors.google_play_download import DownloadedReport
from fpmeasure.server import create_app
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_worker import ConfigurationError, prepare
from fpmeasure.worker_runtime import RuntimeWorker, read_status


@pytest.fixture
def setup(tmp_path):
    clock = [int(time.time())]
    service = Service(tmp_path / "runtime.sqlite", "https://api.example.test")
    product = service.create_product(
        "owner", "orbit", "Orbit", android_package="com.example.orbit"
    )["id"]
    config = {
        "version": 1,
        "db_path": service.db_path,
        "public_url": service.public_url,
        "max_jobs": 2,
        "sources": [
            {
                "workspace": "owner",
                "product_id": product,
                "source_id": "play",
                "package_name": "com.example.orbit",
                "bucket": "pubsite_prod_rev_123",
                "credentials_file": str(tmp_path / "private-key.json"),
                "months_back": 1,
                "breakdowns": ["country"],
            }
        ],
    }
    path = tmp_path / "worker.json"
    calls = []

    def fetch(**selection):
        calls.append(selection)
        data = (
            "Date,Package name,Country,Store listing acquisitions,"
            "Store listing visitors,Store listing conversion rate\n"
            f"{selection['month']}-01,com.example.orbit,PL,1,10,0.1\n"
        ).encode()
        return DownloadedReport(data, "1", "2026-11-01T00:00:00Z", clock[0])

    downloader = SimpleNamespace(fetch=fetch)

    def save():
        path.write_text(json.dumps(config))
        path.chmod(0o600)

    save()

    def loader(path):
        return prepare(path, now=clock[0], downloader_factory=lambda p: downloader)

    return SimpleNamespace(
        service=service,
        product=product,
        path=path,
        config=config,
        save=save,
        clock=clock,
        calls=calls,
        downloader=downloader,
        loader=loader,
    )


def worker(s, **changes):
    return RuntimeWorker.from_config(
        s.service,
        {"config_file": str(s.path), "interval_seconds": 60} | changes,
        loader=s.loader,
        clock=lambda: s.clock[0],
    )


def status(s):
    with s.service.db() as db:
        return read_status(db, s.product, "play", now=s.clock[0])


def dump(s):
    with s.service.db() as db:
        return "\n".join(db.iterdump())


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"config_file": "relative.json"},
        {"config_file": "/missing", "interval_seconds": True},
        {"config_file": "/missing", "interval_seconds": 0},
        {"config_file": "/missing", "unexpected": True},
    ],
)
def test_invalid_activation_does_not_touch_schemas_or_network(setup, config):
    s = setup
    before = dump(s)
    with pytest.raises(ConfigurationError):
        RuntimeWorker.from_config(s.service, config, loader=s.loader)
    assert dump(s) == before and not s.calls


def test_different_database_or_public_origin_is_rejected_before_writes(setup, tmp_path):
    s = setup
    before = dump(s)
    plan = s.loader(s.path)
    other = tmp_path / "other.sqlite"
    sqlite3.connect(other).close()
    for changed in (
        replace(plan, db_path=other),
        replace(plan, public_url="https://other.example.test"),
    ):
        with pytest.raises(ConfigurationError):
            RuntimeWorker.from_config(
                s.service, {"config_file": str(s.path)}, loader=lambda p: changed
            )
        assert dump(s) == before


def test_default_api_start_has_no_worker_schema_or_claim_of_running_work(setup):
    s = setup
    before = dump(s)
    with TestClient(
        create_app(s.service, {"fixture-legacy-key": "owner"}),
        base_url=s.service.public_url,
    ):
        assert status(s)["state"] == "not_configured"
    assert dump(s) == before and not s.calls


def test_one_cycle_imports_and_reports_waiting_but_never_claims_data_freshness(setup):
    s = setup
    w = worker(s)
    assert status(s)["state"] == "not_configured"
    result = w.step()
    assert result["attempted"] == 1
    assert status(s)["state"] == "waiting"
    assert status(s)["next_run_at"] == s.clock[0] + 60
    assert status(s)["last_heartbeat_at"] == s.clock[0]
    assert "bucket" not in json.dumps(status(s)) and "owner_hash" not in json.dumps(
        status(s)
    )
    assert not {"data_through", "complete", "last_success_at"} & status(s).keys()
    reports = StoreReports(s.service)
    assert reports.list_snapshots("owner", s.product, "play")[0]["row_count"] == 1
    w.stop()
    assert status(s)["state"] == "stopped"


def test_live_owner_blocks_competitor_and_cannot_overwrite_replacement(
    setup,
):
    s = setup
    first, second = worker(s), worker(s)
    first.step()
    assert second.step()["status"] == "standby"
    assert len(s.calls) == 1
    s.clock[0] += RuntimeWorker.LEASE_SECONDS + 1
    assert status(s)["state"] == "stale"
    second.step()
    before = status(s)
    first.stop()
    assert status(s) == before
    second.stop()


def test_changed_month_and_rotated_config_are_reloaded_each_cycle(setup):
    s = setup
    w = worker(s)
    w.step()
    s.clock[0] += 35 * 86400
    w.step()
    assert len({c["month"] for c in s.calls}) == 2
    s.config["sources"][0]["source_id"] = "replacement"
    s.save()
    w.step()
    assert status(s)["state"] == "not_configured"
    w.stop()


def test_invalid_reloaded_configuration_is_visible_and_preserves_last_report(setup):
    s = setup
    w = worker(s)
    w.step()
    before = StoreReports(s.service).list_snapshots("owner", s.product, "play")
    s.path.write_text('{"private_key":"do-not-log",bad}')
    result = w.step()
    assert result["status"] == "error"
    observed = status(s)
    assert observed["state"] == "error" and observed["error_code"] == "configuration"
    assert "do-not-log" not in json.dumps(result) + json.dumps(observed)
    assert StoreReports(s.service).list_snapshots("owner", s.product, "play") == before
    s.save()
    w.step()
    assert status(s)["state"] == "waiting"
    w.stop()


def test_lifespan_starts_worker_and_shutdown_stops_it_without_production_io(setup):
    s = setup
    w = worker(s)
    with TestClient(
        create_app(s.service, {"fixture-legacy-key": "owner"}, worker=w),
        base_url=s.service.public_url,
    ):
        deadline = time.monotonic() + 3
        while status(s)["state"] != "waiting" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert status(s)["state"] == "waiting" and len(s.calls) == 1
    assert status(s)["state"] == "stopped" and not w.is_alive()


def test_shutdown_during_fetch_reports_stopping_then_drains_current_attempt_only(setup):
    s = setup
    s.config["sources"][0]["months_back"] = 2
    s.save()
    entered, release = threading.Event(), threading.Event()
    fetch = s.downloader.fetch

    def blocked(**selection):
        entered.set()
        assert release.wait(4)
        return fetch(**selection)

    s.downloader.fetch = blocked
    w = worker(s)
    w.start()
    try:
        assert entered.wait(3)
        assert w.stop(timeout=0.01) is False
        assert status(s)["state"] == "stopping"
    finally:
        release.set()
        assert w.stop(timeout=3)
    assert len(s.calls) == 1 and status(s)["state"] == "stopped"


def test_recurring_loop_refreshes_without_an_http_request(setup):
    s = setup
    w = worker(s)
    # Accelerate only the test instance; production config still requires >=60s.
    w.interval = 0.02
    finished = threading.Event()
    step = w.step

    def twice():
        result = step()
        if len(s.calls) == 1:
            s.clock[0] += 86401  # next cycle's daily refresh is due
        else:
            finished.set()
        return result

    w.step = twice
    w.start()
    try:
        assert finished.wait(3)
    finally:
        w.stop(timeout=3)
    assert len(s.calls) >= 2


def test_idle_heartbeat_keeps_ownership_between_polls(setup):
    s = setup
    w = worker(s)
    w.HEARTBEAT_SECONDS = 0.01
    w.start()
    try:
        deadline = time.monotonic() + 3
        while status(s)["state"] != "waiting" and time.monotonic() < deadline:
            time.sleep(0.005)
        s.clock[0] += 100
        while (
            status(s)["last_heartbeat_at"] != s.clock[0] and time.monotonic() < deadline
        ):
            time.sleep(0.005)
        assert status(s)["last_heartbeat_at"] == s.clock[0]
        s.clock[0] += 100
        assert status(s)["state"] == "waiting"
    finally:
        w.stop(timeout=3)


def test_lost_runtime_lease_starts_no_further_jobs_and_cannot_commit_expired_job(setup):
    s = setup
    s.config["sources"][0]["months_back"] = 2
    s.save()
    w = worker(s)
    fetch = s.downloader.fetch

    def too_late(**selection):
        result = fetch(**selection)
        s.clock[0] += RuntimeWorker.LEASE_SECONDS + 1
        return result

    s.downloader.fetch = too_late
    assert w.step()["status"] == "standby"
    assert len(s.calls) == 1 and status(s)["state"] == "stale"
    assert StoreReports(s.service).list_snapshots("owner", s.product, "play") == []


def test_worker_for_another_service_cannot_be_attached_to_app(setup, tmp_path):
    s = setup
    other = Service(tmp_path / "other.sqlite", s.service.public_url)
    before = dump(s)
    with pytest.raises(ValueError, match="Worker"):
        create_app(other, {"fixture-legacy-key": "owner"}, worker=worker(s))
    assert dump(s) == before


def test_start_revalidates_private_configuration_before_schema_or_thread(setup):
    s = setup
    w = worker(s)
    before = dump(s)
    s.path.write_text("broken")
    with pytest.raises(ConfigurationError):
        w.start()
    assert not w.is_alive() and dump(s) == before


def test_configured_source_keeps_observation_during_the_next_batch(setup, monkeypatch):
    import fpmeasure.worker_runtime as runtime

    s = setup
    w = worker(s)
    w.step()
    seen = []
    batch = runtime.run_batch

    def observe(*args, **kwargs):
        seen.append(status(s)["state"])
        return batch(*args, **kwargs)

    monkeypatch.setattr(runtime, "run_batch", observe)
    w.step()
    w.stop()
    assert seen == ["running"]


def test_runtime_entrypoint_activates_only_explicit_worker_configuration(
    setup, monkeypatch
):
    import sys

    import uvicorn

    from fpmeasure.server import main

    s = setup
    constructor = RuntimeWorker.from_config
    seen = []

    def configured(service, config):
        seen.append(config)
        return constructor(service, config, loader=s.loader, clock=lambda: s.clock[0])

    def serve(app, **options):
        with TestClient(app, base_url=s.service.public_url):
            deadline = time.monotonic() + 3
            while status(s)["state"] != "waiting" and time.monotonic() < deadline:
                time.sleep(0.01)
            assert status(s)["state"] == "waiting"

    activation = {"config_file": str(s.path), "interval_seconds": 60}
    monkeypatch.setattr(RuntimeWorker, "from_config", configured)
    monkeypatch.setattr(uvicorn, "run", serve)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-server"])
    monkeypatch.setenv(
        "FPMEASURE_RUNTIME_JSON",
        json.dumps(
            {
                "db_path": s.service.db_path,
                "public_url": s.service.public_url,
                "credentials": {"fixture-legacy-key": "owner"},
                "google_play_worker": activation,
            }
        ),
    )
    main()
    assert seen == [activation] and len(s.calls) == 1
    assert status(s)["state"] == "stopped"


def test_simultaneous_start_elects_one_worker_and_fetches_each_object_once(setup):
    s = setup
    barrier = threading.Barrier(2)
    simultaneous = [False]

    def load(path):
        plan = s.loader(path)
        if simultaneous[0]:
            barrier.wait(3)
        return plan

    config = {"config_file": str(s.path)}
    first = RuntimeWorker.from_config(
        s.service, config, loader=load, clock=lambda: s.clock[0]
    )
    second = RuntimeWorker.from_config(
        s.service, config, loader=load, clock=lambda: s.clock[0]
    )
    simultaneous[0] = True
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(w.step) for w in (first, second)]
        results = [f.result(timeout=5) for f in futures]
    assert sorted(r["status"] for r in results) == ["batch_finished", "standby"]
    assert len(s.calls) == 1 and status(s)["state"] == "waiting"
    first.stop()
    second.stop()


def test_invalid_activation_fails_before_optional_account_configuration(
    setup, monkeypatch
):
    import sys

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.server import main

    s = setup
    before = dump(s)

    def forbidden(*args):
        pytest.fail("Account configuration must not run for an invalid worker")

    monkeypatch.setattr(BrowserAPI, "from_config", forbidden)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-server"])
    monkeypatch.setenv(
        "FPMEASURE_RUNTIME_JSON",
        json.dumps(
            {
                "db_path": s.service.db_path,
                "public_url": s.service.public_url,
                "credentials": {"fixture-legacy-key": "owner"},
                "browser": {},
                "google_play_worker": {"config_file": "relative.json"},
            }
        ),
    )
    with pytest.raises(ConfigurationError):
        main()
    assert dump(s) == before and not s.calls
