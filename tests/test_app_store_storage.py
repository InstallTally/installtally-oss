"""Trusted Apple storage acceptance with complete synthetic segment manifests."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from test_app_store_reports import APP, payload, row

from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.service import Service, ServiceError


@pytest.fixture
def state(tmp_path):
    service = Service(tmp_path / "apple.sqlite", "https://api.example.test")
    p = service.create_product("owner", "orbit", "Orbit", ios_app_id=APP)
    foreign = service.create_product("foreign", "orbit", "Foreign", ios_app_id=APP)
    store = AppStoreReports(service, clock=lambda: 1_800_000_000)
    s = SimpleNamespace(
        service=service, store=store, product=p["id"], foreign=foreign["id"]
    )
    bind(s)
    return s


def bind(s, **changes):
    return s.store.bind(
        **(
            dict(
                workspace="owner",
                product_id=s.product,
                source_id="apple",
                app_id=APP,
                request_id="request-1",
                report_id="report-1",
                variant="detailed",
                granularity="DAILY",
            )
            | changes
        )
    )


def ingest(s, rows=None, **changes):
    return s.store.replace_instance(
        **(
            dict(
                workspace="owner",
                product_id=s.product,
                source_id="apple",
                segments={
                    "part-1": payload([row()] if rows is None else rows, detailed=True)
                },
                expected_segment_ids=["part-1"],
                instance_id="instance-1",
                processing_date="2026-11-01",
                retrieved_at=1_799_999_900,
                expected_binding_revision=1,
            )
            | changes
        )
    )


def read(s, **changes):
    return s.store.read_period(
        **(
            dict(
                workspace="owner",
                product_id=s.product,
                source_id="apple",
                period_start="2026-10-30",
            )
            | changes
        )
    )


def test_typed_storage_retains_source_identity_and_privacy(state):
    ingest(
        state,
        [
            row(**{"Campaign": "autumn", "Counts": "8"}),
            row(**{"Campaign": "other", "Counts": ""}),
        ],
    )
    result = read(state)
    assert result["source"]["app_id"] == APP
    assert result["source"]["variant"] == "detailed"
    assert result["source"]["privacy"] == "thresholded_and_noised"
    assert result["snapshot"]["processing_date"] == "2026-11-01"
    assert result["snapshot"]["period_start"] == "2026-10-30"
    assert result["snapshot"]["revision"] == 1
    assert result["snapshot"]["completeness"] == "not_asserted"
    assert result["snapshot"]["metric"] == "app_store_download_events"
    assert {r["count"] for r in result["rows"]} == {8, None}
    assert {r["campaign"] for r in result["rows"]} == {"autumn", "other"}
    assert "request-1" not in json.dumps(result)
    assert "report-1" not in json.dumps(result)
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM aggregates").fetchone()[0] == 0


def test_new_processing_date_replaces_entire_period_and_removes_absent_rows(state):
    ingest(
        state,
        [
            row(**{"Campaign": "old", "Counts": "8"}),
            row(**{"Campaign": "removed", "Counts": "5"}),
            row(**{"Date": "2026-10-29", "Counts": "7"}),
        ],
    )
    changed = ingest(
        state,
        [row(**{"Campaign": "corrected", "Counts": "6"})],
        instance_id="instance-2",
        processing_date="2026-11-02",
    )
    assert changed["replaced_periods"] == ["2026-10-30"]
    assert read(state)["snapshot"]["revision"] == 2
    assert [r["count"] for r in read(state)["rows"]] == [6]
    assert read(state, period_start="2026-10-29")["rows"][0]["count"] == 7


def test_replay_is_idempotent_and_does_not_change_observation_times(state):
    ingest(state)
    before = read(state)
    replay = ingest(state, retrieved_at=1_799_999_999)
    assert replay["status"] == "unchanged"
    assert read(state) == before
    with pytest.raises(ServiceError):
        ingest(state, [row(**{"Counts": "999"})])
    assert read(state) == before


def test_out_of_order_instance_cannot_regress_any_existing_period(state):
    ingest(state, [row(**{"Counts": "11"})], processing_date="2026-11-02")
    result = ingest(
        state,
        [row(**{"Counts": "100"}), row(**{"Date": "2026-10-29", "Counts": "5"})],
        instance_id="older",
        processing_date="2026-11-01",
    )
    assert result["older_periods"] == ["2026-10-30"]
    assert result["replaced_periods"] == ["2026-10-29"]
    assert read(state)["rows"][0]["count"] == 11
    assert read(state, period_start="2026-10-29")["rows"][0]["count"] == 5


def test_equal_processing_date_conflict_rolls_back_all_periods(state):
    ingest(state)
    before = read(state)
    with pytest.raises(ServiceError, match="Conflicting"):
        ingest(
            state,
            [row(**{"Date": "2026-10-29", "Counts": "5"}), row(**{"Counts": "11"})],
            instance_id="conflicting",
        )
    assert read(state) == before
    with pytest.raises(ServiceError):
        read(state, period_start="2026-10-29")
    # No partial receipt: the same ID is usable after repairing rejected input.
    assert ingest(state, instance_id="conflicting")["replaced_periods"] == []


def test_equal_processing_date_equivalent_rows_ignore_input_order(state):
    rows = [row(**{"Campaign": "A"}), row(**{"Campaign": "B", "Counts": "7"})]
    ingest(state, rows)
    before = read(state)
    assert ingest(state, rows[::-1], instance_id="equivalent")["replaced_periods"] == []
    assert read(state) == before


def test_incomplete_or_invalid_segment_never_changes_existing_snapshot(state):
    ingest(state)
    before = read(state)
    for changes in [
        {"expected_segment_ids": ["part-1", "missing"]},
        {
            "segments": {
                "part-1": payload(
                    [row(**{"App Apple Identifier": "9999999999"})], detailed=True
                )
            }
        },
    ]:
        with pytest.raises(ServiceError):
            ingest(state, instance_id="bad", processing_date="2026-11-02", **changes)
    assert read(state) == before


def test_empty_instance_records_receipt_without_erasing_or_inventing_a_day(state):
    ingest(state)
    before = read(state)
    result = ingest(state, [], instance_id="empty", processing_date="2026-11-02")
    assert result["reported_periods"] == []
    assert result["replaced_periods"] == []
    assert read(state) == before
    assert (
        ingest(state, [], instance_id="empty", processing_date="2026-11-02")["status"]
        == "unchanged"
    )


def test_product_workspace_and_binding_identity_cannot_be_adopted(state):
    for changes in [
        {"app_id": "9999999999"},
        {"report_id": "other"},
        {"request_id": "other"},
        {"variant": "standard"},
        {"granularity": "WEEKLY"},
        {"workspace": "foreign"},
        {"product_id": state.foreign},
    ]:
        with pytest.raises(ServiceError):
            bind(state, **changes)
    assert bind(state)["binding_revision"] == 1
    ingest(state)
    with pytest.raises(ServiceError):
        read(state, workspace="foreign")
    with pytest.raises(ServiceError):
        ingest(state, workspace="foreign")


def test_disabled_source_blocks_import_and_reenable_fences_old_authority(state):
    ingest(state)
    state.store.set_enabled("owner", state.product, "apple", False)
    assert read(state)["source"]["enabled"] is False
    with pytest.raises(ServiceError):
        ingest(state, instance_id="next", processing_date="2026-11-02")
    state.store.set_enabled("owner", state.product, "apple", True)
    with pytest.raises(ServiceError):
        ingest(state, instance_id="next", processing_date="2026-11-02")
    assert (
        ingest(
            state,
            instance_id="next",
            processing_date="2026-11-02",
            expected_binding_revision=3,
        )["status"]
        == "imported"
    )


def test_archive_denies_existing_source_and_report_reads(state):
    ingest(state)
    state.service.archive_product("owner", state.product)
    with pytest.raises(ServiceError):
        read(state)
    with pytest.raises(ServiceError):
        ingest(state)


def test_revision_paging_rejects_mixed_old_and_corrected_rows(state):
    ingest(state, [row(**{"Campaign": "B"}), row(**{"Campaign": "A"})])
    first = read(state, limit=1)
    assert first["next_offset"] == 1
    with pytest.raises(ServiceError):
        read(state, offset=1, limit=1)
    second = read(state, offset=1, limit=1, expected_revision=1)
    assert len(second["rows"]) == 1
    assert second["next_offset"] is None
    ingest(state, instance_id="correction", processing_date="2026-11-02")
    with pytest.raises(ServiceError):
        read(state, offset=1, limit=1, expected_revision=1)


def test_period_listing_is_bounded_and_never_merges_granularities(state):
    ingest(
        state,
        [row(**{"Date": day}) for day in ["2026-10-28", "2026-10-29", "2026-10-30"]],
    )
    first = state.store.list_periods("owner", state.product, "apple", limit=2)
    assert [p["period_start"] for p in first["periods"]] == ["2026-10-30", "2026-10-29"]
    assert first["next_before"] == "2026-10-29"
    second = state.store.list_periods(
        "owner", state.product, "apple", before=first["next_before"], limit=2
    )
    assert [p["period_start"] for p in second["periods"]] == ["2026-10-28"]
    bind(state, source_id="monthly", report_id="monthly-report", granularity="MONTHLY")
    ingest(state, [row(**{"Date": "2026-10-01", "Counts": "100"})], source_id="monthly")
    assert (
        len(state.store.list_periods("owner", state.product, "apple")["periods"]) == 3
    )
    assert (
        read(state, source_id="monthly", period_start="2026-10-01")["snapshot"][
            "period_end"
        ]
        == "2026-10-31"
    )


def test_sql_failure_rolls_back_rows_periods_and_receipt(state):
    ingest(state)
    before = read(state)
    with state.service.db() as db:
        db.execute(
            "CREATE TRIGGER stop_apple BEFORE INSERT ON app_store_rows "
            "WHEN NEW.count=99 BEGIN SELECT RAISE(ABORT,'fixture'); END"
        )
    with pytest.raises(sqlite3.DatabaseError):
        ingest(
            state,
            [row(**{"Date": "2026-10-29"}), row(**{"Counts": "99"})],
            instance_id="new",
            processing_date="2026-11-02",
        )
    assert read(state) == before
    with pytest.raises(ServiceError):
        read(state, period_start="2026-10-29")
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 1


def test_concurrent_newer_and_older_imports_end_at_newest_processing_date(state):
    barrier = Barrier(2)

    def write(processing):
        barrier.wait()
        ingest(
            state,
            [row(**{"Counts": "20" if processing.endswith("02") else "10"})],
            instance_id=processing,
            processing_date=processing,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(write, ["2026-11-01", "2026-11-02"]))
    assert read(state)["snapshot"]["processing_date"] == "2026-11-02"
    assert read(state)["rows"][0]["count"] == 20


def test_restart_and_sqlite_backup_restore_retain_reports(state, tmp_path):
    ingest(state)
    before = read(state)
    state.store = AppStoreReports(state.service)
    assert read(state) == before
    path = tmp_path / "restored.sqlite"
    with state.service.db() as source, sqlite3.connect(path) as dest:
        source.backup(dest)
    state.service = Service(path, state.service.public_url)
    state.store = AppStoreReports(state.service)
    assert read(state) == before


@pytest.mark.parametrize(
    "changes",
    [{"offset": -1}, {"limit": 0}, {"limit": 1001}, {"expected_revision": True}],
)
def test_read_options_reject_invalid_integer_values(state, changes):
    ingest(state)
    with pytest.raises(ServiceError):
        read(state, **changes)


def test_matching_column_names_without_storage_keys_are_rejected(state):
    with state.service.db() as db:
        db.execute("DROP TABLE app_store_rows")
        db.execute(
            "CREATE TABLE app_store_rows (product_id TEXT NOT NULL, "
            "source_id TEXT NOT NULL, period_start TEXT NOT NULL, "
            "position INTEGER NOT NULL, dimensions TEXT NOT NULL, count INTEGER)"
        )
    with pytest.raises(sqlite3.DatabaseError, match="Incompatible"):
        AppStoreReports(state.service)


@pytest.mark.parametrize(
    "defect",
    ["missing_foreign_key", "wrong_type", "nullable_dimension", "split_foreign_key"],
)
def test_existing_schema_must_preserve_types_and_reference_constraints(state, defect):
    count_type = "TEXT" if defect == "wrong_type" else "INTEGER"
    required = "" if defect == "nullable_dimension" else " NOT NULL"
    reference = (
        ""
        if defect == "missing_foreign_key"
        else (
            ", FOREIGN KEY(product_id,source_id,period_start) "
            "REFERENCES app_store_periods(product_id,source_id,period_start)"
        )
    )
    if defect == "split_foreign_key":
        reference = "".join(
            f", FOREIGN KEY({column}) REFERENCES app_store_periods({column})"
            for column in ("product_id", "source_id", "period_start")
        )
    with state.service.db() as db:
        db.execute("DROP TABLE app_store_rows")
        db.execute(
            "CREATE TABLE app_store_rows (product_id TEXT NOT NULL, "
            "source_id TEXT NOT NULL, period_start TEXT NOT NULL, "
            "position INTEGER NOT NULL, dimensions TEXT"
            + required
            + ", count "
            + count_type
            + ", PRIMARY KEY(product_id,source_id,period_start,position)"
            + reference
            + ")"
        )
    with pytest.raises(sqlite3.DatabaseError, match="Incompatible"):
        AppStoreReports(state.service)


def test_schema_collision_rolls_back_other_new_apple_tables(tmp_path):
    service = Service(tmp_path / "collision.sqlite", "https://api.example.test")
    with service.db() as db:
        db.execute("CREATE VIEW app_store_rows AS SELECT 1 AS wrong")
    with pytest.raises(sqlite3.DatabaseError):
        AppStoreReports(service)
    with service.db() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name LIKE 'app_store_%'"
            ).fetchall()
            == []
        )


def test_source_revocation_during_parse_fences_the_final_write(state, monkeypatch):
    import fpmeasure.app_store_reports as module

    parser = module.parse_download_instance

    def revoked(*args, **kwargs):
        result = parser(*args, **kwargs)
        state.store.set_enabled("owner", state.product, "apple", False)
        state.store.set_enabled("owner", state.product, "apple", True)
        return result

    monkeypatch.setattr(module, "parse_download_instance", revoked)
    with pytest.raises(ServiceError, match="changed"):
        ingest(state)
    with state.service.db() as db:
        assert db.execute("SELECT count(*) FROM app_store_instances").fetchone()[0] == 0


def test_new_processing_date_cannot_forge_earlier_retrieval_time(state):
    ingest(state)
    before = read(state)
    with pytest.raises(ServiceError, match="freshness backwards"):
        ingest(state, instance_id="new", processing_date="2026-11-02", retrieved_at=1)
    assert read(state) == before
