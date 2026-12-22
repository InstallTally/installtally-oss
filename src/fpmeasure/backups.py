"""Scheduled online SQLite snapshots with daily and weekly retention.

Snapshots protect against bad releases and operator mistakes. They live on the
configured directory, usually the same volume as the database, so they are not
an offsite copy: pair them with the host's volume backups. Only files named
``fpmeasure-YYYYMMDDTHHMMSSZ.sqlite`` are ever pruned; manual backups are never
touched. Provider credentials stay encrypted in the snapshot and their keys are
not part of the database.
"""

from __future__ import annotations

import calendar
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SNAPSHOT = re.compile(r"fpmeasure-(\d{8}T\d{6}Z)\.sqlite")
PARTIAL = re.compile(r"\.fpmeasure-\d{8}T\d{6}Z\.sqlite\.partial(?:-journal|-wal|-shm)?")
STAMP = "%Y%m%dT%H%M%SZ"
CLOCK_TOLERANCE = 300


class BackupError(Exception):
    pass


def _stamp_time(stamp):
    return calendar.timegm(time.strptime(stamp, STAMP))


def _snapshots(backup_dir):
    """Scheduled snapshots, newest first; any other name is ignored."""
    found = []
    for path in Path(backup_dir).iterdir():
        match = SNAPSHOT.fullmatch(path.name)
        if not match or not path.is_file():
            continue
        try:
            found.append((_stamp_time(match.group(1)), path))
        except ValueError:  # impossible date or time: not ours, never pruned
            continue
    return sorted(found, reverse=True)


def _sweep_partials(backup_dir):
    for path in Path(backup_dir).iterdir():
        if PARTIAL.fullmatch(path.name) and path.is_file():
            path.unlink()


def take_backup(db_path, backup_dir, *, now=None):
    """Copy the live database into a new private snapshot and verify it.

    Uses SQLite's online backup, so writers keep working. The snapshot uses a
    rollback journal (no WAL sidecars) and must pass an integrity check before
    it receives its final name. Never overwrites and never creates the source.
    """
    backup_dir = Path(backup_dir)
    moment = time.time() if now is None else now
    name = "fpmeasure-" + datetime.fromtimestamp(moment, timezone.utc).strftime(STAMP) + ".sqlite"
    final = backup_dir / name
    partial = backup_dir / f".{name}.partial"
    try:
        backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(backup_dir, 0o700)
        _sweep_partials(backup_dir)  # leftovers of a run killed mid-copy
        if final.exists():
            raise BackupError("snapshot_exists")
        os.close(os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        source = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=rw", uri=True, timeout=30)
        try:
            target = sqlite3.connect(partial)
            try:
                source.backup(target, pages=256)
                target.execute("PRAGMA journal_mode=DELETE")
                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupError("integrity_failed")
            finally:
                target.close()
        finally:
            source.close()
        os.chmod(partial, 0o600)
        os.link(partial, final)  # fails instead of replacing an existing snapshot
        return {"path": str(final), "bytes": final.stat().st_size}
    except BackupError:
        raise
    except (OSError, sqlite3.Error) as error:
        raise BackupError(type(error).__name__) from None
    finally:
        for leftover in (partial, *(Path(f"{partial}{x}") for x in ("-journal", "-wal", "-shm"))):
            try:
                leftover.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass


def prune(backup_dir, *, keep_daily, keep_weekly):
    """Keep the newest snapshot of each of the last N days and M ISO weeks."""
    keep, days, weeks = set(), set(), set()
    snapshots = _snapshots(backup_dir)
    for moment, path in snapshots:
        day = datetime.fromtimestamp(moment, timezone.utc).date()
        if day not in days and len(days) < keep_daily:
            days.add(day)
            keep.add(path)
    for moment, path in snapshots:
        week = datetime.fromtimestamp(moment, timezone.utc).isocalendar()[:2]
        if week not in weeks and len(weeks) < keep_weekly:
            weeks.add(week)
            keep.add(path)
    removed = []
    for _, path in snapshots:
        if path not in keep:
            path.unlink()
            removed.append(path.name)
    return removed


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError()
    return value


@dataclass(frozen=True)
class BackupConfig:
    dir: Path
    interval_seconds: int = 86400
    keep_daily: int = 7
    keep_weekly: int = 5

    @classmethod
    def from_config(cls, config):
        try:
            if not isinstance(config, dict) or set(config) - {
                "dir", "interval_seconds", "keep_daily", "keep_weekly"
            }:
                raise ValueError()
            directory = config.get("dir")
            if not isinstance(directory, str) or not Path(directory).is_absolute():
                raise ValueError()
            return cls(
                Path(directory),
                _integer(config.get("interval_seconds", 86400), 3600, 7 * 86400),
                _integer(config.get("keep_daily", 7), 1, 60),
                _integer(config.get("keep_weekly", 5), 0, 52),
            )
        except (ValueError, TypeError):
            raise ValueError("Invalid backup configuration") from None


def _print(line):
    print(json.dumps(line, separators=(",", ":")), flush=True)


class BackupRuntime:
    """Takes the first due snapshot at start, then checks at most hourly."""

    def __init__(self, service, config, *, clock=time.time, log=_print):
        if config.dir.resolve() in Path(service.db_path).resolve().parents:
            # Pruning must never be able to reach the live database.
            raise ValueError("Invalid backup configuration: the database is inside the backup directory")
        self.service, self.config, self.clock, self.log = service, config, clock, log
        self.check_seconds = min(3600, config.interval_seconds)
        self._stop = threading.Event()
        self._thread = None

    def newest(self, now):
        """Newest snapshot that is not in the future, so a bad clock or a copied
        file cannot switch backups off."""
        try:
            snapshots = _snapshots(self.config.dir)
        except OSError:
            return None
        past = [moment for moment, _ in snapshots if moment <= now + CLOCK_TOLERANCE]
        return past[0] if past else None

    def step(self):
        """One check; never raises, so neither start-up nor the thread can die."""
        try:
            now = self.clock()
            newest = self.newest(now)
            if newest is not None and now - newest < self.config.interval_seconds:
                return {"event": "backup", "status": "not_due"}
            result = take_backup(self.service.db_path, self.config.dir, now=now)
            removed = prune(
                self.config.dir,
                keep_daily=self.config.keep_daily,
                keep_weekly=self.config.keep_weekly,
            )
            line = {
                "event": "backup",
                "status": "ok",
                "file": Path(result["path"]).name,
                "bytes": result["bytes"],
                "removed": len(removed),
            }
        except BackupError as error:
            line = {"event": "backup", "status": "error", "error": str(error) or "BackupError"}
        except Exception as error:  # noqa: BLE001 - logged by type, never with data
            line = {"event": "backup", "status": "error", "error": type(error).__name__}
        try:
            self.log(line)
        except Exception:  # noqa: BLE001 - a broken log stream must not stop backups
            pass
        return line

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Backup runtime already started or stopped")
        self.step()
        self._thread = threading.Thread(target=self._run, name="fpmeasure-backups", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.wait(self.check_seconds):
            self.step()

    def stop(self, timeout=2):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True
