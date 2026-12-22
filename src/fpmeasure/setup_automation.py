"""Owner-consented, server-owned continuation of encrypted reader setup.

The consent is independent of a browser/MCP access-token lifetime. Current owner
membership, its removal epoch, the reader revision and a lease fence every bind.
It authorizes report discovery/binding only, never provider key/IAM provisioning.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import sqlite3
import threading

from fpmeasure.accounts import AccountError, PermissionDenied
from fpmeasure.provider_setups import SetupCredentialsUnavailable
from fpmeasure.service import ServiceError


class LeaseLost(ServiceError):
    pass


class SetupAutomation:
    LEASE_SECONDS = 180
    WAIT_SECONDS = 900
    MAX_FAILURES = 6
    RETRY = frozenset(
        {
            "internal",
            "provider_transport",
            "provider_rate_limited",
            "provider_unavailable",
        }
    )
    ACTION = frozenset(
        {
            "needs_private_credentials",
            "needs_report_bucket",
            "needs_admin_bootstrap",
            "ambiguous_request",
            "ambiguous_report",
            "provider_not_enabled",
            "provider_authentication",
            "provider_permission",
            "provider_credential_configuration",
            "provider_invalid_report",
            "provider_pagination_limit",
            "provider_request_unavailable",
            "provider_report_unavailable",
            "needs_owner_authorization",
            "source_paused",
            "source_disconnected",
            "credentials_unavailable",
        }
    )

    def __init__(self, setups):
        self.setups, self.service, self.clock = setups, setups.service, setups.clock
        with self.service.db() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS provider_setup_automation (
                setup_id TEXT PRIMARY KEY REFERENCES provider_setups(id),
                actor_id TEXT NOT NULL REFERENCES accounts(id),
                membership_epoch INTEGER NOT NULL, credential_revision INTEGER NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                state TEXT NOT NULL, bucket TEXT,
                next_attempt_at INTEGER, attempts INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0, last_error TEXT,
                lease_token TEXT, lease_until INTEGER, updated_at INTEGER NOT NULL);
              CREATE INDEX IF NOT EXISTS provider_setup_automation_due
                ON provider_setup_automation(enabled,next_attempt_at,lease_until);
            """)
        setups.automation = self

    def status(self, db, setup):
        row = db.execute(
            "SELECT * FROM provider_setup_automation WHERE setup_id=?", (setup["id"],)
        ).fetchone()
        result = {
            "enabled": False,
            "state": "not_configured",
            "next_attempt_at": None,
            "attempts": 0,
            "last_error": None,
            "provider_access_verified": False,
        }
        if row:
            result.update(
                {
                    name: row[name]
                    for name in ["state", "next_attempt_at", "attempts", "last_error"]
                }
            )
            result["enabled"] = bool(row["enabled"])
        return result

    def status_for(self, actor, workspace, setup_id):
        with self.service.db() as db:
            setup = self.setups._row(db, actor, workspace, setup_id)
            return self.status(db, setup)

    def configure(
        self,
        actor,
        workspace,
        setup_id,
        *,
        enabled,
        expected_revision,
        acknowledge_background_setup=False,
        bucket=None,
        authorization=None,
    ):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if authorization is not None:
                authorization(db, actor, workspace)
            row = self.setups._row(db, actor, workspace, setup_id)
            self.setups._active(row)
            self.setups._revision(row, expected_revision)
            if type(enabled) is not bool or (
                enabled and acknowledge_background_setup is not True
            ):
                raise ServiceError("Confirm server-owned background report setup")
            if bucket is not None and (
                row["provider"] != "google_play"
                or not isinstance(bucket, str)
                or re.fullmatch(r"pubsite_prod_(?:rev_)?[0-9]{1,40}", bucket) is None
            ):
                raise ServiceError("Provide the verified Google Play report bucket")
            previous = db.execute(
                "SELECT * FROM provider_setup_automation WHERE setup_id=?", (setup_id,)
            ).fetchone()
            if (
                bucket is not None
                and db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_sources'"
                ).fetchone()
            ):
                binding = db.execute(
                    "SELECT bucket FROM provider_sources WHERE product_id=? AND source_id=?",
                    (row["product_id"], row["source_id"]),
                ).fetchone()
                if binding is not None and binding["bucket"] != bucket:
                    raise ServiceError(
                        "Background setup cannot replace an existing report bucket"
                    )
            epoch = self.setups._epoch(db, actor, workspace)
            selected_bucket = (
                bucket
                if bucket is not None
                else previous["bucket"]
                if previous
                else None
            )
            if (
                previous
                and bool(previous["enabled"]) == enabled
                and previous["actor_id"] == actor
                and previous["membership_epoch"] == epoch
                and previous["credential_revision"] == row["credential_revision"]
                and previous["bucket"] == selected_bucket
            ):
                return self.status(db, row)
            state = (
                "queued"
                if row["ciphertext"] is not None
                or self.setups._source_credentials_saved(db, row)
                else "waiting_for_credentials"
            )
            state = state if enabled else "paused"
            now = int(self.clock())
            db.execute(
                """INSERT INTO provider_setup_automation
              (setup_id,actor_id,membership_epoch,credential_revision,enabled,state,bucket,next_attempt_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(setup_id) DO UPDATE SET
              actor_id=excluded.actor_id,membership_epoch=excluded.membership_epoch,
              credential_revision=excluded.credential_revision,enabled=excluded.enabled,state=excluded.state,
              bucket=excluded.bucket,next_attempt_at=excluded.next_attempt_at,failures=0,last_error=NULL,
              lease_token=NULL,lease_until=NULL,updated_at=excluded.updated_at""",
                (
                    setup_id,
                    actor,
                    epoch,
                    row["credential_revision"],
                    int(enabled),
                    state,
                    selected_bucket,
                    now if state == "queued" else None,
                    now,
                ),
            )
            self.setups._audit(
                db,
                actor,
                row,
                "provider_setup.background_enabled"
                if enabled
                else "provider_setup.background_disabled",
            )
            return self.status(db, row)

    def credentials_saved(self, db, actor, setup):
        task = db.execute(
            "SELECT * FROM provider_setup_automation WHERE setup_id=?", (setup["id"],)
        ).fetchone()
        if not task or not task["enabled"]:
            return
        waiting = (
            task["state"] == "waiting_for_credentials"
            and task["actor_id"] == actor
            and task["membership_epoch"]
            == self.setups._epoch(db, actor, setup["workspace"])
        )
        db.execute(
            """UPDATE provider_setup_automation SET credential_revision=?,state=?,enabled=?,
          next_attempt_at=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE setup_id=?""",
            (
                setup["credential_revision"],
                "queued" if waiting else "needs_owner_authorization",
                int(waiting),
                int(self.clock()) if waiting else None,
                int(self.clock()),
                setup["id"],
            ),
        )

    def cancelled(self, db, setup_id):
        db.execute(
            "UPDATE provider_setup_automation SET enabled=0,state='cancelled',next_attempt_at=NULL,lease_token=NULL,lease_until=NULL,updated_at=? WHERE setup_id=?",
            (int(self.clock()), setup_id),
        )

    def claim(self):
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(self.clock())
            task = db.execute(
                """SELECT a.*,s.workspace FROM provider_setup_automation a
              JOIN provider_setups s ON s.id=a.setup_id WHERE a.enabled=1 AND a.next_attempt_at<=?
              AND (a.lease_until IS NULL OR a.lease_until<=?) ORDER BY a.next_attempt_at,a.updated_at,a.setup_id LIMIT 1""",
                (now, now),
            ).fetchone()
            if task is None:
                return None
            task = dict(task) | {"lease_token": secrets.token_urlsafe(32)}
            db.execute(
                "UPDATE provider_setup_automation SET state='processing',attempts=attempts+1,lease_token=?,lease_until=?,updated_at=? WHERE setup_id=?",
                (task["lease_token"], now + self.LEASE_SECONDS, now, task["setup_id"]),
            )
            return task

    def guard(self, task, stopped):
        def check(db, actor, workspace):
            current = db.execute(
                "SELECT * FROM provider_setup_automation WHERE setup_id=?",
                (task["setup_id"],),
            ).fetchone()
            if (
                stopped()
                or not current
                or not current["enabled"]
                or current["lease_token"] != task["lease_token"]
                or current["lease_until"] <= self.clock()
            ):
                raise LeaseLost("Background setup ownership changed")
            if actor != task["actor_id"] or workspace != task["workspace"]:
                raise PermissionDenied("Background setup scope changed")
            row = self.setups._row(db, actor, workspace, task["setup_id"])
            self.setups._active(row)
            if (
                current["membership_epoch"] != self.setups._epoch(db, actor, workspace)
                or row["credential_revision"] != task["credential_revision"]
                or current["credential_revision"] != task["credential_revision"]
            ):
                raise PermissionDenied("Background setup authority changed")

        return check

    def finish(self, task, state):
        if state not in self.ACTION | self.RETRY | {
            "source_connected",
            "waiting_for_report_definition",
            "queued",
        }:
            state = "internal"
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM provider_setup_automation WHERE setup_id=? AND lease_token=?",
                (task["setup_id"], task["lease_token"]),
            ).fetchone()
            if row is None or row["lease_until"] <= self.clock():
                return
            if state == "source_connected":
                try:
                    self.guard(task, lambda: False)(
                        db, task["actor_id"], task["workspace"]
                    )
                    setup = self.setups._row(
                        db, task["actor_id"], task["workspace"], task["setup_id"]
                    )
                    if setup[
                        "ciphertext"
                    ] is not None and self.setups._source_credentials_saved(db, setup):
                        db.execute(
                            "UPDATE provider_setups SET key_id=NULL,nonce=NULL,ciphertext=NULL,revision=revision+1,credential_revision=credential_revision+1,updated_at=? WHERE id=?",
                            (int(self.clock()), task["setup_id"]),
                        )
                        db.execute(
                            "DELETE FROM provider_setup_handoffs WHERE setup_id=?",
                            (task["setup_id"],),
                        )
                        self.setups._audit(
                            db,
                            task["actor_id"],
                            setup,
                            "provider_setup.reader_promoted",
                        )
                except (AccountError, ServiceError):
                    state = "needs_owner_authorization"
            now = int(self.clock())
            failures = row["failures"] + 1 if state in self.RETRY else 0
            next_at = None
            if state == "waiting_for_report_definition":
                next_at = now + self.WAIT_SECONDS
            elif state == "queued":
                next_at = now
            elif state in self.RETRY and failures < self.MAX_FAILURES:
                next_at = now + min(3600, 60 * 2 ** (failures - 1))
            enabled = next_at is not None
            error = state if state in self.RETRY else None
            saved_state = "needs_attention" if failures >= self.MAX_FAILURES else state
            db.execute(
                """UPDATE provider_setup_automation SET enabled=?,state=?,next_attempt_at=?,failures=?,
              last_error=?,lease_token=NULL,lease_until=NULL,updated_at=? WHERE setup_id=? AND lease_token=?""",
                (
                    int(enabled),
                    saved_state,
                    next_at,
                    failures,
                    error,
                    now,
                    task["setup_id"],
                    task["lease_token"],
                ),
            )


