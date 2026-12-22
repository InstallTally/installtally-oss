import os
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fpmeasure.backups import BackupConfig, BackupError, BackupRuntime, prune, take_backup
from fpmeasure.service import Service


def ts(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()


def make_db(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT)")
    db.executemany("INSERT INTO items(name) VALUES (?)", [("a",), ("b",), ("c",)])
    db.commit()
    return db


def test_backup_is_a_private_consistent_standalone_copy(tmp_path):
    source = tmp_path / "live.sqlite"
    writer = make_db(source)  # an open writer must not block or corrupt the copy
    target_dir = tmp_path / "backups"

    result = take_backup(source, target_dir, now=ts("2026-11-29 04:05"))

    path = Path(result["path"])
    assert path == target_dir / "fpmeasure-20261129T040500Z.sqlite"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(target_dir.stat().st_mode) == 0o700
    assert result["bytes"] == path.stat().st_size > 0
    copy = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert copy.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert [r[0] for r in copy.execute("SELECT name FROM items ORDER BY id")] == ["a", "b", "c"]
    copy.close()
    assert sorted(p.name for p in target_dir.iterdir()) == [path.name]
    writer.close()


def test_failed_backup_leaves_no_partial_file(tmp_path):
    target_dir = tmp_path / "backups"
    with pytest.raises(BackupError):
        take_backup(tmp_path / "missing.sqlite", target_dir, now=ts("2026-11-29 04:05"))
    assert not (tmp_path / "missing.sqlite").exists()
    assert list(target_dir.iterdir()) == []


def test_backup_refuses_to_overwrite_an_existing_snapshot(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    target_dir = tmp_path / "backups"
    take_backup(source, target_dir, now=ts("2026-11-29 04:05"))
    with pytest.raises(BackupError):
        take_backup(source, target_dir, now=ts("2026-11-29 04:05"))
    assert len(list(target_dir.iterdir())) == 1


def test_prune_keeps_daily_and_weekly_snapshots_and_never_touches_other_files(tmp_path):
    names = [
        "fpmeasure-20261101T040000Z.sqlite",  # week 44, oldest
        "fpmeasure-20261108T040000Z.sqlite",  # week 45 newest of week
        "fpmeasure-20261115T040000Z.sqlite",  # week 46
        "fpmeasure-20261122T040000Z.sqlite",  # week 47
        "fpmeasure-20261125T040000Z.sqlite",  # week 48
        "fpmeasure-20261126T040000Z.sqlite",
        "fpmeasure-20261127T040000Z.sqlite",
        "fpmeasure-20261128T030000Z.sqlite",  # superseded on the same day
        "fpmeasure-20261128T040000Z.sqlite",
        "fpmeasure-20261129T040000Z.sqlite",
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    manual = ["backup-before-release-06a0203.sqlite", "fpmeasure-notes.txt", "fpmeasure-2026.sqlite"]
    for name in manual:
        (tmp_path / name).write_bytes(b"keep")

    removed = prune(tmp_path, keep_daily=3, keep_weekly=3)

    kept = sorted(p.name for p in tmp_path.iterdir())
    assert kept == sorted(manual + [
        "fpmeasure-20261115T040000Z.sqlite",  # newest of week 46
        "fpmeasure-20261122T040000Z.sqlite",  # newest of week 47
        "fpmeasure-20261127T040000Z.sqlite",  # daily
        "fpmeasure-20261128T040000Z.sqlite",  # daily
        "fpmeasure-20261129T040000Z.sqlite",  # daily and newest of week 48
    ])
    assert sorted(removed) == sorted(set(names) - set(kept))


def test_config_validation():
    config = BackupConfig.from_config({"dir": "/data/backups"})
    assert (config.interval_seconds, config.keep_daily, config.keep_weekly) == (86400, 7, 5)
    for bad in (
        None,
        {"dir": "backups"},
        {"dir": "/data/backups", "interval_seconds": 60},
        {"dir": "/data/backups", "interval_seconds": True},
        {"dir": "/data/backups", "keep_daily": 0},
        {"dir": "/data/backups", "keep_weekly": 60},
        {"dir": "/data/backups", "extra": 1},
    ):
        with pytest.raises(ValueError):
            BackupConfig.from_config(bad)


def test_runtime_takes_a_backup_only_when_the_newest_is_due(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    service = Service(source, "https://api.example.test")
    backups = tmp_path / "backups"
    clock = [ts("2026-11-29 04:00")]
    lines = []
    runtime = BackupRuntime(
        service,
        BackupConfig.from_config({"dir": str(backups), "interval_seconds": 86400, "keep_daily": 2, "keep_weekly": 1}),
        clock=lambda: clock[0],
        log=lines.append,
    )

    assert runtime.step()["status"] == "ok"
    clock[0] = ts("2026-11-29 20:00")
    assert runtime.step()["status"] == "not_due"
    clock[0] = ts("2026-11-30 04:00")
    assert runtime.step()["status"] == "ok"
    clock[0] = ts("2026-12-01 04:00")
    assert runtime.step()["status"] == "ok"

    assert sorted(p.name for p in backups.iterdir()) == [
        "fpmeasure-20261130T040000Z.sqlite",
        "fpmeasure-20261201T040000Z.sqlite",
    ]
    assert [line["status"] for line in lines] == ["ok", "ok", "ok"]
    assert all(set(line) <= {"event", "status", "file", "bytes", "removed", "error"} for line in lines)


def test_runtime_reports_failure_without_raising(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    service = Service(source, "https://api.example.test")
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("file in the way")
    lines = []
    runtime = BackupRuntime(
        service,
        BackupConfig.from_config({"dir": str(blocker)}),
        clock=lambda: ts("2026-11-29 04:00"),
        log=lines.append,
    )
    assert runtime.step() == {"event": "backup", "status": "error", "error": "FileExistsError"}
    assert lines == [{"event": "backup", "status": "error", "error": "FileExistsError"}]


def test_runtime_start_and_stop(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    service = Service(source, "https://api.example.test")
    runtime = BackupRuntime(
        service,
        BackupConfig.from_config({"dir": str(tmp_path / "backups")}),
        log=lambda line: None,
    )
    runtime.start()
    assert runtime.stop(timeout=5) is True
    assert len(list((tmp_path / "backups").glob("fpmeasure-*.sqlite"))) == 1


def test_service_main_runs_configured_backups_during_the_app_lifespan(tmp_path, monkeypatch):
    import json
    import sys

    import uvicorn
    from starlette.testclient import TestClient

    from fpmeasure.server import main

    source = tmp_path / "live.sqlite"
    make_db(source).close()
    backups = tmp_path / "backups"
    seen = []

    def serve(app, **kwargs):
        with TestClient(app):
            seen.append(sorted(p.name for p in backups.glob("fpmeasure-*.sqlite")))

    monkeypatch.setattr(uvicorn, "run", serve)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-service"])
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps({
        "db_path": str(source),
        "public_url": "https://api.example.test",
        "credentials": {"fixture-bearer-key": "fixture-workspace"},
        "backups": {"dir": str(backups)},
    }))
    main()
    assert len(seen) == 1 and len(seen[0]) == 1


def test_service_main_rejects_invalid_backup_configuration(tmp_path, monkeypatch):
    import json
    import sys

    import uvicorn

    from fpmeasure.server import main

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("Invalid configuration reached the server"))
    monkeypatch.setattr(sys, "argv", ["fpmeasure-service"])
    monkeypatch.setenv("FPMEASURE_RUNTIME_JSON", json.dumps({
        "db_path": str(tmp_path / "live.sqlite"),
        "public_url": "https://api.example.test",
        "credentials": {"fixture-bearer-key": "fixture-workspace"},
        "backups": {"dir": "relative"},
    }))
    with pytest.raises(ValueError, match="backup"):
        main()


def test_impossible_snapshot_names_never_stop_backups_and_are_never_deleted(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    backups = tmp_path / "backups"
    backups.mkdir()
    odd = ["fpmeasure-20261131T040000Z.sqlite", "fpmeasure-20261129T250000Z.sqlite", "fpmeasure-20261129T040000Z.sqlite\n"]
    for name in odd:
        (backups / name).write_bytes(b"x")
    lines = []
    runtime = BackupRuntime(
        Service(source, "https://api.example.test"),
        BackupConfig.from_config({"dir": str(backups), "keep_daily": 1, "keep_weekly": 0}),
        clock=lambda: ts("2026-11-29 04:00"),
        log=lines.append,
    )
    runtime.start()
    runtime.stop(timeout=5)
    assert [line["status"] for line in lines] == ["ok"]
    assert sorted(p.name for p in backups.iterdir()) == sorted(odd + ["fpmeasure-20261129T040000Z.sqlite"])


def test_runtime_never_raises_from_unexpected_errors(tmp_path, monkeypatch):
    from fpmeasure import backups as module

    source = tmp_path / "live.sqlite"
    make_db(source).close()
    lines = []
    runtime = BackupRuntime(
        Service(source, "https://api.example.test"),
        BackupConfig.from_config({"dir": str(tmp_path / "backups")}),
        log=lines.append,
    )

    def explode(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(module, "take_backup", explode)
    runtime.start()
    runtime.stop(timeout=5)
    assert lines == [{"event": "backup", "status": "error", "error": "RuntimeError"}]


def test_database_inside_the_backup_directory_is_rejected(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    source = backups / "fpmeasure-20261129T040000Z.sqlite"
    make_db(source).close()
    with pytest.raises(ValueError, match="backup"):
        BackupRuntime(
            Service(source, "https://api.example.test"),
            BackupConfig.from_config({"dir": str(backups)}),
            log=lambda line: None,
        )


def test_a_future_dated_snapshot_does_not_switch_backups_off(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "fpmeasure-20261205T040000Z.sqlite").write_bytes(b"x")
    runtime = BackupRuntime(
        Service(source, "https://api.example.test"),
        BackupConfig.from_config({"dir": str(backups)}),
        clock=lambda: ts("2026-11-29 04:00"),
        log=lambda line: None,
    )
    assert runtime.step()["status"] == "ok"
    assert (backups / "fpmeasure-20261129T040000Z.sqlite").exists()


def test_leftovers_from_an_interrupted_backup_are_removed(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    backups = tmp_path / "backups"
    backups.mkdir()
    stale = [
        ".fpmeasure-20261128T040000Z.sqlite.partial",
        ".fpmeasure-20261128T040000Z.sqlite.partial-journal",
        ".fpmeasure-20261128T040000Z.sqlite.partial-wal",
        ".fpmeasure-20261128T040000Z.sqlite.partial-shm",
    ]
    for name in stale:
        (backups / name).write_bytes(b"x")
    (backups / ".keep-me").write_bytes(b"x")
    take_backup(source, backups, now=ts("2026-11-29 04:00"))
    assert sorted(p.name for p in backups.iterdir()) == [".keep-me", "fpmeasure-20261129T040000Z.sqlite"]


def test_failure_reasons_are_specific(tmp_path):
    source = tmp_path / "live.sqlite"
    make_db(source).close()
    backups = tmp_path / "backups"
    take_backup(source, backups, now=ts("2026-11-29 04:00"))
    with pytest.raises(BackupError, match="snapshot_exists"):
        take_backup(source, backups, now=ts("2026-11-29 04:00"))
    with pytest.raises(BackupError, match="OperationalError"):
        take_backup(tmp_path / "missing.sqlite", backups, now=ts("2026-11-29 05:00"))
