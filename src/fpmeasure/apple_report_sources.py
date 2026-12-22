"""Read-only Apple evidence shared by REST, the private app API and MCP.

Callers authorize the current workspace/role. Reads never initialize tables,
fetch from Apple, accept keys or change a source. Custody has its own owner API.
"""

import json
import re
from asyncio import to_thread

from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.app_store_jobs import AppleJobs
from fpmeasure.app_store_reports import AppStoreReports, _day
from fpmeasure.app_store_worker import read_status
from fpmeasure.connectors.app_store import ReportError, _identifier
from fpmeasure.service import ServiceError
from fpmeasure.store_reports import _integer


def _source_id(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9_-]{0,62}", value
    ):
        raise ServiceError("Invalid Apple source cursor")
    return value


class AppleReportSources:
    def __init__(self, service):
        self.service = service
        self.reports = AppStoreReports(service, initialize=False)
        self.jobs = AppleJobs(self.reports, initialize=False)

    def _ready(self, workspace, product_id, *, required=True):
        self.service.get_product(workspace, product_id)
        names = {
            "app_store_sources",
            "app_store_instances",
            "app_store_periods",
            "app_store_rows",
        }
        with self.service.db() as db:
            kinds = {
                r["name"]: r["type"]
                for r in db.execute(
                    "SELECT name,type FROM sqlite_master WHERE name IN (?,?,?,?)",
                    tuple(sorted(names)),
                )
            }
        if not kinds and not required:
            return False
        if any(kinds.get(name) != "table" for name in names):
            raise ServiceError("Apple report storage is not configured")
        return True

    def _observed(self, db, source):
        return self.reports._public_source(source) | {
            "metric": "app_store_download_events",
            "date_basis": "event_period_start",
            **read_status(db, source["product_id"], source["source_id"]),
        }

    def list_sources(self, workspace, product_id, *, limit=100, after=None):
        _integer(limit, 1, 1000)
        if after is not None:
            _source_id(after)
        if not self._ready(workspace, product_id, required=False):
            return {"sources": [], "next_after": None}
        with self.service.db() as db:
            db.execute("BEGIN")
            product = self.service._product(db, workspace, product_id)
            rows = db.execute(
                "SELECT * FROM app_store_sources WHERE product_id=? AND "
                "(? IS NULL OR source_id>?) ORDER BY source_id LIMIT ?",
                (product_id, after, after, limit + 1),
            ).fetchall()
            if any(
                r["app_id"] != json.loads(product["config"]).get("ios_app_id")
                for r in rows
            ):
                raise ServiceError("Source identity no longer matches product")
            return {
                "sources": [self._observed(db, r) for r in rows[:limit]],
                "next_after": rows[limit - 1]["source_id"]
                if len(rows) > limit
                else None,
            }

    def get_source(self, workspace, product_id, source_id):
        self._ready(workspace, product_id)
        with self.service.db() as db:
            db.execute("BEGIN")
            return self._observed(
                db, self.reports._source(db, workspace, product_id, source_id)
            )

    def list_periods(self, workspace, product_id, source_id, *, limit=100, before=None):
        self._ready(workspace, product_id)
        return self.reports.list_periods(
            workspace, product_id, source_id, limit=limit, before=before
        )

    def get_period(
        self,
        workspace,
        product_id,
        source_id,
        period_start,
        *,
        limit=500,
        offset=0,
        revision=None,
    ):
        self._ready(workspace, product_id)
        return self.reports.read_period(
            workspace,
            product_id,
            source_id,
            period_start,
            limit=limit,
            offset=offset,
            expected_revision=revision,
        )

    def list_jobs(
        self,
        workspace,
        product_id,
        source_id,
        *,
        limit=100,
        before_processing_date=None,
        before_instance_id=None,
    ):
        self._ready(workspace, product_id)
        _integer(limit, 1, 1000)
        if (before_processing_date is None) != (before_instance_id is None):
            raise ServiceError("Both Apple job cursor fields are required")
        before = (
            None
            if before_processing_date is None
            else {
                "processing_date": before_processing_date,
                "instance_id": before_instance_id,
            }
        )
        # Validate even for a source whose job queue has not been initialized.
        if before is not None:
            _day(before_processing_date)
            try:
                _identifier(before_instance_id)
            except ReportError:
                raise ServiceError("Invalid Apple job cursor") from None
        with self.service.db() as db:
            db.execute("BEGIN")
            self.reports._source(db, workspace, product_id, source_id)
            kind = db.execute(
                "SELECT type FROM sqlite_master WHERE name='app_store_sync_jobs'"
            ).fetchone()
            if kind is None:
                return {
                    "jobs": [],
                    "next_before": None,
                    "queue_state": "not_configured",
                }
            if kind[0] != "table":
                raise ServiceError("Apple job storage is not configured")
        return self.jobs.list_jobs(
            workspace, product_id, source_id, limit=limit, before=before
        ) | {"queue_state": "ready"}

    def routes(self, owner):
        """Explicit fixed read mappings; also reused by BrowserAPI.routes."""
        base = "/v1/products/{product_id}/app-store-sources"
        routes = []
        for suffix, operation, strings, numbers in [
            ("", self.list_sources, {"after"}, {"limit"}),
            ("/{source_id}", self.get_source, set(), set()),
            ("/{source_id}/periods", self.list_periods, {"before"}, {"limit"}),
            (
                "/{source_id}/periods/{period_start}",
                self.get_period,
                set(),
                {"limit", "offset", "revision"},
            ),
            (
                "/{source_id}/jobs",
                self.list_jobs,
                {"before_processing_date", "before_instance_id"},
                {"limit"},
            ),
        ]:

            def handler(operation, strings, numbers):
                async def read(request):
                    options = {}
                    for key, value in request.query_params.multi_items():
                        if (
                            key in options
                            or key not in strings | numbers
                            or len(value) > 200
                        ):
                            raise ServiceError(
                                "Invalid Apple report pagination options"
                            )
                        if key in numbers:
                            if (
                                not value.isascii()
                                or not value.isdigit()
                                or len(value) > 9
                            ):
                                raise ServiceError(
                                    "Invalid Apple report pagination options"
                                )
                            value = int(value)
                        options[key] = value
                    result = await to_thread(
                        operation, owner(), **request.path_params, **options
                    )
                    return JSONResponse(result)

                return read

            routes.append(Route(base + suffix, handler(operation, strings, numbers)))
        return routes