class SetupRuntime:
    """One bounded setup attempt per cycle; no model/client session or bearer needed."""

    def __init__(self, automation, engine, *, interval_seconds=5):
        if (
            engine.setups is not automation.setups
            or type(interval_seconds) is not int
            or not 1 <= interval_seconds <= 60
        ):
            raise ValueError(
                "Background setup requires matching stores and a bounded interval"
            )
        self.automation, self.engine, self.service = (
            automation,
            engine,
            automation.service,
        )
        self.interval = interval_seconds
        self._stop, self._cycle, self._thread = (
            threading.Event(),
            threading.Lock(),
            None,
        )

    def step(self):
        if self._stop.is_set():
            return {"status": "stopped", "attempted": 0}
        if not self._cycle.acquire(blocking=False):
            return {"status": "busy", "attempted": 0}
        task = None
        storage_failure = False
        try:
            task = self.automation.claim()
            if task is None:
                return {"status": "waiting", "attempted": 0}
            guard = self.automation.guard(task, self._stop.is_set)
            result = asyncio.run(
                self.engine.advance(
                    task["actor_id"],
                    task["workspace"],
                    task["setup_id"],
                    authorization=guard,
                    bucket=task["bucket"],
                )
            )
            state = result["state"]
        except LeaseLost:
            state = "queued"
        except SetupCredentialsUnavailable:
            state = "credentials_unavailable"
        except (PermissionDenied, AccountError, ServiceError):
            state = "needs_owner_authorization"
        except sqlite3.Error:
            storage_failure, state = True, "internal"
        except Exception:  # noqa: BLE001 -- Provider exceptions can contain credential material.
            state = "internal"
        finally:
            try:
                if task is not None:
                    self.automation.finish(task, state)
            except sqlite3.Error:
                storage_failure = True
            finally:
                self._cycle.release()
        if task is None or storage_failure:
            return {
                "status": "error",
                "attempted": int(task is not None),
                "error_code": "storage" if storage_failure else "internal",
            }
        return {"status": "attempted", "attempted": 1, "state": state}

    def start(self):
        if self._thread is not None or self._stop.is_set():
            raise RuntimeError("Background setup runtime already started or stopped")
        self._thread = threading.Thread(
            target=self._run, name="installtally-setup-worker", daemon=True
        )
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            self.step()
            self._stop.wait(self.interval)

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout=2):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        return not self.is_alive()
