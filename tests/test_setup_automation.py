"""Server-owned setup continuation outlives the AI session without keeping its token."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from fpmeasure.accounts import PermissionDenied
from fpmeasure.service import ServiceError
from fpmeasure.setup_automation import SetupAutomation, SetupRuntime

pytest_plugins = ["test_provider_setup_engine"]


def configure(store, state, **changes):
    _, setups, _, actor, ws, _, sid = state
    revision = setups.get(actor, ws, sid)["revision"]
    return store.configure(
        actor,
        ws,
        sid,
        enabled=True,
        expected_revision=revision,
        acknowledge_background_setup=True,
        **changes,
    )


def test_delayed_apple_report_resumes_on_server_restart_without_another_upload(
    engine, world
):
    from test_provider_setup_engine import discover

    service_engine, setups, apple, actor, ws, product, sid = engine
    store = SetupAutomation(setups)
    configure(store, engine)
    discover(engine, reports=[])
    first = SetupRuntime(store, service_engine).step()
    assert first["attempted"] == 1
    status = setups.get(actor, ws, sid)["background_setup"]
    assert status["state"] == "waiting_for_report_definition"
    assert status["next_attempt_at"] > world[-1][0]
    credential_revision = setups.get(actor, ws, sid)["revision"]
    world[-1][0] = status["next_attempt_at"]
    discover(engine)
    reopened = SetupAutomation(setups)
    assert SetupRuntime(reopened, service_engine).step()["state"] == "source_connected"
    assert (
        apple.get(actor, ws, product, "installtally-app-store")["credential_revision"]
        == 1
    )
    assert setups.get(actor, ws, sid)["revision"] == credential_revision + 1
    assert reopened.status_for(actor, ws, sid)["provider_access_verified"] is False
    assert SetupRuntime(reopened, service_engine).step()["attempted"] == 0
    with setups.service.db() as db:
        dump = "\n".join(db.iterdump())
    assert "BEGIN PRIVATE KEY" not in dump


def test_background_configuration_requires_owner_explicit_consent_and_current_revision(
    engine,
):
    store = SetupAutomation(engine[1])
    actor, ws, sid = engine[3], engine[4], engine[-1]
    revision = engine[1].get(actor, ws, sid)["revision"]
    with pytest.raises(ServiceError):
        store.configure(
            actor,
            ws,
            sid,
            enabled=True,
            expected_revision=revision,
            acknowledge_background_setup=False,
        )
    with pytest.raises(ServiceError):
        store.configure(
            actor,
            ws,
            sid,
            enabled=True,
            expected_revision=revision - 1,
            acknowledge_background_setup=True,
        )
    editor = engine[1].accounts._account_for_verified_identity(
        "https://id.example.test", "editor"
    )["id"]
    engine[1].accounts.set_member(actor, ws, editor, "editor")
    with pytest.raises(PermissionDenied):
        store.configure(
            editor,
            ws,
            sid,
            enabled=True,
            expected_revision=revision,
            acknowledge_background_setup=True,
        )
    first = configure(store, engine)
    assert configure(store, engine) == first


def test_upload_wakes_a_waiting_task_and_keeps_the_key_only_in_server_ciphertext(world):
    setups, _, actor, ws, product, clock = world
    store = SetupAutomation(setups)
    intent = setups.start(actor, ws, product, "app_store")
    store.configure(
        actor,
        ws,
        intent["id"],
        enabled=True,
        expected_revision=intent["revision"],
        acknowledge_background_setup=True,
    )
    assert (
        store.status_for(actor, ws, intent["id"])["state"] == "waiting_for_credentials"
    )
    ticket = setups.handoff(actor, ws, intent["id"])
    setups.accept_handoff(ticket["token"], {"private_key": "PRIVATE_SYNTHETIC_READER"})
    status = store.status_for(actor, ws, intent["id"])
    assert status["state"] == "queued" and status["next_attempt_at"] == clock[0]
    with setups.service.db() as db:
        assert "PRIVATE_SYNTHETIC_READER" not in "\n".join(db.iterdump())


@pytest.mark.parametrize(
    "change", ["disable", "cancel", "demote", "remove_readd", "replace_credentials"]
)
def test_revocation_or_reader_changes_during_discovery_prevent_source_commit(
    engine, change
):
    from test_provider_setup_engine import discover

    _, setups, apple, actor, ws, _, sid = engine
    store = SetupAutomation(setups)
    configure(store, engine)
    discover(engine)
    other = setups.accounts._account_for_verified_identity(
        "https://id.example.test", "other-owner"
    )["id"]
    setups.accounts.set_member(actor, ws, other, "owner")

    async def reports(*args):
        revision = setups.get(actor, ws, sid)["revision"]
        if change == "disable":
            store.configure(actor, ws, sid, enabled=False, expected_revision=revision)
        elif change == "cancel":
            setups.cancel(actor, ws, sid, expected_revision=revision)
        elif change == "demote":
            setups.accounts.set_member(other, ws, actor, "viewer")
        elif change == "remove_readd":
            setups.accounts.remove_member(other, ws, actor)
            setups.accounts.set_member(other, ws, actor, "owner")
        else:
            info = setups.credentials(actor, ws, sid)
            ticket = setups.handoff(actor, ws, sid)
            setups.accept_handoff(ticket["token"], info)
        return [{"report_id": "ready", "variant": "detailed"}]

    apple.discover_reports = reports
    SetupRuntime(store, engine[0]).step()
    with setups.service.db() as db:
        assert (
            db.execute("SELECT count(*) FROM app_store_credentials").fetchone()[0] == 0
        )


def test_lease_prevents_duplicate_binding_and_expires_for_crash_recovery(engine, world):
    from test_provider_setup_engine import discover

    store = SetupAutomation(engine[1])
    configure(store, engine)
    other = SetupAutomation(engine[1])
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda s: s.claim(), [store, other]))
    assert sum(c is not None for c in claims) == 1
    discover(engine)
    assert SetupRuntime(other, engine[0]).step()["attempted"] == 0
    world[-1][0] += store.LEASE_SECONDS + 1
    assert SetupRuntime(other, engine[0]).step()["state"] == "source_connected"


def test_missing_admin_is_a_durable_action_and_does_not_retry_every_tick(engine, world):
    from test_provider_setup_engine import discover

    store = SetupAutomation(engine[1])
    configure(store, engine)
    discover(engine, requests=[])
    assert SetupRuntime(store, engine[0]).step()["state"] == "needs_admin_bootstrap"
    world[-1][0] += 10000
    assert SetupRuntime(store, engine[0]).step()["attempted"] == 0


def test_transient_errors_are_redacted_and_retried_with_bounded_backoff(engine, world):
    async def broken(*args):
        raise RuntimeError("PRIVATE_PROVIDER_ERROR")

    engine[2].discover_requests = broken
    store = SetupAutomation(engine[1])
    configure(store, engine)
    SetupRuntime(store, engine[0]).step()
    status = store.status_for(engine[3], engine[4], engine[-1])
    assert (
        status["last_error"] == "internal" and status["next_attempt_at"] > world[-1][0]
    )
    assert "PRIVATE_PROVIDER_ERROR" not in str(status)
    assert SetupRuntime(store, engine[0]).step()["attempted"] == 0


def test_stopped_runtime_does_not_read_provider_or_decrypt_credentials(engine):
    store = SetupAutomation(engine[1])
    configure(store, engine)
    runtime = SetupRuntime(store, engine[0])
    assert runtime.stop()
    assert runtime.step()["status"] == "stopped"


def test_other_workspace_cannot_read_or_configure_background_task(engine):
    store = SetupAutomation(engine[1])
    configure(store, engine)
    foreign = engine[1].accounts.create_workspace(engine[3], "Other")["id"]
    with pytest.raises(ServiceError):
        store.status_for(engine[3], foreign, engine[-1])
    with pytest.raises(ServiceError):
        store.configure(
            engine[3],
            foreign,
            engine[-1],
            enabled=True,
            expected_revision=2,
            acknowledge_background_setup=True,
        )


def test_storage_failure_does_not_fabricate_a_provider_attempt(engine, monkeypatch):
    import sqlite3

    store = SetupAutomation(engine[1])
    runtime = SetupRuntime(store, engine[0])

    def broken():
        raise sqlite3.OperationalError("PRIVATE_STORAGE_ERROR")

    monkeypatch.setattr(store, "claim", broken)
    result = runtime.step()
    assert result["attempted"] == 0 and result["status"] == "error"
    assert "PRIVATE_" not in str(result)


def test_persistence_failure_after_attempt_does_not_crash_runtime(engine, monkeypatch):
    import sqlite3

    from test_provider_setup_engine import discover

    store = SetupAutomation(engine[1])
    configure(store, engine)
    discover(engine)

    def broken(*args):
        raise sqlite3.OperationalError("PRIVATE_STORAGE_ERROR")

    monkeypatch.setattr(store, "finish", broken)
    result = SetupRuntime(store, engine[0]).step()
    assert result["status"] == "error" and result["attempted"] == 1
    assert "PRIVATE_" not in str(result)


def test_background_setup_never_reenables_an_existing_paused_report_source(engine):
    from test_provider_setup_engine import advance, discover

    discover(engine)
    advance(engine)
    _, _, apple, actor, ws, product, _ = engine
    source = apple.get(actor, ws, product, "installtally-app-store")
    apple.set_enabled(
        actor,
        ws,
        product,
        "installtally-app-store",
        False,
        expected_revision=source["credential_revision"],
        expected_binding_revision=source["source"]["binding_revision"],
    )
    store = SetupAutomation(engine[1])
    configure(store, engine)
    assert SetupRuntime(store, engine[0]).step()["state"] == "source_paused"
    assert (
        apple.get(actor, ws, product, "installtally-app-store")["source"]["enabled"]
        is False
    )


def test_background_runtime_thread_starts_and_stops_with_no_pending_work(engine):
    store = SetupAutomation(engine[1])
    runtime = SetupRuntime(store, engine[0])
    runtime.start()
    assert runtime.is_alive()
    assert runtime.stop() and not runtime.is_alive()


def test_unavailable_server_encryption_key_is_not_mislabeled_as_owner_consent(engine):
    from fpmeasure.credential_keys import ProviderKeyRing

    store = SetupAutomation(engine[1])
    configure(store, engine)
    engine[1].keys = ProviderKeyRing("missing", {"missing": b"z" * 32})
    assert SetupRuntime(store, engine[0]).step()["state"] == "credentials_unavailable"
    assert store.status_for(engine[3], engine[4], engine[-1])["enabled"] is False


def test_success_promotes_the_reader_to_source_custody_and_removes_the_staging_copy(
    engine,
):
    from test_provider_setup_engine import discover

    store = SetupAutomation(engine[1])
    configure(store, engine)
    discover(engine)
    SetupRuntime(store, engine[0]).step()
    result = engine[1].get(engine[3], engine[4], engine[-1])
    assert result["credential_saved"] is True
    assert result["credential_location"] == "source"
    with engine[1].service.db() as db:
        staged = db.execute(
            "SELECT key_id,nonce,ciphertext FROM provider_setups WHERE id=?",
            (engine[-1],),
        ).fetchone()
        assert tuple(staged) == (None, None, None)
        assert (
            db.execute("SELECT ciphertext FROM app_store_credentials").fetchone()[0]
            is not None
        )


def test_resume_after_promotion_uses_existing_encrypted_source_reader(engine):
    from test_provider_setup_engine import discover

    service_engine, setups, _, actor, ws, _, sid = engine
    store = SetupAutomation(setups)
    configure(store, engine)
    discover(engine)
    runtime = SetupRuntime(store, service_engine)
    assert runtime.step()["state"] == "source_connected"
    saved = setups.get(actor, ws, sid)
    assert saved["credential_location"] == "source"
    assert configure(store, engine)["state"] == "queued"
    assert runtime.step()["state"] == "source_connected"
    assert setups.get(actor, ws, sid)["credential_location"] == "source"
