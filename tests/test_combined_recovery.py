"""A quarantined synthetic restore composes accounts, grants and both key vaults."""

import asyncio
import base64
import hashlib
import sqlite3
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient
from test_app_store_connections import (
    authority,
)
from test_app_store_connections import (
    connect as connect_apple,
)
from test_app_store_connections import (
    keys as apple_keys,
)
from test_app_store_connections import (
    run as run_apple,
)
from test_app_store_connections import state as state
from test_app_store_reports import APP
from test_play_connections import (
    BUCKET,
    PACKAGE,
)
from test_play_connections import (
    connect as connect_play,
)
from test_play_connections import (
    keys as play_keys,
)
from test_play_connections import private_key as private_key
from test_play_connections import setup as setup

from fpmeasure.accounts import AccountError, Accounts, PermissionDenied
from fpmeasure.app_store_connections import AppleConnections
from fpmeasure.connectors.app_store_download import AppleDownloadError
from fpmeasure.connectors.google_play_download import DownloadError
from fpmeasure.oauth_grants import READ, OAuthGrants
from fpmeasure.play_connections import PlayConnections
from fpmeasure.recovery_auth import invalidate_restored_auth
from fpmeasure.server import create_app
from fpmeasure.service import Service
from fpmeasure.sync_worker import run_batch


def issue(grants, account, workspace):
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(b"x" * 43).digest())
        .rstrip(b"=")
        .decode()
    )
    code = grants.issue_code(
        account,
        workspace,
        "recovery-fixture",
        "https://client.example.test/callback",
        challenge,
        [READ],
    )
    return code.grant_id, grants.exchange_code("recovery-fixture", code.code)


