"""Customer-safe provider operations shared by HTTP, MCP and the app.

Callers enforce current role/scope. Source enrollment, credentials, networking
and schema initialization belong to the trusted operator worker, never reads.
"""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from fpmeasure.service import ServiceError
from fpmeasure.store_reports import StoreReports, _integer
from fpmeasure.sync_jobs import SyncJobs
from fpmeasure.worker_runtime import read_status


class SourceEnabledInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool


class StoreSyncInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    months: list[str] = Field(min_length=1, max_length=24)
    breakdowns: list[Literal["country", "traffic_source"]] = Field(
        default_factory=lambda: ["country", "traffic_source"],
        min_length=1,
        max_length=2,
    )
    force: bool = False


class ReportSources:
    def __init__(self, service):
        self.service = service
        self.reports = StoreReports(service, initialize=False)
        self.jobs = SyncJobs(self.reports, initialize=False)

    def _ready(self, workspace, product_id, *, required=True, jobs=False):
        self.service.get_product(workspace, product_id)
        names = {
            "provider_sources",
            "provider_report_snapshots",
            "provider_report_rows",
        }
        if jobs:
            names.add("provider_sync_jobs")
        with self.service.db() as db:
            kinds = {
                row["name"]: row["type"]
                for row in db.execute(
                    "SELECT name,type FROM sqlite_master WHERE name IN (?,?,?,?)",
                    (*sorted(names),)
                    if jobs
                    else (*sorted(names), "provider_sync_jobs"),
                )
            }
        if not kinds and not required:
            return False
        if any(kinds.get(name) != "table" for name in names):
            raise ServiceError("Store report storage is not configured")
        return True

    @staticmethod
    def _page(items, name, limit, offset):
        # Indexes are live, not revision-pinned; a final candidate page may be empty.
        return {
            name: items,
            "next_offset": offset + limit if len(items) == limit else None,
        }

    def list_sources(self, workspace, product_id, *, limit=100, offset=0):
        _integer(limit, 1, 1000)
        _integer(offset, 0, 100_000)
        if not self._ready(workspace, product_id, required=False):
            return self._page([], "sources", limit, offset)
        with self.service.db() as db:
            db.execute("BEGIN")
            product = self.service._product(db, workspace, product_id)
            items = []
            for row in db.execute(
                "SELECT * FROM provider_sources WHERE product_id=? "
                "ORDER BY source_id LIMIT ? OFFSET ?",
                (product_id, limit, offset),
            ):
                if row["provider"] != "google_play" or row[
                    "package_name"
                ] != json.loads(product["config"]).get("android_package"):
                    raise ServiceError("Source identity no longer matches product")
                items.append(
                    self.reports._public_source(row)
                    | {
                        "metric": "store_listing_acquisitions",
                        "date_basis": "store_listing_visit_date",
                        "sync_mode": "queued",
                        "worker": read_status(db, product_id, row["source_id"]),
                    }
                )
        return self._page(items, "sources", limit, offset)

    def list_reports(self, workspace, product_id, source_id, *, limit=100, offset=0):
        self._ready(workspace, product_id)
        _integer(offset, 0, 100_000)
        items = self.reports.list_snapshots(
            workspace, product_id, source_id, limit=limit, offset=offset
        )
        return self._page(items, "reports", limit, offset)

    def get_source(self, workspace, product_id, source_id):
        self._ready(workspace, product_id)
        with self.service.db() as db:
            db.execute("BEGIN")
            return self.reports._public_source(
                self.reports._source(db, workspace, product_id, source_id)
            ) | {"worker": read_status(db, product_id, source_id)}

    def get_report(
        self,
        workspace,
        product_id,
        source_id,
        month,
        breakdown,
        *,
        limit=500,
        offset=0,
        revision=None,
    ):
        self._ready(workspace, product_id)
        return self.reports.read_snapshot(
            workspace,
            product_id,
            source_id,
            month,
            breakdown,
            limit=limit,
            offset=offset,
            revision=revision,
        )

    def list_jobs(self, workspace, product_id, source_id, *, limit=100, offset=0):
        self._ready(workspace, product_id, jobs=True)
        _integer(offset, 0, 100_000)
        items = self.jobs.list_jobs(
            workspace, product_id, source_id, limit=limit, offset=offset
        )
        return self._page(items, "jobs", limit, offset)

    def set_enabled(self, workspace, product_id, source_id, enabled):
        self._ready(workspace, product_id)
        return self.reports.set_enabled(workspace, product_id, source_id, enabled)

    def request_sync(
        self, workspace, product_id, source_id, months, breakdowns=None, force=False
    ):
        self._ready(workspace, product_id, jobs=True)
        try:
            data = StoreSyncInput.model_validate(
                {
                    "months": months,
                    "force": force,
                    **({"breakdowns": breakdowns} if breakdowns is not None else {}),
                }
            ).model_dump()
        except ValidationError:
            raise ServiceError("Invalid sync selection") from None
        jobs = self.jobs.enqueue(workspace, product_id, source_id, **data)
        queued = any(job["state"] == "queued" for job in jobs)
        return {
            "status": "queued" if queued else "unchanged",
            "jobs": jobs,
            "message": (
                "Queued work requires a configured worker; "
                "this does not prove new data or a running schedule."
                if queued
                else "No new work queued. Inspect job states and retry requirements."
            ),
        }
