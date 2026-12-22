"""Resume owner-authorized store discovery/binding with already staged credentials."""

from asyncio import to_thread
from functools import partial

from fpmeasure.app_store_connections import AppleConnectionNotFound
from fpmeasure.connectors.app_store_download import AppleDownloadError
from fpmeasure.play_connections import ConnectionNotFound
from fpmeasure.service import ServiceError


class ProviderSetupEngine:
    def __init__(self, setups, *, apple=None, play=None):
        if any(
            item is not None and item.accounts is not setups.accounts
            for item in (apple, play)
        ):
            raise ValueError("Provider setup must use matching accounts")
        self.setups, self.apple, self.play = setups, apple, play

    async def advance(self, actor, workspace, setup_id, *, authorization, bucket=None):
        setup = await to_thread(
            self.setups.get, actor, workspace, setup_id, authorization=authorization
        )

        def guard(db, current_actor, current_workspace):
            authorization(db, current_actor, current_workspace)
            row = self.setups._row(db, actor, workspace, setup_id)
            self.setups._active(row)
            self.setups._revision(row, setup["revision"])

        def check():
            with self.setups.service.db() as db:
                db.execute("BEGIN IMMEDIATE")
                guard(db, actor, workspace)

        def result(state):
            return {
                "setup_id": setup_id,
                "provider": setup["provider"],
                "state": state,
                "source_id": setup["source_id"],
                "provider_access_verified": False,
            }

        await to_thread(check)
        connection = self.apple if setup["provider"] == "app_store" else self.play
        if connection is None:
            return result("provider_not_enabled")
        args = (actor, workspace, setup["product_id"])
        try:
            existing = await to_thread(connection.get, *args, setup["source_id"])
        except (AppleConnectionNotFound, ConnectionNotFound):
            existing = None
        await to_thread(check)
        if existing is not None:
            # A resume must never rotate or resurrect a paused/disconnected source.
            state = (
                "source_connected"
                if existing["credential_state"] == "configured"
                else "source_disconnected"
            )
            if state == "source_connected" and not existing["source"]["enabled"]:
                state = "source_paused"
            return result(state)
        if not setup["credential_saved"]:
            return result("needs_private_credentials")
        credentials = await to_thread(
            self.setups.credentials, actor, workspace, setup_id
        )
        await to_thread(check)
        if setup["provider"] == "google_play":
            if bucket is None:
                return result("needs_report_bucket")
            connect = partial(
                connection.connect,
                *args,
                setup["source_id"],
                bucket,
                credentials,
                authorization=guard,
            )
        else:
            if bucket is not None:
                raise ServiceError("Google report bucket does not apply to App Store")
            try:
                requests = await connection.discover_requests(*args, credentials)
                await to_thread(check)
                active = [
                    r
                    for r in requests
                    if r["access_type"] == "ONGOING" and not r["stopped"]
                ]
                if not active:
                    return result("needs_admin_bootstrap")
                if len(active) != 1:
                    return result("ambiguous_request")
                request_id = active[0]["request_id"]
                reports = await connection.discover_reports(
                    *args, credentials, request_id
                )
                await to_thread(check)
            except AppleDownloadError as exc:
                # Provider errors expose a bounded internal code, never library text.
                await to_thread(check)
                return result("provider_" + exc.code)
            detailed = [r for r in reports if r["variant"] == "detailed"]
            if not detailed:
                return result("waiting_for_report_definition")
            if len(detailed) != 1:
                return result("ambiguous_report")
            connect = partial(
                connection.connect,
                *args,
                setup["source_id"],
                credentials,
                request_id=request_id,
                report_id=detailed[0]["report_id"],
                variant="detailed",
                granularity="DAILY",
                authorization=guard,
            )
        await to_thread(connect)
        await to_thread(check)
        return result("source_connected")