def test_quarantined_restore_preserves_keys_and_reconciles_auth_revocations(
    setup, state, tmp_path
):
    s = setup
    connect_play(s)
    assert run_batch(s.vault.worker_plan())["results"][0]["status"] == "succeeded"
    play_snapshot = s.vault.reports.list_snapshots(s.ws, s.product, "play")[0]
    play_report = s.vault.reports.read_snapshot(
        s.ws, s.product, "play", play_snapshot["month"], play_snapshot["breakdown"]
    )
    apple_product = s.service.create_product(
        s.ws, "apple-recovery", "Apple recovery", ios_app_id=APP
    )["id"]
    apple = SimpleNamespace(
        **(
            vars(state)
            | {
                "service": s.service,
                "accounts": s.accounts,
                "owner": s.owner,
                "ws": s.ws,
                "product": apple_product,
            }
        )
    )
    apple.vault = AppleConnections(
        s.accounts,
        apple_keys(),
        clock=lambda: apple.now[0],
        downloader_factory=apple.factory,
    )
    connect_apple(apple)
    assert run_apple(apple, authority(apple))["status"] == "succeeded"
    grants = OAuthGrants(s.accounts, s.service.public_url + "/mcp")
    old_session = s.accounts._start_session(s.owner)
    s.accounts.logout(old_session.token)
    old_id, old_tokens = issue(grants, s.owner, s.ws)
    grants.revoke_grant(s.owner, old_id)
    live_session = s.accounts._start_session(s.owner)
    live_id, live_tokens = issue(grants, s.owner, s.ws)
    _, viewer_tokens = issue(grants, s.viewer, s.ws)

    backup = tmp_path / "combined-restored.sqlite"
    with s.service.db() as original, sqlite3.connect(backup) as target:
        original.backup(target)
    # Changes after this recovery point are not magically included in a backup.
    s.accounts.logout_all(live_session.token)
    grants.revoke_grant(s.owner, live_id)
    s.accounts.remove_member(s.owner, s.ws, s.viewer)
    assert grants.load_access(live_tokens.access_token) is None
    assert grants.load_access(viewer_tokens.access_token) is None

    restored = Service(backup, s.service.public_url)
    accounts = Accounts(restored)
    recovered_grants = OAuthGrants(accounts, grants.resource)
    recovered_play = PlayConnections(
        accounts, play_keys(), downloader_factory=s.factory
    )
    recovered_apple = AppleConnections(
        accounts,
        apple_keys(),
        clock=lambda: apple.now[0],
        downloader_factory=apple.factory,
    )
    assert len(restored.list_products(s.ws)) == 2
    with restored.db() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(AccountError):
        accounts.authenticate(old_session.token)
    assert recovered_grants.load_access(old_tokens.access_token) is None
    # Quarantine is essential: revocations newer than the snapshot can return.
    assert accounts.authenticate(live_session.token) == s.owner
    assert recovered_grants.load_access(live_tokens.access_token) is not None
    assert recovered_grants.load_access(viewer_tokens.access_token) is not None

    assert recovered_play.get(s.owner, s.ws, s.product, "play") == s.vault.get(
        s.owner, s.ws, s.product, "play"
    )
    assert (
        recovered_play.reports.read_snapshot(
            s.ws, s.product, "play", play_snapshot["month"], play_snapshot["breakdown"]
        )
        == play_report
    )
    assert recovered_apple.get(
        s.owner, s.ws, apple_product, "apple"
    ) == apple.vault.get(s.owner, s.ws, apple_product, "apple")
    with pytest.raises(PermissionDenied):
        recovered_play.get(s.viewer, s.ws, s.product, "play")
    assert (
        recovered_apple.reports.read_period(s.ws, apple_product, "apple", "2026-10-30")[
            "rows"
        ][0]["count"]
        == 10
    )
    selection = {
        "bucket": BUCKET,
        "package_name": PACKAGE,
        "month": "2026-11",
        "breakdown": "country",
    }
    assert recovered_play.worker_plan().sources[0].downloader.fetch(**selection).data
    auth = recovered_apple.worker_source(s.ws, apple_product, "apple")
    apple_selection = {
        "app_id": APP,
        "request_id": "request-1",
        "report_id": "report-1",
        "variant": "standard",
        "granularity": "DAILY",
    }
    assert asyncio.run(auth.downloader.list_instances(**apple_selection))

    # Separately protected master keys are necessary, not just the database file.
    before = len(s.calls), len(apple.calls)
    for key_id in ["other", "first"]:
        wrong = {
            "active_key": key_id,
            "keys": {key_id: base64.urlsafe_b64encode(b"b" * 32).decode()},
        }
        missing_play = PlayConnections(
            accounts,
            type(recovered_play.keys).from_config(wrong),
            downloader_factory=s.factory,
        )
        with pytest.raises(DownloadError):
            missing_play.worker_plan().sources[0].downloader.fetch(**selection)
        missing_apple = AppleConnections(
            accounts,
            type(recovered_apple.keys).from_config(wrong),
            clock=lambda: apple.now[0],
            downloader_factory=apple.factory,
        )
        with pytest.raises(AppleDownloadError):
            asyncio.run(
                missing_apple.worker_source(
                    s.ws, apple_product, "apple"
                ).downloader.list_instances(**apple_selection)
            )
    assert (len(s.calls), len(apple.calls)) == before

    # Reconcile known post-snapshot changes before making this instance reachable.
    accounts.logout_all(live_session.token)
    recovered_grants.revoke_grant(s.owner, live_id)
    accounts.remove_member(s.owner, s.ws, s.viewer)
    with pytest.raises(AccountError):
        accounts.authenticate(live_session.token)
    for tokens in [old_tokens, live_tokens, viewer_tokens]:
        assert recovered_grants.load_access(tokens.access_token) is None
    accounts.set_member(s.owner, s.ws, s.viewer, "viewer")
    assert recovered_grants.load_access(viewer_tokens.access_token) is None
    # The offline fallback invalidates all credentials without touching either vault.
    uncertain_session = accounts._start_session(s.owner)
    _, uncertain_tokens = issue(recovered_grants, s.owner, s.ws)
    reset = invalidate_restored_auth(
        backup, apply=True, quarantined=True, now=s.clock[0]
    )
    assert reset["counts"]["account_sessions"] == 1
    assert reset["counts"]["oauth_grants"] == 1
    with pytest.raises(AccountError):
        accounts.authenticate(uncertain_session.token)
    assert recovered_grants.load_access(uncertain_tokens.access_token) is None
    assert recovered_play.worker_plan().sources[0].downloader.fetch(**selection).data
    assert asyncio.run(
        recovered_apple.worker_source(
            s.ws, apple_product, "apple"
        ).downloader.list_instances(**apple_selection)
    )
    assert (
        recovered_play.reports.read_snapshot(
            s.ws, s.product, "play", play_snapshot["month"], play_snapshot["breakdown"]
        )
        == play_report
    )
    assert (
        recovered_apple.reports.read_period(s.ws, apple_product, "apple", "2026-10-30")[
            "rows"
        ][0]["count"]
        == 10
    )
    fresh_id, fresh_tokens = issue(recovered_grants, s.owner, s.ws)
    with TestClient(
        create_app(restored, {}, oauth_grants=recovered_grants),
        base_url=restored.public_url,
    ) as client:

        def call(token):
            return client.post(
                "/mcp",
                headers={
                    "Authorization": "Bearer " + token,
                    "Accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "list_products", "arguments": {}},
                },
            )

        assert call(live_tokens.access_token).status_code == 401
        result = call(fresh_tokens.access_token)
        assert result.status_code == 200
        assert len(result.json()["result"]["structuredContent"]["result"]) == 2
    recovered_grants.revoke_grant(s.owner, fresh_id)
    raw = backup.read_bytes()
    for secret in [
        s.info["private_key"],
        apple.info["private_key"],
        live_session.token,
        live_tokens.access_token,
    ]:
        assert secret.encode() not in raw
