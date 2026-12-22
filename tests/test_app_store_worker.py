"""Same-volume Apple scheduling with synthetic provider data and real SQLite."""

import base64
import json
import sqlite3
import threading
import time

import pytest
from starlette.testclient import TestClient
from test_app_store_connections import connect
from test_app_store_connections import state as state

from fpmeasure.app_store_worker import AppleRuntime, AppleWorkerConfig, read_status
from fpmeasure.connectors.app_store_download import AppleDownloadError
from fpmeasure.server import create_app


def worker(s, **changes):
    return AppleRuntime.from_connections(
        s.vault,
        **(
            dict(interval_seconds=60, discovery_seconds=60, max_sources=2, max_jobs=2)
            | changes
        ),
    )


def status(s, source="apple"):
    with s.service.db() as db:
        return read_status(db, s.product, source, now=s.now[0])


def test_one_cycle_discovers_imports_and_reports_distinct_worker_and_discovery_state(
    state,
):
    connect(state)
    w = worker(state)
    assert status(state)["worker"]["state"] == "not_configured"
    result = w.step()
    assert result["attempted"] == 1 and result["discovered"] == 1
    observed = status(state)
    assert observed["worker"]["state"] == "waiting"
    assert observed["discovery"]["state"] == "ready"
    assert observed["discovery"]["instance_count"] == 1
    assert observed["discovery"]["last_success_at"] == state.now[0]
    assert {"complete", "data_through", "installs", "owner_hash"}.isdisjoint(observed)
    assert (
        state.vault.reports.read_period(state.ws, state.product, "apple", "2026-10-30")[
            "rows"
        ][0]["count"]
        == 10
    )
    calls = len(state.calls)
    assert w.step()["attempted"] == 0 and len(state.calls) == calls
    w.stop()
    assert status(state)["worker"]["state"] == "stopped"


def test_global_budget_and_fairness_include_empty_or_failing_sources(state):
    for source in ("a", "b", "c"):
        connect(state, source_id=source, request_id=source)
    original = state.factory

    def factory(**kwargs):
        provider = original(**kwargs)
        listing = provider.list_instances

        async def discover(**selection):
            if selection["request_id"] == "a":
                state.calls.append(("unavailable", "a"))
                raise AppleDownloadError("permission")
            if selection["request_id"] == "b":
                state.calls.append(("empty", "b"))
                return []
            return await listing(**selection)

        provider.list_instances = discover
        return provider

    state.vault.downloader_factory = factory
    w = worker(state, max_sources=1, max_jobs=1)
    for _ in range(3):
        result = w.step()
        assert result["attempted"] <= 1 and result["selected"] <= 1
    assert status(state, "a")["discovery"]["error_code"] == "permission"
    assert status(state, "b")["discovery"]["instance_count"] == 0
    assert status(state, "c")["discovery"]["state"] == "ready"
    assert (
        state.vault.reports.read_period(state.ws, state.product, "c", "2026-10-30")[
            "rows"
        ][0]["count"]
        == 10
    )
    w.stop()


def test_live_owner_blocks_competitor_and_stale_owner_cannot_overwrite_state(state):
    connect(state)
    first, second = worker(state), worker(state)
    first.step()
    assert second.step()["status"] == "standby"
    state.now[0] += AppleRuntime.LEASE_SECONDS + 1
    assert status(state)["worker"]["state"] == "stale"
    assert second.step()["status"] == "batch_finished"
    before = status(state)
    first.stop()
    assert status(state) == before
    second.stop()


def test_replacement_runtime_fences_report_even_with_valid_job_lease(state):
    connect(state)
    w = worker(state)
    original = state.factory

    def factory(**kwargs):
        provider = original(**kwargs)
        fetch = provider.fetch

        async def stolen(**selection):
            result = await fetch(**selection)
            with state.service.db() as db:
                db.execute("UPDATE app_store_worker SET owner_hash='replacement'")
            return result

        provider.fetch = stolen
        return provider

    state.vault.downloader_factory = factory
    assert w.step()["status"] == "standby"
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0
        assert (
            db.execute("SELECT state FROM app_store_sync_jobs").fetchone()[0]
            == "running"
        )
    w.stop()


