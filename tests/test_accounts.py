"""Account-store tests use trusted fixture identities, not a simulated OIDC login."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from fpmeasure.accounts import AccountError, Accounts, PermissionDenied
from fpmeasure.service import Service


@pytest.fixture
def store(tmp_path):
    service = Service(tmp_path / "accounts.sqlite", "https://api.example.test")
    clock = [1_800_000_000]
    accounts = Accounts(service, clock=lambda: clock[0])
    accounts.test_clock = clock
    return accounts


def identity(store, subject="owner", issuer="https://identity.example.test"):
    # Only a verified adapter may call this trusted internal entry point.
    return store._account_for_verified_identity(issuer, subject)


def workspace(store):
    account = identity(store)
    return account, store.create_workspace(account["id"], "Orbit Notes")


def test_identity_is_exact_issuer_subject_pair_and_survives_restart(store):
    account = identity(store)
    assert identity(store) == account
    assert identity(store, issuer="https://other.example.test")["id"] != account["id"]
    assert identity(store, subject="Owner")["id"] != account["id"]
    assert identity(Accounts(store.service)) == account
    assert set(account) == {"id", "created_at"}


def test_simultaneous_first_login_maps_to_one_account(store):
    start = Barrier(2)

    def login():
        start.wait()
        return identity(store)["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: login(), range(2)))
    assert len(set(ids)) == 1


def test_workspace_creation_is_random_and_includes_only_its_owner(store):
    account, first = workspace(store)
    second = store.create_workspace(account["id"], "Orbit Notes")
    other = identity(store, "other")
    assert first["id"] != second["id"]
    assert first["id"] != first["name"]
    assert store.members(account["id"], first["id"]) == [
        {"account_id": account["id"], "role": "owner"}
    ]
    assert {w["id"] for w in store.list_workspaces(account["id"])} == {
        first["id"],
        second["id"],
    }
    assert store.list_workspaces(other["id"]) == []
    with pytest.raises(PermissionDenied):
        store.members(other["id"], first["id"])


def test_workspace_and_owner_are_one_transaction(store):
    account = identity(store)
    with store.service.db() as db:
        db.execute("""CREATE TRIGGER reject_test_membership BEFORE INSERT ON memberships
                      BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="test failure"):
        store.create_workspace(account["id"], "Will roll back")
    with store.service.db() as db:
        assert db.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0] == 0


def test_legacy_workspace_cannot_be_claimed_by_matching_name_or_id(store):
    legacy = store.service.create_product(
        "legacy-owner", "legacy", "Legacy", android_package="com.example.legacy"
    )
    account = identity(store, "legacy-owner")
    created = store.create_workspace(account["id"], "legacy-owner")
    assert created["id"] != "legacy-owner"
    assert store.service.list_products(created["id"]) == []
    with pytest.raises(PermissionDenied):
        store.authorize(account["id"], "legacy-owner", "read")
    with pytest.raises(PermissionDenied):
        store.set_member(account["id"], "legacy-owner", account["id"], "owner")
    assert store.service.get_product("legacy-owner", legacy["id"]) == legacy


@pytest.mark.parametrize("name", ["", "  ", "x" * 201, None, 123])
def test_invalid_workspace_name_does_not_create_workspace(store, name):
    account = identity(store)
    with pytest.raises(AccountError):
        store.create_workspace(account["id"], name)
    assert store.list_workspaces(account["id"]) == []


@pytest.mark.parametrize(
    "role,allowed",
    [
        ("viewer", {"read"}),
        ("editor", {"read", "write"}),
        ("owner", {"read", "write", "members"}),
    ],
)
def test_role_permissions_are_explicit_and_unknown_actions_fail_closed(
    store, role, allowed
):
    owner, ws = workspace(store)
    member = identity(store, "member")
    store.set_member(owner["id"], ws["id"], member["id"], role)
    for action in ["read", "write", "members", "unknown"]:
        if action in allowed:
            assert store.authorize(member["id"], ws["id"], action) == role
        else:
            with pytest.raises(PermissionDenied):
                store.authorize(member["id"], ws["id"], action)


def test_editor_cannot_add_member_promote_self_or_remove_owner(store):
    owner, ws = workspace(store)
    editor = identity(store, "editor")
    newcomer = identity(store, "new")
    store.set_member(owner["id"], ws["id"], editor["id"], "editor")
    for target in [editor["id"], newcomer["id"]]:
        with pytest.raises(PermissionDenied):
            store.set_member(editor["id"], ws["id"], target, "owner")
    with pytest.raises(PermissionDenied):
        store.remove_member(editor["id"], ws["id"], owner["id"])
    with pytest.raises(AccountError):
        store.set_member(owner["id"], ws["id"], "unverified-account", "viewer")
    with pytest.raises(AccountError):
        store.set_member(owner["id"], ws["id"], editor["id"], "admin")


@pytest.mark.parametrize("role", [[], {}, None, 1, "admin"])
def test_malformed_role_is_rejected_without_changing_membership(store, role):
    owner, ws = workspace(store)
    member = identity(store, "member")
    store.set_member(owner["id"], ws["id"], member["id"], "viewer")
    with pytest.raises(AccountError):
        store.set_member(owner["id"], ws["id"], member["id"], role)
    assert store.authorize(member["id"], ws["id"], "read") == "viewer"


