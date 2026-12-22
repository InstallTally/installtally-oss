"""A retained server reader hands off to the existing recurring importer."""

import pytest
from test_play_connections import BUCKET

from fpmeasure.provider_setup_engine import ProviderSetupEngine
from fpmeasure.provider_setups import ProviderSetups
from fpmeasure.setup_automation import SetupAutomation, SetupRuntime
from fpmeasure.worker_runtime import RuntimeWorker

pytest_plugins = ["test_play_connections"]


def test_background_google_waits_for_verified_bucket_then_imports_without_a_client_session(
    setup,
):
    s = setup
    intents = ProviderSetups(s.accounts, s.vault.keys)
    intent = intents.start(s.owner, s.ws, s.product, "google_play")
    ticket = intents.handoff(s.owner, s.ws, intent["id"])
    uploaded = intents.accept_handoff(ticket["token"], s.info)
    automation = SetupAutomation(intents)
    runtime = SetupRuntime(automation, ProviderSetupEngine(intents, play=s.vault))

    def enable(bucket=None):
        return automation.configure(
            s.owner,
            s.ws,
            intent["id"],
            enabled=True,
            expected_revision=uploaded["revision"],
            acknowledge_background_setup=True,
            bucket=bucket,
        )

    enable()
    assert runtime.step()["state"] == "needs_report_bucket"
    assert runtime.step()["attempted"] == 0
    enable(BUCKET)
    assert runtime.step()["state"] == "source_connected"
    assert s.calls == []
    assert (
        s.vault.get(s.owner, s.ws, s.product, intent["source_id"])[
            "credential_revision"
        ]
        == 1
    )
    importer = RuntimeWorker.from_connections(s.vault, interval_seconds=60)
    result = importer.step()
    assert result["attempted"] > 0
    assert any(item["status"] == "succeeded" for item in result["results"])
    assert s.calls
    report = s.service.report(s.ws, s.product)
    from fpmeasure.store_reports import StoreReports

    snapshots = StoreReports(s.service).list_snapshots(
        s.ws, s.product, intent["source_id"]
    )
    assert snapshots and snapshots[0]["row_count"] > 0
    assert report["totals"]["installs"] is None
    assert s.info["private_key"] not in str(report)
    assert runtime.step()["attempted"] == 0


def test_background_setup_cannot_retarget_an_already_connected_google_bucket(setup):
    from fpmeasure.service import ServiceError

    s = setup
    intents = ProviderSetups(s.accounts, s.vault.keys)
    intent = intents.start(s.owner, s.ws, s.product, "google_play")
    ticket = intents.handoff(s.owner, s.ws, intent["id"])
    uploaded = intents.accept_handoff(ticket["token"], s.info)
    store = SetupAutomation(intents)
    store.configure(
        s.owner,
        s.ws,
        intent["id"],
        enabled=True,
        expected_revision=uploaded["revision"],
        acknowledge_background_setup=True,
        bucket=BUCKET,
    )
    SetupRuntime(store, ProviderSetupEngine(intents, play=s.vault)).step()
    with pytest.raises(ServiceError, match="report bucket"):
        store.configure(
            s.owner,
            s.ws,
            intent["id"],
            enabled=True,
            expected_revision=intents.get(s.owner, s.ws, intent["id"])["revision"],
            acknowledge_background_setup=True,
            bucket="pubsite_prod_rev_999",
        )