def test_replacement_runtime_fences_discovery_enqueue_and_success_status(state):
    connect(state)
    w = worker(state)
    original = state.factory

    def factory(**kwargs):
        provider = original(**kwargs)
        listing = provider.list_instances

        async def stolen(**selection):
            result = await listing(**selection)
            with state.service.db() as db:
                db.execute("UPDATE app_store_worker SET owner_hash='replacement'")
            return result

        provider.list_instances = stolen
        return provider

    state.vault.downloader_factory = factory
    assert w.step()["status"] == "standby"
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_sync_jobs").fetchone()[0] == 0
    assert status(state)["discovery"]["last_success_at"] is None
    w.stop()


def test_rotation_restarts_discovery_immediately_without_reusing_stale_status(state):
    connect(state)
    w = worker(state, discovery_seconds=86400)
    w.step()
    assert status(state)["discovery"]["last_success_at"] is not None
    connect(state, expected_revision=1)
    assert status(state)["discovery"]["state"] == "pending"
    assert status(state)["discovery"]["last_success_at"] is None
    assert w.step()["discovered"] == 1
    state.vault.disconnect(
        state.owner, state.ws, state.product, "apple", expected_revision=2
    )
    calls = len(state.calls)
    assert w.step()["selected"] == 0
    assert len(state.calls) == calls
    assert status(state)["discovery"]["state"] == "disconnected"
    w.stop()


def test_transient_discovery_failure_has_persisted_backoff_and_keeps_old_report(state):
    connect(state)
    w = worker(state)
    w.step()
    old = state.vault.reports.read_period(
        state.ws, state.product, "apple", "2026-10-30"
    )
    original = state.factory

    def failing(**kwargs):
        provider = original(**kwargs)

        async def failed(**selection):
            state.calls.append(("failure",))
            raise AppleDownloadError("transport", retryable=True)

        provider.list_instances = failed
        return provider

    state.vault.downloader_factory = failing
    state.now[0] += 60
    w.step()
    observed = status(state)["discovery"]
    assert observed["state"] == "error" and observed["error_code"] == "transport"
    assert observed["last_success_at"] == state.now[0] - 60
    calls = len(state.calls)
    w.stop()
    w = worker(state)
    w.step()
    assert len(state.calls) == calls
    assert (
        state.vault.reports.read_period(state.ws, state.product, "apple", "2026-10-30")
        == old
    )
    state.vault.downloader_factory = original
    state.now[0] += 60
    assert w.step()["discovered"] == 1
    w.stop()


def test_stop_during_fetch_drains_current_job_only(state):
    connect(state)
    entered, release = threading.Event(), threading.Event()
    original = state.factory

    def factory(**kwargs):
        provider = original(**kwargs)
        listing, fetch = provider.list_instances, provider.fetch

        async def two(**selection):
            return await listing(**selection) + [
                dict(
                    instance_id="later",
                    processing_date="2026-11-02",
                    granularity="DAILY",
                )
            ]

        async def blocked(**selection):
            entered.set()
            assert release.wait(3)
            return await fetch(**selection)

        provider.list_instances, provider.fetch = two, blocked
        return provider

    state.vault.downloader_factory = factory
    w = worker(state)
    w.start()
    try:
        assert entered.wait(3)
        assert w.stop(timeout=0.01) is False
        assert status(state)["worker"]["state"] == "stopping"
    finally:
        release.set()
        assert w.stop(timeout=3)
    assert len([c for c in state.calls if c[0] == "fetch"]) == 1
    assert status(state)["worker"]["state"] == "stopped"
    with state.service.db() as db:
        assert [
            tuple(r)
            for r in db.execute(
                "SELECT instance_id,state FROM app_store_sync_jobs ORDER BY instance_id"
            )
        ] == [("instance-1", "succeeded"), ("later", "queued")]


def test_recurring_thread_discovers_without_http_requests_and_keeps_idle_heartbeat(
    state,
):
    connect(state)
    w = worker(state)
    w.interval = 0.02
    w.HEARTBEAT_SECONDS = 0.005
    done = threading.Event()
    original = w.step
    cycles = []

    def cycle():
        result = original()
        cycles.append(result)
        if len(cycles) == 1:
            state.now[0] += 61
        elif result.get("discovered"):
            done.set()
        return result

    w.step = cycle
    w.start()
    try:
        assert done.wait(3)
    finally:
        assert w.stop(timeout=3)
    assert len([c for c in state.calls if c[0] == "instances"]) >= 2
    assert len([c for c in state.calls if c[0] == "fetch"]) == 1