def test_downgrade_and_removal_take_effect_with_existing_session(store):
    owner, ws = workspace(store)
    member = identity(store, "member")
    store.set_member(owner["id"], ws["id"], member["id"], "editor")
    session = store._start_session(member["id"])
    account_id = store.authenticate(session.token)
    assert store.authorize(account_id, ws["id"], "write") == "editor"
    store.set_member(owner["id"], ws["id"], member["id"], "viewer")
    assert store.authenticate(session.token) == account_id
    with pytest.raises(PermissionDenied):
        store.authorize(account_id, ws["id"], "write")
    store.remove_member(owner["id"], ws["id"], member["id"])
    with pytest.raises(PermissionDenied):
        store.authorize(account_id, ws["id"], "read")


@pytest.mark.parametrize("operation", ["demote", "remove"])
def test_last_owner_is_protected_even_with_concurrent_changes(store, operation):
    owner, ws = workspace(store)
    other = identity(store, "other-owner")
    store.set_member(owner["id"], ws["id"], other["id"], "owner")
    start = Barrier(2)

    def change(account_id):
        start.wait()
        try:
            if operation == "demote":
                store.set_member(account_id, ws["id"], account_id, "viewer")
            else:
                store.remove_member(account_id, ws["id"], account_id)
            return "changed"
        except AccountError:
            return "denied"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(change, [owner["id"], other["id"]]))
    assert sorted(results) == ["changed", "denied"]
    with store.service.db() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM memberships WHERE workspace_id=? AND role='owner'",
                (ws["id"],),
            ).fetchone()[0]
            == 1
        )


def test_sessions_are_opaque_hashed_and_rotated_on_login(store):
    account = identity(store)
    old = store._start_session(account["id"])
    assert store.authenticate(old.token) == account["id"]
    assert store.check_csrf(old.token, old.csrf_token) == account["id"]
    new = store._start_session(account["id"], previous_token=old.token)
    assert new.token != old.token and new.csrf_token != old.csrf_token
    assert store.authenticate(new.token) == account["id"]
    with pytest.raises(AccountError):
        store.authenticate(old.token)
    with pytest.raises(AccountError):
        store.check_csrf(new.token, old.csrf_token)
    with store.service.db() as db:
        serialized = "\n".join(db.iterdump())
    for secret in (old.token, old.csrf_token, new.token, new.csrf_token):
        assert secret not in serialized
    assert account["id"] not in new.token


def test_unknown_session_csrf_and_expired_session_fail_closed(store):
    account = identity(store)
    for unknown in ("", "invented-session"):
        with pytest.raises(AccountError):
            store.authenticate(unknown)
    session = store._start_session(account["id"])
    with pytest.raises(AccountError):
        store.check_csrf(session.token, "wrong")
    store.test_clock[0] += 3600
    with pytest.raises(AccountError):
        store.authenticate(session.token)
    session = store._start_session(account["id"])
    for _ in range(23):
        store.test_clock[0] += 1800
        assert store.authenticate(session.token) == account["id"]
    store.test_clock[0] += 1800
    with pytest.raises(AccountError):
        store.authenticate(session.token)


def test_logout_revokes_one_session_and_revoke_all_is_account_scoped(store):
    account = identity(store)
    other = identity(store, "other")
    first = store._start_session(account["id"])
    second = store._start_session(account["id"])
    third = store._start_session(other["id"])
    store.logout(first.token)
    store.logout(first.token)
    with pytest.raises(AccountError):
        store.authenticate(first.token)
    assert store.authenticate(second.token) == account["id"]
    store.logout_all(second.token)
    with pytest.raises(AccountError):
        store.authenticate(second.token)
    assert store.authenticate(third.token) == other["id"]


def test_additive_schema_and_online_backup_restore_preserve_legacy_data(tmp_path):
    path = tmp_path / "legacy.sqlite"
    service = Service(path, "https://api.example.test")
    product = service.create_product(
        "legacy", "old-app", "Old App", android_package="com.example.old"
    )
    service.import_outcomes(
        "legacy",
        product["id"],
        [
            {
                "day": "2026-11-01",
                "channel": "google",
                "campaign": "fixture-campaign",
                "country": "PL",
                "platform": "android",
                "installs": 42,
            }
        ],
        source="synthetic-store-report",
    )
    before = service.report("legacy", product["id"])
    before.pop("generated_at")
    backup = tmp_path / "backup.sqlite"
    with service.db() as source, sqlite3.connect(backup) as target:
        source.backup(target)
    store = Accounts(service)
    account, ws = workspace(store)
    assert store.authorize(account["id"], ws["id"], "members") == "owner"
    assert service.get_product("legacy", product["id"]) == product
    after = service.report("legacy", product["id"])
    after.pop("generated_at")
    assert after == before
    restored = Service(backup, service.public_url)
    assert restored.get_product("legacy", product["id"]) == product
    restored_report = restored.report("legacy", product["id"])
    restored_report.pop("generated_at")
    assert restored_report == before
    with restored.db() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='accounts'"
            ).fetchone()
            is None
        )
