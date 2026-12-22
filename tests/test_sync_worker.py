"""Operator preflight must be read-only; explicit batches use durable jobs."""

import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from fpmeasure.connectors.google_play_download import DownloadedReport, DownloadError
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs
from fpmeasure.sync_worker import ConfigurationError, prepare, run_batch

PACKAGE = "com.example.orbit"
BUCKET = "pubsite_prod_rev_1234567890"
NOW = int(datetime(2026, 11, 2, tzinfo=UTC).timestamp())


class Downloader:
    def __init__(self):
        self.calls = []
        self.error = None

    def fetch(self, **selection):
        self.calls.append(selection)
        if self.error:
            raise self.error
        dimension = (
            "Country" if selection["breakdown"] == "country" else "Traffic source"
        )
        value = "GB" if dimension == "Country" else "Google Play search"
        data = (
            f"Date,Package name,{dimension},Store listing acquisitions,"
            "Store listing visitors,Store listing conversion rate\n"
            f"{selection['month']}-01,{PACKAGE},{value},12,120,0.1\n"
        ).encode()
        return DownloadedReport(data, "900", "2026-11-02T00:00:00Z", NOW)


@pytest.fixture
def setup(tmp_path):
    service = Service(tmp_path / "reports.sqlite", "https://api.example.test")
    product = service.create_product(
        "owner", "orbit", "Orbit", android_package=PACKAGE
    )["id"]
    foreign = service.create_product(
        "foreign", "orbit", "Foreign", android_package=PACKAGE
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
                "package_name": PACKAGE,
                "bucket": BUCKET,
                "credentials_file": str(tmp_path / "private-key.json"),
                "months_back": 3,
                "breakdowns": ["country"],
            }
        ],
    }
    path = tmp_path / "worker.json"
    downloader = Downloader()

    def save():
        path.write_text(json.dumps(config))
        path.chmod(0o600)

    save()
    return SimpleNamespace(
        service=service,
        product=product,
        foreign=foreign,
        config=config,
        path=path,
        downloader=downloader,
        save=save,
        factory=lambda path: downloader,
    )


def dump(s):
    with sqlite3.connect(s.service.db_path) as db:
        return "\n".join(db.iterdump())


def load(s, **options):
    s.save()
    return prepare(s.path, downloader_factory=s.factory, now=NOW, **options)


def test_preflight_is_read_only_and_reports_exact_recent_month_window(setup):
    s = setup
    before = dump(s)
    plan = load(s)
    preview = plan.preview()
    assert preview["mode"] == "check" and preview["max_jobs"] == 2
    assert preview["sources"][0]["months"] == ["2026-11", "2026-10", "2026-09"]
    assert preview["sources"][0]["binding"] == "new"
    assert dump(s) == before and not s.downloader.calls
    for private in (BUCKET, str(s.path), "private-key.json", "lease_hash"):
        assert private not in json.dumps(preview) + repr(plan)


def test_month_window_rolls_across_year_in_utc(setup):
    s = setup
    plan = prepare(
        s.path,
        downloader_factory=s.factory,
        now=int(datetime(2027, 1, 1, tzinfo=UTC).timestamp()),
    )
    assert plan.preview()["sources"][0]["months"] == ["2027-01", "2026-12", "2026-11"]


@pytest.mark.parametrize(
    "change",
    [
        {"version": 2},
        {"max_jobs": True},
        {"max_jobs": 101},
        {"max_attempts": 0},
        {"refresh_hours": 0},
        {"refresh_hours": 745},
        {"sources": []},
        {"public_url": "http://remote.example.test"},
        {"public_url": "https://secret@api.example.test"},
        {"unexpected": True},
    ],
)
def test_invalid_global_configuration_never_writes(setup, change):
    s = setup
    before = dump(s)
    s.config.update(change)
    with pytest.raises(ConfigurationError):
        load(s)
    assert dump(s) == before and not s.downloader.calls


@pytest.mark.parametrize(
    "change",
    [
        {"workspace": "foreign"},
        {"package_name": "com.wrong.app"},
        {"source_id": "../bad"},
        {"bucket": "arbitrary-bucket"},
        {"months_back": 25},
        {"months_back": True},
        {"breakdowns": ["all"]},
        {"breakdowns": ["country", "country"]},
        {"credentials_file": "relative.json"},
        {"extra": "typo"},
    ],
)
def test_invalid_source_configuration_never_writes(setup, change):
    s = setup
    before = dump(s)
    s.config["sources"][0].update(change)
    with pytest.raises(ConfigurationError):
        load(s)
    assert dump(s) == before


def test_duplicate_and_conflicting_existing_source_are_rejected(setup):
    s = setup
    s.config["sources"].append(dict(s.config["sources"][0]))
    with pytest.raises(ConfigurationError):
        load(s)
    s.config["sources"].pop()
    reports = StoreReports(s.service)
    reports.bind_google_play("owner", s.product, "play", PACKAGE, BUCKET)
    before = dump(s)
    s.config["sources"][0]["bucket"] = "pubsite_prod_rev_999"
    with pytest.raises(ConfigurationError):
        load(s)
    assert dump(s) == before


def test_all_credentials_validate_before_any_schema_or_binding_write(setup):
    s = setup
    second = dict(s.config["sources"][0], product_id=s.foreign, workspace="foreign")
    second["credentials_file"] += ".broken"
    s.config["sources"].append(second)
    before = dump(s)
    seen = []

    def factory(path):
        seen.append(path)
        if str(path).endswith(".broken"):
            raise DownloadError("configuration")
        return s.downloader

    s.factory = factory
    with pytest.raises(ConfigurationError):
        load(s)
    assert len(seen) == 2
    assert dump(s) == before and not s.downloader.calls