def test_service_lifespan_runs_apple_and_existing_worker_and_stops_both(state):
    connect(state)
    apple = worker(state)
    events = []

    class OtherWorker:
        service = state.service

        def start(self):
            events.append("start")

        def stop(self):
            events.append("stop")

    with TestClient(
        create_app(
            state.service,
            {"fixture-key-long": state.ws},
            worker=OtherWorker(),
            workers=[apple],
        )
    ):
        deadline = time.monotonic() + 3
        while (
            status(state)["worker"]["state"] != "waiting"
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert status(state)["worker"]["state"] == "waiting"
    assert events == ["start", "stop"] and not apple.is_alive()


@pytest.mark.parametrize(
    "changes",
    [
        dict(interval_seconds=True),
        dict(interval_seconds=0),
        dict(max_sources=0),
        dict(max_jobs=101),
        dict(discovery_seconds=59),
    ],
)
def test_invalid_config_does_not_initialize_runtime_tables(state, changes):
    with pytest.raises(ValueError):
        worker(state, **changes)
    with state.service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='app_store_worker'"
            ).fetchone()
            is None
        )


def test_encryption_config_is_explicit_and_default_construction_is_inactive(state):
    with pytest.raises(ValueError):
        AppleWorkerConfig.from_config({})
    config = AppleWorkerConfig.from_config(
        {
            "encryption": {
                "active_key": "first",
                "keys": {"first": "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="},
            }
        }
    )
    assert config.interval_seconds == 300 and config.keys is not None
    assert "YWFh" not in repr(config)
    w = worker(state)
    assert not w.is_alive()
    with state.service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='app_store_worker'"
            ).fetchone()
            is None
        )


def test_database_replacement_is_rejected_without_creating_runtime_in_new_file(
    state, tmp_path
):
    w = worker(state)
    replacement = tmp_path / "other.sqlite"
    sqlite3.connect(replacement).close()
    replacement.replace(state.service.db_path)
    assert w.step()["error_code"] == "configuration"
    with sqlite3.connect(state.service.db_path) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []


def test_partial_worker_startup_failure_cleans_up_every_started_worker(state):
    events = []

    class Worker:
        service = state.service

        def __init__(self, name):
            self.name = name

        def start(self):
            events.append("start " + self.name)
            if self.name == "second":
                raise RuntimeError("startup failed")

        def stop(self):
            events.append("stop " + self.name)

    with pytest.raises(ExceptionGroup) as failure:
        with TestClient(
            create_app(
                state.service,
                {"fixture-key-long": state.ws},
                workers=[Worker("first"), Worker("second")],
            )
        ):
            pytest.fail("Failed startup yielded an application")
    assert isinstance(failure.value.exceptions[0], RuntimeError)
    assert str(failure.value.exceptions[0]) == "startup failed"
    assert events == ["start first", "start second", "stop second", "stop first"]


def apple_config():
    return {
        "encryption": {
            "active_key": "first",
            "keys": {"first": base64.urlsafe_b64encode(b"a" * 32).decode()},
        },
        "interval_seconds": 60,
        "discovery_seconds": 60,
        "max_sources": 1,
        "max_jobs": 1,
    }


def runtime_config(s):
    return dict(
        db_path=s.service.db_path,
        public_url=s.service.public_url,
        credentials={"fixture-legacy-key": s.ws},
        browser=dict(
            issuer="https://id.example.test",
            client_id="fixture",
            client_secret="fixture",
            app_origin="https://app.example.test",
            application_key="fixture-app-key-at-least-32-characters",
        ),
        customer_app_store=apple_config(),
    )


@pytest.mark.parametrize("invalid", ["keys", "browser"])
def test_main_rejects_invalid_apple_configuration_before_browser_accounts(
    state, monkeypatch, invalid
):
    import sys

    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.server import main

    cfg = runtime_config(state)
    if invalid == "keys":
        cfg["customer_app_store"] = {}
    else:
        cfg.pop("browser")
    monkeypatch.setattr(
        BrowserAPI,
        "from_config",
        lambda *a, **k: pytest.fail(
            "Invalid configuration reached browser construction"
        ),
    )
    monkeypatch.setattr(sys, "argv", ["fpmeasure-server"])
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps(cfg))
    with pytest.raises(ValueError, match="App Store"):
        main()


