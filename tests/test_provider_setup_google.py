"""The private setup reuses the existing Google custody/worker boundary."""

import asyncio

import pytest
from test_play_connections import BUCKET

from fpmeasure.provider_setup_engine import ProviderSetupEngine
from fpmeasure.provider_setups import ProviderSetups
from fpmeasure.service import ServiceError

pytest_plugins = ["test_play_connections"]


def test_google_private_setup_needs_a_verified_bucket_then_binds_without_rotation(
    setup,
):
    state = setup
    intents = ProviderSetups(state.accounts, state.vault.keys)
    intent = intents.start(state.owner, state.ws, state.product, "google_play")
    ticket = intents.handoff(state.owner, state.ws, intent["id"])
    intents.accept_handoff(ticket["token"], state.info)
    engine = ProviderSetupEngine(intents, play=state.vault)

    def advance(bucket=None):
        return asyncio.run(
            engine.advance(
                state.owner,
                state.ws,
                intent["id"],
                bucket=bucket,
                authorization=lambda *args: None,
            )
        )

    assert advance()["state"] == "needs_report_bucket"
    assert advance(BUCKET)["state"] == "source_connected"
    saved = state.vault.get(state.owner, state.ws, state.product, intent["source_id"])
    assert saved["credential_revision"] == 1
    assert saved["source"]["package_name"] == "com.example.orbit"
    assert advance(BUCKET)["state"] == "source_connected"
    assert (
        state.vault.get(state.owner, state.ws, state.product, intent["source_id"])[
            "credential_revision"
        ]
        == 1
    )
    assert state.calls == []  # No invented import/probe evidence from binding.


def test_google_commit_checks_the_current_authorization(setup):
    intents = ProviderSetups(setup.accounts, setup.vault.keys)
    intent = intents.start(setup.owner, setup.ws, setup.product, "google_play")
    ticket = intents.handoff(setup.owner, setup.ws, intent["id"])
    intents.accept_handoff(ticket["token"], setup.info)
    engine = ProviderSetupEngine(intents, play=setup.vault)
    checks = [0]

    def guard(*args):
        checks[0] += 1
        if checks[0] >= 6:
            raise ServiceError("Authorization changed")

    with pytest.raises(ServiceError, match="Authorization changed"):
        asyncio.run(
            engine.advance(
                setup.owner, setup.ws, intent["id"], bucket=BUCKET, authorization=guard
            )
        )
    with setup.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM provider_credentials").fetchone()[0] == 0
        )
