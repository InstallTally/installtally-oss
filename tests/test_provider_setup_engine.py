"""Report discovery and binding proceed through MCP without an owner panel."""

import asyncio

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from fpmeasure.app_store_connections import AppleConnections, AppleCredentialKeys
from fpmeasure.provider_setup_engine import ProviderSetupEngine
from fpmeasure.service import ServiceError

pytest_plugins = ["test_provider_setups"]


@pytest.fixture
def engine(world):
    setups, accounts, actor, ws, product, _ = world
    key = (
        ec.generate_private_key(ec.SECP256R1())
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    info = {
        "issuer_id": "12345678-1234-1234-1234-123456789012",
        "key_id": "ABCDEFGHIJ",
        "private_key": key,
    }
    apple = AppleConnections(
        accounts, AppleCredentialKeys("active", {"active": b"x" * 32})
    )
    setup = setups.start(actor, ws, product, "app_store")
    ticket = setups.handoff(actor, ws, setup["id"])
    setups.accept_handoff(ticket["token"], info)
    return (
        ProviderSetupEngine(setups, apple=apple),
        setups,
        apple,
        actor,
        ws,
        product,
        setup["id"],
    )


def advance(state, guard=lambda *args: None):
    engine, _, _, actor, ws, _, setup_id = state
    return asyncio.run(engine.advance(actor, ws, setup_id, authorization=guard))


def discover(state, requests=None, reports=None):
    apple = state[2]

    async def request(*args):
        return (
            requests
            if requests is not None
            else [{"request_id": "req-1", "access_type": "ONGOING", "stopped": False}]
        )

    async def report(*args):
        return (
            reports
            if reports is not None
            else [{"report_id": "rep-1", "variant": "detailed"}]
        )

    apple.discover_requests, apple.discover_reports = request, report


def test_apple_discovers_and_binds_detailed_daily_without_manual_ids_and_reuses_connection(
    engine,
):
    discover(engine)
    result = advance(engine)
    assert result["state"] == "source_connected"
    assert result["provider_access_verified"] is False
    _, _, apple, actor, ws, product, _ = engine
    connected = apple.get(actor, ws, product, "installtally-app-store")
    assert connected["source"]["variant"] == "detailed"
    assert connected["source"]["granularity"] == "DAILY"
    with engine[1].service.db() as db:
        assert (
            db.execute(
                "SELECT request_id FROM app_store_sources WHERE product_id=?",
                (product,),
            ).fetchone()[0]
            == "req-1"
        )
    assert connected["credential_revision"] == 1
    again = advance(engine)
    assert again["state"] == "source_connected"
    assert (
        apple.get(actor, ws, product, "installtally-app-store")["credential_revision"]
        == 1
    )


@pytest.mark.parametrize(
    "requests,reports,state",
    [
        ([], [], "needs_admin_bootstrap"),
        (None, [], "waiting_for_report_definition"),
        (
            None,
            [{"report_id": "standard", "variant": "standard"}],
            "waiting_for_report_definition",
        ),
        (
            None,
            [
                {"report_id": "a", "variant": "detailed"},
                {"report_id": "b", "variant": "detailed"},
            ],
            "ambiguous_report",
        ),
    ],
)
def test_pending_and_ambiguous_are_resumable_not_zero_or_connected(
    engine, requests, reports, state
):
    discover(engine, requests=requests, reports=reports)
    assert advance(engine)["state"] == state
    discover(engine)
    assert advance(engine)["state"] == "source_connected"


def test_revocation_between_discovery_and_source_write_is_denied(engine):
    discover(engine)
    revoked = [False]

    async def report(*args):
        revoked[0] = True
        return [{"report_id": "rep-1", "variant": "detailed"}]

    engine[2].discover_reports = report

    def guard(*args):
        if revoked[0]:
            raise ServiceError("Authorization revoked")

    with pytest.raises(ServiceError, match="Authorization revoked"):
        advance(engine, guard)
    with engine[1].service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM app_store_credentials").fetchone()[0] == 0
        )


def test_late_credential_replacement_cannot_bind_the_previous_reader(engine):
    discover(engine)
    _, setups, apple, actor, ws, _, setup_id = engine

    async def report(*args):
        info = setups.credentials(actor, ws, setup_id)
        ticket = setups.handoff(actor, ws, setup_id)
        setups.accept_handoff(ticket["token"], info)
        return [{"report_id": "rep-1", "variant": "detailed"}]

    apple.discover_reports = report
    with pytest.raises(ServiceError, match="changed"):
        advance(engine)
    with setups.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM app_store_credentials").fetchone()[0] == 0
        )