@pytest.mark.parametrize("with_google", [False, True])
def test_main_activates_customer_apple_worker_with_same_accounts_and_stops_it(
    state, monkeypatch, with_google
):
    import sys

    import uvicorn

    from fpmeasure.app_store_connections import AppleConnections
    from fpmeasure.browser_api import BrowserAPI
    from fpmeasure.server import main

    connect(state)
    original = AppleConnections.__init__

    def initialize(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.downloader_factory = state.factory
        self.clock = lambda: state.now[0]

    monkeypatch.setattr(AppleConnections, "__init__", initialize)
    original_browser = BrowserAPI.from_config

    def browser(*args, **kwargs):
        result = original_browser(*args, **kwargs)
        assert result.apple_connections.accounts is result.accounts
        if with_google:
            assert result.play_connections.accounts is result.accounts
        return result

    monkeypatch.setattr(BrowserAPI, "from_config", browser)

    def serve(app, **kwargs):
        with TestClient(app):
            deadline = time.monotonic() + 3
            while (
                status(state)["worker"]["state"] != "waiting"
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            assert status(state)["worker"]["state"] == "waiting"
            assert status(state)["discovery"]["state"] == "ready"
            assert (
                state.vault.reports.read_period(
                    state.ws, state.product, "apple", "2026-10-30"
                )["rows"][0]["count"]
                == 10
            )

    monkeypatch.setattr(uvicorn, "run", serve)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-server"])
    cfg = runtime_config(state)
    if with_google:
        cfg["customer_google_play"] = {"encryption": apple_config()["encryption"]}
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps(cfg))
    main()
    assert status(state)["worker"]["state"] == "stopped"
    if with_google:
        with state.service.db() as db:
            assert (
                db.execute(
                    "SELECT state FROM provider_workers WHERE name='google_play'"
                ).fetchone()[0]
                == "stopped"
            )


def test_slow_discovery_reserves_cycle_time_for_imports(state, monkeypatch):
    from types import SimpleNamespace

    import fpmeasure.app_store_worker as module

    for source in ("a", "b", "c"):
        connect(state, source_id=source, request_id=source)
    elapsed = [0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    original = state.factory

    def factory(**kwargs):
        provider = original(**kwargs)
        listing = provider.list_instances

        async def slow(**selection):
            elapsed[0] += 61
            return await listing(**selection)

        provider.list_instances = slow
        return provider

    state.vault.downloader_factory = factory
    w = worker(state, max_sources=3, max_jobs=1)
    w.CYCLE_SECONDS = 100
    try:
        for _ in range(3):
            assert w.step()["attempted"] == 1
        with state.service.db() as db:
            assert (
                db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0]
                == 3
            )
    finally:
        w.stop()


def test_retry_from_known_instance_progresses_when_new_discovery_fails(state):
    connect(state)
    original = state.factory
    first_fetch = [True]
    discovery_failed = [False]

    def factory(**kwargs):
        provider = original(**kwargs)
        fetch, listing = provider.fetch, provider.list_instances

        async def retry(**selection):
            if first_fetch[0]:
                first_fetch[0] = False
                raise AppleDownloadError("transport", retryable=True)
            return await fetch(**selection)

        async def discover(**selection):
            if discovery_failed[0]:
                raise AppleDownloadError("transport", retryable=True)
            return await listing(**selection)

        provider.fetch, provider.list_instances = retry, discover
        return provider

    state.vault.downloader_factory = factory
    w = worker(state)
    try:
        assert w.step()["results"][0]["status"] == "retry"
        state.now[0] += 60
        discovery_failed[0] = True
        assert w.step()["results"][0]["status"] == "succeeded"
        assert status(state)["discovery"]["state"] == "error"
    finally:
        w.stop()


def test_job_budget_is_fair_across_sources_when_all_discovery_is_ready(state):
    for source in ("a", "b", "c"):
        connect(state, source_id=source, request_id=source)
    w = worker(state, max_sources=3, max_jobs=1)
    try:
        completed = [w.step()["results"][0]["source_id"] for _ in range(3)]
        assert completed == ["a", "b", "c"]
    finally:
        w.stop()


def test_runtime_lease_expiring_inside_import_rolls_back_rows_receipts_and_job(
    state, monkeypatch
):
    connect(state)
    w = worker(state)
    original = w.jobs._require_lease
    calls = [0]

    def expire(db, lease):
        calls[0] += 1
        # After the before-write check, advance only the runtime lease expiry;
        # the job lease remains valid throughout this transaction.
        value = original(db, lease)
        if calls[0] == 2:
            db.execute("UPDATE app_store_worker SET lease_until=0")
        return value

    monkeypatch.setattr(w.jobs, "_require_lease", expire)
    try:
        result = w.step()
        assert result["results"][0]["status"] == "lease_lost"
        with state.service.db() as db:
            assert (
                db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0]
                == 0
            )
            assert db.execute("SELECT count(*) FROM app_store_rows").fetchone()[0] == 0
            assert (
                db.execute("SELECT state FROM app_store_sync_jobs").fetchone()[0]
                == "running"
            )
            assert (
                db.execute("SELECT lease_until FROM app_store_worker").fetchone()[0]
                > state.now[0]
            )
    finally:
        w.stop()


