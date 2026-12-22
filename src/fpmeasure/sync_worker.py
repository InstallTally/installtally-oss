"""Operator-only preflight and bounded Google Play sync batch on an existing DB.

No daemon, implicit activation, ambient credentials, or customer file arguments.
The host scheduler must invoke --run on the service's actual database volume.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from fpmeasure.connectors.google_play_download import (
    DownloadError,
    GooglePlayDownloader,
)
from fpmeasure.service import Service, ServiceError
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs


class ConfigurationError(ValueError):
    def __init__(self):
        super().__init__("Invalid worker configuration")


def _require(condition):
    if not condition:
        raise ConfigurationError()


def _number(value, low, high):
    _require(type(value) is int and low <= value <= high)
    return value


def _text(value, maximum=200):
    _require(
        isinstance(value, str) and 0 < len(value) <= maximum and value == value.strip()
    )
    _require(all(ord(char) >= 32 for char in value))
    return value


def _path(value):
    path = Path(_text(value, 4096))
    _require(path.is_absolute())
    return path


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _config(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        _require(
            stat.S_ISREG(info.st_mode)
            and not info.st_mode & 0o077
            and info.st_uid == os.getuid()
            and info.st_size <= 65536
        )
        raw = stream.read(65537)
        _require(len(raw) <= 65536)
        return json.loads(raw, object_pairs_hook=_unique)


@dataclass(frozen=True)
class Source:
    workspace: str = field(repr=False)
    product_id: str
    source_id: str
    package_name: str
    bucket: str = field(repr=False)
    months: tuple[str, ...]
    breakdowns: tuple[str, ...]
    downloader: object = field(repr=False)
    binding: str
    enabled: bool

    def preview(self):
        return {
            "product_id": self.product_id,
            "source_id": self.source_id,
            "package_name": self.package_name,
            "months": list(self.months),
            "breakdowns": list(self.breakdowns),
            "binding": self.binding,
            "enabled": self.enabled,
        }


@dataclass(frozen=True)
class Plan:
    db_path: Path = field(repr=False)
    public_url: str = field(repr=False)
    sources: tuple[Source, ...]
    max_jobs: int
    max_attempts: int
    refresh_hours: int

    def preview(self):
        return {
            "mode": "check",
            "max_jobs": self.max_jobs,
            "max_attempts": self.max_attempts,
            "refresh_hours": self.refresh_hours,
            "sources": [source.preview() for source in self.sources],
        }


def prepare(path, *, downloader_factory=GooglePlayDownloader.from_file, now=None):
    """Validate every config, credential and DB binding before any schema writes.

    Signing validates local key format only. Check mode makes no provider request
    and cannot establish Google permission, report availability or freshness.
    """
    try:
        return _prepare(path, downloader_factory, now)
    except (
        ValueError,
        TypeError,
        OSError,
        LookupError,
        RecursionError,
        sqlite3.Error,
        DownloadError,
    ):
        raise ConfigurationError() from None


def _prepare(path, downloader_factory, now):
    config = _config(path)
    _require(isinstance(config, dict))
    _require(
        set(config)
        <= {
            "version",
            "db_path",
            "public_url",
            "sources",
            "max_jobs",
            "max_attempts",
            "refresh_hours",
        }
    )
    _number(config.get("version"), 1, 1)
    db_path = _path(config.get("db_path"))
    _require(db_path.is_file() and not db_path.is_symlink())
    public_url = _text(config.get("public_url"), 2048)
    url = urlsplit(public_url)
    _require(
        url.hostname
        and not url.username
        and not url.password
        and not url.query
        and not url.fragment
        and url.path in ("", "/")
        and (
            url.scheme == "https"
            or (
                url.scheme == "http"
                and url.hostname in ("127.0.0.1", "localhost", "::1")
            )
        )
    )
    if url.port is not None:
        _number(url.port, 1, 65535)
    max_jobs = _number(config.get("max_jobs", 12), 1, 100)
    max_attempts = _number(config.get("max_attempts", 3), 1, 5)
    refresh_hours = _number(config.get("refresh_hours", 24), 1, 744)
    raw_sources = config.get("sources")
    _require(isinstance(raw_sources, list) and 1 <= len(raw_sources) <= 100)
    today = datetime.fromtimestamp(time.time() if now is None else now, UTC)
    month_index = today.year * 12 + today.month - 1
    sources, seen = [], set()
    with closing(
        sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        source_table = db.execute(
            "SELECT type FROM sqlite_master WHERE name='provider_sources'"
        ).fetchone()
        _require(source_table is None or source_table[0] == "table")
        for item in raw_sources:
            _require(isinstance(item, dict))
            _require(
                set(item)
                <= {
                    "workspace",
                    "product_id",
                    "source_id",
                    "package_name",
                    "bucket",
                    "credentials_file",
                    "months_back",
                    "breakdowns",
                }
            )
            workspace, product_id = (
                _text(item.get("workspace")),
                _text(item.get("product_id")),
            )
            source_id = _text(item.get("source_id"), 63)
            package = _text(item.get("package_name"))
            bucket = _text(item.get("bucket"))
            _require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", source_id))
            _require(re.fullmatch(r"pubsite_prod_(?:rev_)?[0-9]{1,40}", bucket))
            credential_path = _path(item.get("credentials_file"))
            months_back = _number(item.get("months_back", 3), 1, 24)
            breakdowns = item.get("breakdowns", ["country", "traffic_source"])
            _require(isinstance(breakdowns, list) and 1 <= len(breakdowns) <= 2)
            _require(all(b in ("country", "traffic_source") for b in breakdowns))
            _require(len(set(breakdowns)) == len(breakdowns))
            key = (product_id, source_id)
            _require(key not in seen)
            seen.add(key)
            product = db.execute(
                "SELECT config FROM products WHERE id=? AND workspace=? AND archived=0",
                (product_id, workspace),
            ).fetchone()
            _require(product is not None)
            product_config = json.loads(product["config"])
            _require(
                isinstance(product_config, dict)
                and product_config.get("android_package") == package
            )
            existing = (
                db.execute(
                    "SELECT * FROM provider_sources WHERE product_id=? AND source_id=?",
                    key,
                ).fetchone()
                if source_table
                else None
            )
            if existing:
                _require(
                    existing["provider"] == "google_play"
                    and existing["package_name"] == package
                    and existing["bucket"] == bucket
                )
            months = tuple(
                f"{(month_index - offset) // 12:04d}-"
                f"{(month_index - offset) % 12 + 1:02d}"
                for offset in range(months_back)
            )
            downloader = downloader_factory(credential_path)
            sources.append(
                Source(
                    workspace,
                    product_id,
                    source_id,
                    package,
                    bucket,
                    months,
                    tuple(breakdowns),
                    downloader,
                    "existing" if existing else "new",
                    bool(existing["enabled"]) if existing else True,
                )
            )
    return Plan(
        db_path, public_url, tuple(sources), max_jobs, max_attempts, refresh_hours
    )


def run_batch(
    plan,
    *,
    force=False,
    now=None,
    clock=None,
    should_stop=None,
    on_source=None,
    on_progress=None,
):
    """Run bounded attempts, round-robin over configured sources; no waiting.

    force retries terminal jobs but cannot steal active leases or reset backoff.
    Existing eligible jobs outside the current window are also drained.
    """
    _require(type(force) is bool)
    should_stop = should_stop or (lambda: False)
    on_source = on_source or (lambda source, status: None)
    on_progress = on_progress or (lambda: None)
    # Recheck file existence before constructing a service that initializes schemas.
    _require(plan.db_path.is_file() and not plan.db_path.is_symlink())
    service = Service(plan.db_path, plan.public_url)
    clock = clock or (time.time if now is None else lambda: now)
    reports = StoreReports(service, clock=clock)
    jobs = SyncJobs(reports, clock=clock)
    source_results, active, results = [], [], []
    for source in plan.sources:
        if should_stop():
            break
        on_progress()
        status = {"product_id": source.product_id, "source_id": source.source_id}
        try:
            bound = reports.bind_google_play(
                source.workspace,
                source.product_id,
                source.source_id,
                source.package_name,
                source.bucket,
            )
            if not bound["enabled"]:
                status["status"] = "disabled"
            else:
                jobs.enqueue(
                    source.workspace,
                    source.product_id,
                    source.source_id,
                    source.months,
                    source.breakdowns,
                    force=force,
                    max_attempts=plan.max_attempts,
                    refresh_after=plan.refresh_hours * 3600,
                )
                status["status"] = "scheduled"
                active.append((source, status))
        except ServiceError:
            status["status"] = "source_unavailable"
        source_results.append(status)
        on_source(source, status)
    while active and len(results) < plan.max_jobs and not should_stop():
        for source, status in list(active):
            if should_stop():
                break
            on_progress()
            try:
                result = jobs.run_one(
                    source.downloader,
                    source.workspace,
                    source.product_id,
                    source.source_id,
                )
            except ServiceError:
                status["status"] = "source_unavailable"
                active.remove((source, status))
                continue
            on_progress()
            if result is None:
                active.remove((source, status))
                continue
            results.append(
                result
                | {"product_id": source.product_id, "source_id": source.source_id}
            )
            if len(results) >= plan.max_jobs:
                break
    return {
        "mode": "run",
        "status": "stopped" if should_stop() else "batch_finished",
        "attempted": len(results),
        "limit": plan.max_jobs,
        "sources": source_results,
        "results": results,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="Private operator JSON file")
    parser.add_argument("--run", action="store_true", help="Execute one bounded batch")
    parser.add_argument(
        "--force", action="store_true", help="Retry terminal jobs (requires --run)"
    )
    args = parser.parse_args(argv)
    try:
        _require(not args.force or args.run)
        plan = prepare(args.config)
        result = run_batch(plan, force=args.force) if args.run else plan.preview()
        failed = any(r["status"] != "succeeded" for r in result.get("results", []))
        failed |= any(
            s.get("status") == "source_unavailable" for s in result["sources"]
        )
        code = 1 if failed else 0
    except ConfigurationError:
        result, code = {"status": "error", "error_code": "configuration"}, 2
    except sqlite3.Error:
        result, code = {"status": "error", "error_code": "storage"}, 1
    except KeyboardInterrupt:
        result, code = {"status": "error", "error_code": "interrupted"}, 130
    print(json.dumps(result, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
