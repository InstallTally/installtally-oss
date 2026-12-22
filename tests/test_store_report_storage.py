"""Trusted adapter/store fixtures; no live Google credentials or report fetching."""

import csv
import hashlib
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest

from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports

PACKAGE = "com.example.orbit"
BUCKET = "pubsite_prod_rev_0123456789"
SOURCE = "play-main"


def csv_data(rows, *, country=False, package=PACKAGE):
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(
        ["Date", "Package name"]
        + (
            ["Country"]
            if country
            else ["Traffic source", "Search term", "UTM source", "UTM campaign"]
        )
        + [
            "Store listing acquisitions",
            "Store listing visitors",
            "Store listing conversion rate",
            "Ignored field",
        ]
    )
    for day, dimension, count in rows:
        writer.writerow(
            [day, package]
            + (
                [dimension]
                if country
                else ["Third-party referrals", "", "newsletter", dimension]
            )
            + [count, "100", "0.123400", "never-persist-this-cell"]
        )
    return text.getvalue().encode("utf-16")


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "reports.sqlite", "https://api.example.test")
    product = service.create_product("owner", "orbit", "Orbit", android_package=PACKAGE)
    second = service.create_product(
        "owner", "other-app", "Other", android_package=PACKAGE
    )
    foreign = service.create_product(
        "another", "orbit", "Foreign", android_package=PACKAGE
    )
    clock = [1_800_000_000]
    store = StoreReports(service, clock=lambda: clock[0])
    result = SimpleNamespace(
        service=service,
        store=store,
        product=product["id"],
        second=second["id"],
        foreign=foreign["id"],
        clock=clock,
    )
    bind(result)
    return result


def bind(state, **changes):
    return state.store.bind_google_play(
        **(
            dict(
                workspace="owner",
                product_id=state.product,
                source_id=SOURCE,
                package_name=PACKAGE,
                bucket=BUCKET,
            )
            | changes
        )
    )


def checkpoint(state, **changes):
    return state.store.checkpoint(
        **(
            dict(
                workspace="owner",
                product_id=state.product,
                source_id=SOURCE,
                month="2026-10",
                breakdown="traffic_source",
            )
            | changes
        )
    )


def save(state, data=None, **changes):
    cp = checkpoint(state)
    return state.store.replace_google_play(
        **(
            dict(
                workspace="owner",
                product_id=state.product,
                source_id=SOURCE,
                month="2026-10",
                breakdown="traffic_source",
                expected_revision=cp["revision"],
                expected_binding_revision=cp["binding_revision"],
                data=data
                if data is not None
                else csv_data([("2026-10-01", "autumn", "12")]),
                generation="900",
                object_updated_at="2026-11-01T12:34:56.123456Z",
                retrieved_at=state.clock[0],
            )
            | changes
        )
    )


def read(state, **changes):
    return state.store.read_snapshot(
        **(
            dict(
                workspace="owner",
                product_id=state.product,
                source_id=SOURCE,
                month="2026-10",
                breakdown="traffic_source",
            )
            | changes
        )
    )


def db_dump(state):
    with state.service.db() as db:
        return "\n".join(db.iterdump())


def test_binding_is_immutable_product_scoped_and_secret_free(state):
    binding = bind(state)
    assert binding["source_id"] == SOURCE
    assert binding["enabled"] is True
    assert binding["binding_revision"] == 1
    assert BUCKET not in json.dumps(binding)
    for changes in (
        {"package_name": "com.wrong.app"},
        {"bucket": "pubsite_prod_rev_9999"},
        {"workspace": "another"},
    ):
        with pytest.raises(ServiceError):
            bind(state, **changes)
    assert bind(state, product_id=state.second)["source_id"] == SOURCE
    assert (
        bind(state, workspace="another", product_id=state.foreign)["source_id"]
        == SOURCE
    )
    assert checkpoint(state)["revision"] == 0


def test_snapshot_preserves_typed_counts_dates_nulls_and_survives_restart(state):
    data = csv_data([("2026-10-01", "autumn", "12"), ("2026-10-03", "Other", "")])
    result = save(state, data)
    assert result["status"] == "created"
    report = read(state)
    assert report["snapshot"]["revision"] == 1
    assert report["snapshot"]["metric"] == "store_listing_acquisitions"
    assert report["snapshot"]["date_basis"] == "store_listing_visit_date"
    assert report["snapshot"]["content_sha256"] == hashlib.sha256(data).hexdigest()
    assert report["snapshot"]["reported_days"] == ["2026-10-01", "2026-10-03"]
    assert report["snapshot"]["coverage"] == "reported_rows"
    assert report["snapshot"]["completeness"] == "not_asserted"
    assert report["rows"][1]["acquisitions"] is None
    assert report["rows"][0]["acquisitions"] == 12
    assert report["rows"][0]["conversion_rate"] == "0.123400"
    assert report["next_offset"] is None
    assert "installs" not in report["rows"][0]
    assert "never-persist-this-cell" not in db_dump(state)
    assert BUCKET not in json.dumps(report)
    state.store = StoreReports(state.service, clock=lambda: state.clock[0])
    assert read(state) == report
    assert state.service.report("owner", state.product)["aggregate_outcomes"] == []