@pytest.mark.parametrize("table", ["app_store_worker", "app_store_sync_state"])
def test_incompatible_runtime_schema_rolls_back_activation(state, table):
    with state.service.db() as db:
        db.execute(f"CREATE TABLE {table} (existing TEXT)")
        db.execute(f"INSERT INTO {table} VALUES ('preserved')")
    w = worker(state)
    assert w.step() == dict(status="error", error_code="storage")
    with state.service.db() as db:
        assert db.execute(f"SELECT * FROM {table}").fetchone()[0] == "preserved"
        assert (
            len(
                db.execute(
                    "SELECT name FROM sqlite_master WHERE name IN "
                    "('app_store_worker','app_store_sync_state')"
                ).fetchall()
            )
            == 1
        )


def test_backup_restore_recovers_discovery_without_redownloading_success(
    state, tmp_path
):
    from test_app_store_connections import keys

    from fpmeasure.accounts import Accounts
    from fpmeasure.app_store_connections import AppleConnections
    from fpmeasure.service import Service

    connect(state)
    first = worker(state)
    first.step()
    backup = tmp_path / "restored.sqlite"
    with state.service.db() as db, sqlite3.connect(backup) as copy:
        db.backup(copy)
    first.stop()
    restored = Service(backup, state.service.public_url)
    vault = AppleConnections(
        Accounts(restored),
        keys(),
        clock=lambda: state.now[0],
        downloader_factory=state.factory,
    )
    second = AppleRuntime.from_connections(
        vault, interval_seconds=60, discovery_seconds=60
    )
    try:
        assert second.step()["status"] == "standby"
        state.now[0] += 181
        assert second.step()["discovered"] == 1
        assert len([c for c in state.calls if c[0] == "fetch"]) == 1
        with restored.db() as db:
            assert (
                read_status(db, state.product, "apple", now=state.now[0])["discovery"][
                    "state"
                ]
                == "ready"
            )
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        second.stop()


def test_default_http_service_does_not_activate_apple_tables(tmp_path):
    from fpmeasure.service import Service

    service = Service(tmp_path / "default.sqlite", "https://api.example.test")
    with TestClient(create_app(service, {"fixture-key-long": "fixture"})):
        with service.db() as db:
            assert (
                db.execute(
                    "SELECT name FROM sqlite_master WHERE name LIKE 'app_store_%'"
                ).fetchall()
                == []
            )


def test_idle_heartbeat_retains_ownership_without_new_cycles(state):
    connect(state)
    first, second = worker(state), worker(state)
    first.HEARTBEAT_SECONDS = 0.005
    observed = threading.Event()
    original = first._heartbeat
    heartbeats = [0]

    def heartbeat():
        # Only advance simulated time after the first cycle finishes.
        if status(state)["worker"]["state"] == "waiting":
            state.now[0] += 60
            heartbeats[0] += 1
        original()
        if heartbeats[0] >= 4:
            observed.set()

    first._heartbeat = heartbeat
    first.start()
    try:
        assert observed.wait(3)
        assert second.step()["status"] == "standby"
        assert len([c for c in state.calls if c[0] == "instances"]) == 1
    finally:
        assert first.stop(timeout=3)
        second.stop()


def test_service_rejects_duplicate_worker_and_different_database(state, tmp_path):
    from types import SimpleNamespace

    from fpmeasure.service import Service

    w = worker(state)
    with pytest.raises(ValueError, match="once"):
        create_app(state.service, {"fixture-key-long": state.ws}, worker=w, workers=[w])
    foreign = SimpleNamespace(
        service=Service(tmp_path / "foreign.sqlite", state.service.public_url)
    )
    with pytest.raises(ValueError, match="same|this service"):
        create_app(state.service, {"fixture-key-long": state.ws}, workers=[foreign])