def test_missing_database_is_never_created(setup, tmp_path):
    s = setup
    missing = tmp_path / "typo.sqlite"
    s.config["db_path"] = str(missing)
    with pytest.raises(ConfigurationError):
        load(s)
    assert not missing.exists()


def test_private_config_rejects_permissions_symlink_and_duplicate_keys(setup, tmp_path):
    s = setup
    s.path.chmod(0o644)
    with pytest.raises(ConfigurationError):
        prepare(s.path)
    s.path.chmod(0o600)
    link = tmp_path / "link.json"
    link.symlink_to(s.path)
    with pytest.raises(ConfigurationError):
        prepare(link)
    s.path.write_text('{"version": 1, "version": 1}')
    with pytest.raises(ConfigurationError):
        prepare(s.path)


def test_incompatible_source_table_is_a_safe_configuration_failure(setup):
    s = setup
    with s.service.db() as db:
        db.execute("""CREATE TABLE provider_sources (
            product_id TEXT,source_id TEXT,provider TEXT,
            package_name TEXT,bucket TEXT)""")
        db.execute(
            "INSERT INTO provider_sources VALUES(?,?,'google_play',?,?)",
            (s.product, "play", PACKAGE, BUCKET),
        )
    before = dump(s)
    with pytest.raises(ConfigurationError):
        load(s)
    assert dump(s) == before


def test_deeply_nested_config_is_a_safe_configuration_failure(setup):
    s = setup
    s.path.write_text("[" * 10000 + "0" + "]" * 10000)
    with pytest.raises(ConfigurationError):
        prepare(s.path)


def test_batch_limit_restart_and_daily_refresh_use_persisted_jobs(setup):
    s = setup
    plan = load(s)
    first = run_batch(plan, now=NOW)
    assert first["attempted"] == 2
    assert {r["status"] for r in first["results"]} == {"succeeded"}
    assert len(s.downloader.calls) == 2
    second = run_batch(load(s), now=NOW)
    assert second["attempted"] == 1
    third = run_batch(load(s), now=NOW)
    assert third["attempted"] == 0
    reports = StoreReports(s.service)
    assert len(reports.list_snapshots("owner", s.product, "play")) == 3
    assert run_batch(load(s), now=NOW + 86400)["attempted"] == 2


def test_batches_share_capacity_and_one_provider_failure_does_not_stop_other_source(
    setup,
):
    s = setup
    second = dict(s.config["sources"][0], workspace="foreign", product_id=s.foreign)
    second["credentials_file"] += ".second"
    s.config["sources"].append(second)
    healthy = Downloader()
    s.downloader.error = DownloadError("permission_denied")
    s.factory = lambda path: healthy if str(path).endswith(".second") else s.downloader
    result = run_batch(load(s), now=NOW)
    assert result["attempted"] == 2
    assert [r["status"] for r in result["results"]] == ["failed", "succeeded"]
    assert len(healthy.calls) == len(s.downloader.calls) == 1


def test_disabled_source_is_not_reenabled_or_fetched_even_after_preflight(setup):
    s = setup
    reports = StoreReports(s.service)
    reports.bind_google_play("owner", s.product, "play", PACKAGE, BUCKET)
    plan = load(s)
    reports.set_enabled("owner", s.product, "play", False)
    result = run_batch(plan, now=NOW)
    assert result["attempted"] == 0 and result["sources"][0]["status"] == "disabled"
    assert not s.downloader.calls
    assert load(s).preview()["sources"][0]["enabled"] is False


def test_backoff_survives_batch_restart_and_force_does_not_steal_retry(setup):
    s = setup
    s.config["sources"][0]["months_back"] = 1
    s.downloader.error = DownloadError("network", retryable=True)
    assert run_batch(load(s), now=NOW)["results"][0]["status"] == "retry"
    assert run_batch(load(s), force=True, now=NOW + 30)["attempted"] == 0
    assert run_batch(load(s), now=NOW + 60)["results"][0]["status"] == "retry"
    assert len(s.downloader.calls) == 2
    jobs = SyncJobs(StoreReports(s.service))
    assert jobs.list_jobs("owner", s.product, "play")[0]["attempts"] == 2


def test_cli_configuration_failure_is_safe_json_and_does_not_create_database(setup):
    s = setup
    before = dump(s)
    result = subprocess.run(
        [sys.executable, "-m", "fpmeasure.sync_worker", "--config", str(s.path)],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 2
    assert json.loads(result.stdout) == {
        "status": "error",
        "error_code": "configuration",
    }
    assert not result.stderr
    assert BUCKET not in result.stdout and "private-key" not in result.stdout
    assert dump(s) == before


def test_stopping_a_batch_finishes_current_attempt_but_starts_no_next_attempt(setup):
    s = setup
    stopped = [False]
    original = s.downloader.fetch

    def finish_one(**selection):
        result = original(**selection)
        stopped[0] = True
        return result

    s.downloader.fetch = finish_one
    result = run_batch(load(s), now=NOW, should_stop=lambda: stopped[0])
    assert result["status"] == "stopped" and result["attempted"] == 1
    assert len(s.downloader.calls) == 1
    assert result["results"][0]["status"] == "succeeded"


def test_batch_progress_is_observable_before_fetching_and_respects_stop_before_start(
    setup,
):
    s = setup
    seen = []
    plan = load(s)
    result = run_batch(plan, now=NOW, should_stop=lambda: True)
    assert result["attempted"] == 0 and not s.downloader.calls
    run_batch(
        plan,
        now=NOW,
        on_source=lambda source, status: seen.append(status["status"]),
        on_progress=lambda: seen.append("progress"),
    )
    assert "scheduled" in seen and "progress" in seen
