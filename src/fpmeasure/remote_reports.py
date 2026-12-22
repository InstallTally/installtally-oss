"""Store-report operations for the bearer-backed stdio bridge.

The hosted service owns workspace authorization, report storage and jobs. No
provider keys, bucket configuration, SQLite access or downloader exists here.
"""

import re

from fpmeasure.service import ServiceError


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", value):
        raise ServiceError("Invalid identifier")
    return value


class RemoteReportSources:
    def __init__(self, service):
        self.service = service

    @staticmethod
    def _path(product, source=None):
        path = f"/v1/products/{_id(product)}/store-sources"
        return path + "/" + _id(source) if source is not None else path

    def list_sources(self, workspace, product_id, *, limit=100, offset=0):
        return self.service.call(
            "GET", self._path(product_id), params={"limit": limit, "offset": offset}
        )

    def list_reports(self, workspace, product_id, source_id, *, limit=100, offset=0):
        return self.service.call(
            "GET",
            self._path(product_id, source_id) + "/reports",
            params={"limit": limit, "offset": offset},
        )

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
        params = {"limit": limit, "offset": offset}
        if revision is not None:
            params["revision"] = revision
        return self.service.call(
            "GET",
            self._path(product_id, source_id)
            + f"/reports/{_id(month)}/{_id(breakdown)}",
            params=params,
        )

    def list_jobs(self, workspace, product_id, source_id, *, limit=100, offset=0):
        return self.service.call(
            "GET",
            self._path(product_id, source_id) + "/jobs",
            params={"limit": limit, "offset": offset},
        )

    def set_enabled(self, workspace, product_id, source_id, enabled):
        return self.service.call(
            "PUT", self._path(product_id, source_id), {"enabled": enabled}
        )

    def request_sync(
        self, workspace, product_id, source_id, months, breakdowns=None, force=False
    ):
        body = {"months": months, "force": force}
        if breakdowns is not None:
            body["breakdowns"] = breakdowns
        return self.service.call(
            "POST", self._path(product_id, source_id) + "/sync", body
        )


class RemoteAppleReportSources:
    """Fixed hosted Apple read paths. Workspace is resolved by the remote bearer."""

    def __init__(self, service):
        self.service = service

    @staticmethod
    def _path(product, source=None):
        path = f"/v1/products/{_id(product)}/app-store-sources"
        return path + "/" + _id(source) if source is not None else path

    def _get(self, path, **params):
        return self.service.call(
            "GET", path, params={k: v for k, v in params.items() if v is not None}
        )

    def list_sources(self, workspace, product_id, *, limit=100, after=None):
        return self._get(self._path(product_id), limit=limit, after=after)

    def get_source(self, workspace, product_id, source_id):
        return self._get(self._path(product_id, source_id))

    def list_periods(self, workspace, product_id, source_id, *, limit=100, before=None):
        return self._get(
            self._path(product_id, source_id) + "/periods", limit=limit, before=before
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
        return self._get(
            self._path(product_id, source_id) + "/periods/" + _id(period_start),
            limit=limit,
            offset=offset,
            revision=revision,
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
        return self._get(
            self._path(product_id, source_id) + "/jobs",
            limit=limit,
            before_processing_date=before_processing_date,
            before_instance_id=before_instance_id,
        )
