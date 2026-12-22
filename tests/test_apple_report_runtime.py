"""Real runtime/store evidence exposed by Apple read routes using fixture Apple I/O."""

import json
import time

from jsonschema import Draft202012Validator
from starlette.testclient import TestClient
from test_app_store_connections import connect
from test_app_store_connections import state as state
from test_app_store_worker import worker

from fpmeasure.public_contracts import build_openapi
from fpmeasure.server import create_app


def test_runtime_job_and_period_evidence_remain_distinct_and_source_scoped(state):
    s = state
    s.now[0] = int(time.time())
    connect(s)
    w = worker(s)
    base = f"/v1/products/{s.product}/app-store-sources/apple"
    auth = {"Authorization": "Bearer synthetic-read-key"}
    try:
        assert w.step()["attempted"] == 1
        calls = len(s.calls)
        with TestClient(
            create_app(s.service, {"synthetic-read-key": s.ws}),
            base_url=s.service.public_url,
        ) as client:
            observed = client.get(base, headers=auth).json()
            assert observed["worker"]["state"] == "waiting"
            assert (
                observed["discovery"]["state"] == "ready"
                and observed["discovery"]["instance_count"] == 1
            )
            periods = client.get(base + "/periods", headers=auth).json()
            assert periods["periods"][0]["completeness"] == "not_asserted"
            jobs = client.get(base + "/jobs", headers=auth).json()
            assert jobs["jobs"][0]["state"] == "succeeded"
            assert jobs["jobs"][0]["result"]["reported_period_count"] == 1
            schemas = build_openapi()["components"]
            for value, model in [
                (observed, "AppleObservedSource"),
                (periods, "ApplePeriods"),
                (jobs, "AppleJobs"),
            ]:
                Draft202012Validator(
                    {"$ref": "#/components/schemas/" + model, "components": schemas}
                ).validate(value)
            public = json.dumps([observed, periods, jobs])
            for secret in (
                s.info["private_key"],
                s.info["issuer_id"],
                s.info["key_id"],
                "owner_hash",
                "lease_hash",
                "ciphertext",
            ):
                assert secret not in public
            assert len(s.calls) == calls
            assert (
                client.get(base.replace(s.product, s.foreign), headers=auth).status_code
                == 400
            )
            with s.service.db() as db:
                db.execute(
                    "UPDATE app_store_worker SET lease_until=?", (int(time.time()) - 1,)
                )
            assert client.get(base, headers=auth).json()["worker"]["state"] == "stale"
            assert client.get(base + "/periods", headers=auth).json() == periods
    finally:
        w.stop()


def test_empty_successful_instance_has_no_period_and_no_zero_download_claim(state):
    from test_app_store_reports import APP, payload

    from fpmeasure.connectors.app_store import parse_download_instance
    from fpmeasure.connectors.app_store_download import DownloadedInstance

    s = state
    original = s.factory

    def empty_provider(**kwargs):
        provider = original(**kwargs)

        async def fetch(**selection):
            segments = {"part-1": payload([])}
            report = parse_download_instance(
                segments,
                app_id=APP,
                instance_id="instance-1",
                expected_segment_ids=["part-1"],
                processing_date="2026-11-01",
            )
            return DownloadedInstance(report, s.now[0], segments)

        provider.fetch = fetch
        return provider

    s.vault.downloader_factory = empty_provider
    connect(s)
    w = worker(s)
    try:
        assert w.step()["attempted"] == 1
        with TestClient(
            create_app(s.service, {"synthetic-key": s.ws}),
            base_url=s.service.public_url,
        ) as client:
            base = f"/v1/products/{s.product}/app-store-sources/apple"
            headers = {"Authorization": "Bearer synthetic-key"}
            assert (
                client.get(base + "/periods", headers=headers).json()["periods"] == []
            )
            assert (
                client.get(base + "/periods/2026-10-30", headers=headers).status_code
                == 404
            )
            job = client.get(base + "/jobs", headers=headers).json()["jobs"][0]
            assert (
                job["state"] == "succeeded"
                and job["result"]["reported_period_count"] == 0
            )
    finally:
        w.stop()