def test_identical_repeat_does_not_duplicate_rows_or_import_audit(state):
    first = save(state)
    original = read(state)
    with state.service.db() as db:
        before = db.execute("SELECT count(*) FROM audit").fetchone()[0]
    state.clock[0] += 60
    repeated = save(state, expected_revision=0)
    current = read(state)
    assert repeated["status"] == "unchanged"
    assert repeated["revision"] == first["revision"] == 1
    assert current["rows"] == original["rows"]
    assert current["snapshot"]["imported_at"] == original["snapshot"]["imported_at"]
    assert current["snapshot"]["retrieved_at"] == state.clock[0]
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM audit").fetchone()[0] == before


def test_correction_replaces_whole_month_and_lower_generation_is_valid(state):
    save(state, csv_data([("2026-10-01", "old", "12"), ("2026-10-02", "removed", "7")]))
    save(state, csv_data([("2026-10-01", "new", "9")]), generation="2")
    current = read(state)
    assert current["snapshot"]["revision"] == 2
    assert current["snapshot"]["generation"] == "2"
    assert current["snapshot"]["row_count"] == 1
    assert current["rows"][0]["utm_campaign"] == "new"
    assert current["rows"][0]["acquisitions"] == 9
    assert current["snapshot"]["reported_days"] == ["2026-10-01"]


def test_stale_writer_cannot_overwrite_newer_local_revision(state):
    old = checkpoint(state)
    save(state)
    before = read(state)
    with pytest.raises(ServiceError, match="changed"):
        save(state, generation="999999", expected_revision=old["revision"])
    assert read(state) == before


def test_same_generation_with_different_bytes_is_rejected(state):
    save(state)
    before = read(state)
    with pytest.raises(ServiceError, match="generation"):
        save(state, csv_data([("2026-10-01", "changed", "99")]))
    assert read(state) == before


def test_empty_correction_removes_old_rows_without_claiming_zero_acquisitions(state):
    save(state)
    save(state, csv_data([]), generation="901")
    result = read(state)
    assert result["rows"] == []
    assert result["snapshot"]["coverage"] == "empty"
    assert result["snapshot"]["reported_days"] == []
    assert result["snapshot"]["row_count"] == 0
    assert result["snapshot"]["completeness"] == "not_asserted"


def test_breakdowns_months_sources_and_products_never_merge(state):
    save(state)
    save(
        state,
        csv_data([("2026-10-01", "UK", "12")], country=True),
        breakdown="country",
        expected_revision=0,
    )
    save(
        state,
        csv_data([("2026-09-01", "earlier", "3")]),
        month="2026-09",
        expected_revision=0,
    )
    bind(state, source_id="another-source")
    save(state, source_id="another-source", expected_revision=0)
    bind(state, product_id=state.second)
    save(state, product_id=state.second, expected_revision=0)
    assert len(read(state)["rows"]) == 1
    assert read(state, breakdown="country")["rows"][0]["utm_campaign"] is None
    snapshots = state.store.list_snapshots("owner", state.product, SOURCE)
    assert {(item["month"], item["breakdown"]) for item in snapshots} == {
        ("2026-10", "country"),
        ("2026-10", "traffic_source"),
        ("2026-09", "traffic_source"),
    }
    assert all("total" not in item for item in snapshots)


def test_foreign_workspace_product_source_and_archive_are_denied(state):
    save(state)
    for kwargs in (
        {"workspace": "another"},
        {"product_id": state.second},
        {"source_id": "missing"},
    ):
        for operation in (read, checkpoint, save):
            with pytest.raises(ServiceError):
                operation(state, **kwargs)
    state.service.archive_product("owner", state.product)
    for operation in (read, checkpoint, save, bind):
        with pytest.raises(ServiceError):
            operation(state)


def test_failed_parse_or_database_write_preserves_prior_data_and_freshness(state):
    save(state)
    before = read(state)
    state.clock[0] += 100
    with pytest.raises(ValueError):
        save(state, csv_data([("2026-10-02", "other", "-1")]), generation="901")
    assert read(state) == before
    with state.service.db() as db:
        db.execute("""CREATE TRIGGER fail_report_insert
                      BEFORE INSERT ON provider_report_rows
                      BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END""")
    with pytest.raises(sqlite3.DatabaseError):
        save(state, generation="901")
    assert read(state) == before


def test_disable_blocks_pending_import_and_reenable_does_not_revive_it(state):
    old = checkpoint(state)
    save(state)
    disabled = state.store.set_enabled("owner", state.product, SOURCE, False)
    assert disabled["binding_revision"] == 2
    assert bind(state)["enabled"] is False  # registration retry cannot re-enable
    assert read(state)["source"]["enabled"] is False
    with pytest.raises(ServiceError):
        checkpoint(state)
    enabled = state.store.set_enabled("owner", state.product, SOURCE, True)
    assert enabled["binding_revision"] == 3
    with pytest.raises(ServiceError, match="changed"):
        save(state, generation="901", expected_binding_revision=old["binding_revision"])
    assert save(state, generation="901")["revision"] == 2


def test_pagination_is_pinned_to_revision_and_never_mixes_corrections(state):
    save(state, csv_data([("2026-10-01", "a", "1"), ("2026-10-02", "b", "2")]))
    first = read(state, limit=1)
    assert first["next_offset"] == 1
    assert read(state, limit=1, offset=1, revision=1)["rows"][0]["utm_campaign"] == "b"
    with pytest.raises(ServiceError):
        read(state, offset=1)
    save(state, generation="901")
    with pytest.raises(ServiceError, match="changed"):
        read(state, offset=1, revision=1)


def test_competing_writes_have_one_winner_and_keep_valid_foreign_keys(state):
    barrier = Barrier(2)

    def worker(generation):
        barrier.wait()
        try:
            return save(state, generation=generation, expected_revision=0)
        except ServiceError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, ["900", "901"]))
    assert sum(item is not None for item in results) == 1
    assert read(state)["snapshot"]["revision"] == 1
    with state.service.db() as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize(
    "changes",
    [
        {"generation": ""},
        {"generation": "-1"},
        {"generation": 1},
        {"generation": "01"},
        {"generation": str(2**63)},
        {"expected_revision": -1},
        {"expected_revision": True},
        {"expected_binding_revision": 0},
        {"expected_binding_revision": True},
        {"retrieved_at": -1},
        {"retrieved_at": True},
        {"retrieved_at": 9_999_999_999},
        {"object_updated_at": "2026-11-01"},
        {"object_updated_at": "not-a-timestamp"},
        {"object_updated_at": "2026-11-01T12:34:56+00:60"},
    ],
)
def test_invalid_snapshot_metadata_does_not_write(state, changes):
    before = db_dump(state)
    with pytest.raises(ServiceError):
        save(state, **changes)
    assert db_dump(state) == before


@pytest.mark.parametrize(
    "changes",
    [
        {"bucket": "gs://pubsite_prod_rev_1234/path"},
        {"bucket": "other-bucket"},
        {"source_id": "../../source"},
        {"source_id": ""},
    ],
)
def test_invalid_binding_does_not_write(state, changes):
    before = db_dump(state)
    with pytest.raises(ServiceError):
        bind(state, **changes)
    assert db_dump(state) == before


def test_synthetic_backup_restores_report_and_binding(state, tmp_path):
    save(state)
    target = tmp_path / "restored.sqlite"
    with (
        sqlite3.connect(state.service.db_path) as source,
        sqlite3.connect(target) as backup,
    ):
        source.backup(backup)
    restored_service = Service(target, "https://api.example.test")
    restored = StoreReports(restored_service, clock=lambda: state.clock[0])
    assert restored.read_snapshot(
        "owner", state.product, SOURCE, "2026-10", "traffic_source"
    ) == read(state)


def test_source_disabled_and_reenabled_during_parse_cannot_commit(state, monkeypatch):
    from fpmeasure import store_reports

    original = store_reports.parse_store_performance

    def parse_then_revoke(*args, **kwargs):
        report = original(*args, **kwargs)
        state.store.set_enabled("owner", state.product, SOURCE, False)
        state.store.set_enabled("owner", state.product, SOURCE, True)
        return report

    monkeypatch.setattr(store_reports, "parse_store_performance", parse_then_revoke)
    with pytest.raises(ServiceError, match="changed"):
        save(state)
    assert checkpoint(state)["revision"] == 0


def test_older_observation_never_regresses_freshness_or_replaces_data(state):
    save(state)
    before = read(state)
    assert save(state, retrieved_at=state.clock[0] - 1)["status"] == "unchanged"
    assert read(state) == before
    with pytest.raises(ServiceError, match="changed"):
        save(state, generation="901", retrieved_at=state.clock[0] - 1)
    assert read(state) == before


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 0},
        {"limit": 1001},
        {"limit": True},
        {"offset": -1},
        {"offset": True},
        {"offset": 100001},
        {"revision": False},
        {"revision": 0},
        {"month": "2026-13"},
        {"breakdown": "all"},
    ],
)
def test_invalid_read_bounds_and_selection_fail_safely(state, options):
    save(state)
    with pytest.raises(ServiceError):
        read(state, **options)


def test_schema_initialization_preserves_existing_tables_and_rejects_partial_migration(
    tmp_path,
):
    service = Service(tmp_path / "legacy.sqlite", "https://api.example.test")
    service.create_product("owner", "legacy", "Legacy", android_package=PACKAGE)
    with service.db() as db:
        before = list(db.iterdump())
        # A conflicting view simulates an incompatible pre-existing object.
        db.execute("CREATE VIEW provider_report_snapshots AS SELECT 1")
    with pytest.raises(sqlite3.DatabaseError):
        StoreReports(service)
    with service.db() as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='provider_sources'"
        ).fetchone()
        db.execute("DROP VIEW provider_report_snapshots")
    with service.db() as db:
        assert list(db.iterdump()) == before
    StoreReports(service)
    assert service.list_products("owner")[0]["slug"] == "legacy"
