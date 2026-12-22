"""Owner-scoped resumable setup and private, single-use key handoff."""

import concurrent.futures
import json

import pytest

from fpmeasure.accounts import Accounts, PermissionDenied
from fpmeasure.credential_keys import ProviderKeyRing
from fpmeasure.provider_setups import ProviderSetups
from fpmeasure.service import Service, ServiceError


@pytest.fixture
def world(tmp_path):
    service = Service(tmp_path / "setups.sqlite", "https://api.example.test")
    clock = [1800000000]
    accounts = Accounts(service, clock=lambda: clock[0])
    owner = accounts._account_for_verified_identity(
        "https://identity.example.test", "owner"
    )["id"]
    workspace = accounts.create_workspace(owner, "Studio")["id"]
    product = service.create_product(
        workspace,
        "orbit",
        "Orbit",
        ios_app_id="1234567890",
        android_package="com.example.orbit",
    )["id"]
    keys = ProviderKeyRing("active", {"active": b"x" * 32})
    setups = ProviderSetups(
        accounts,
        keys,
        clock=lambda: clock[0],
        validate_credentials=lambda provider, value: dict(value),
    )
    return setups, accounts, owner, workspace, product, clock


def test_start_is_durable_and_safe_to_repeat_concurrently(world):
    setups, accounts, owner, workspace, product, clock = world

    def begin(_):
        return setups.start(owner, workspace, product, "app_store")

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(begin, range(2)))
    assert results[0]["id"] == results[1]["id"]
    assert results[0]["source_id"] == "installtally-app-store"
    assert results[0]["state"] == "needs_provider_login"
    reopened = ProviderSetups(accounts, setups.keys, clock=lambda: clock[0])
    assert reopened.get(owner, workspace, results[0]["id"]) == results[0]
    assert setups.service.list_links(workspace, product) == []


def test_owner_only_scope_platform_and_unknown_provider(world):
    setups, accounts, owner, workspace, product, _ = world
    for role in ["viewer", "editor"]:
        actor = accounts._account_for_verified_identity(
            "https://identity.example.test", role
        )["id"]
        accounts.set_member(owner, workspace, actor, role)
        with pytest.raises(PermissionDenied):
            setups.start(actor, workspace, product, "app_store")
    foreign = accounts.create_workspace(owner, "Other")["id"]
    with pytest.raises(ServiceError):
        setups.start(owner, foreign, product, "app_store")
    with pytest.raises(ServiceError):
        setups.start(owner, workspace, product, "unknown")
    android = setups.service.create_product(
        workspace, "android-only", "Android", android_package="com.example.android"
    )["id"]
    with pytest.raises(ServiceError):
        setups.start(owner, workspace, android, "app_store")


def test_handoff_is_single_use_and_credentials_are_never_public_or_plaintext(world):
    setups, _, owner, workspace, product, _ = world
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])
    credentials = {"private_key": "PRIVATE_TEST_KEY_abcdef"}
    result = setups.accept_handoff(handoff["token"], credentials)
    assert result["state"] == "configuring"
    assert result["credential_saved"] is True
    assert credentials == setups.credentials(owner, workspace, setup["id"])
    assert "PRIVATE_TEST_KEY" not in json.dumps(result)
    assert "token" not in json.dumps(setups.get(owner, workspace, setup["id"]))
    with setups.service.db() as db:
        dump = "\n".join(db.iterdump())
    assert credentials["private_key"] not in dump and handoff["token"] not in dump
    with pytest.raises(ServiceError):
        setups.accept_handoff(handoff["token"], credentials)


def test_expiry_demotion_and_removal_invalidate_handoffs(world):
    setups, accounts, owner, workspace, product, clock = world
    second = accounts._account_for_verified_identity(
        "https://identity.example.test", "second-owner"
    )["id"]
    accounts.set_member(owner, workspace, second, "owner")
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])
    clock[0] += 301
    with pytest.raises(ServiceError):
        setups.accept_handoff(handoff["token"], {"secret": "expired"})
    handoff = setups.handoff(owner, workspace, setup["id"])
    accounts.set_member(second, workspace, owner, "viewer")
    with pytest.raises(PermissionDenied):
        setups.accept_handoff(handoff["token"], {"secret": "demoted"})
    accounts.set_member(second, workspace, owner, "owner")
    accounts.remove_member(second, workspace, owner)
    accounts.set_member(second, workspace, owner, "owner")
    with pytest.raises(PermissionDenied):
        setups.accept_handoff(handoff["token"], {"secret": "removed"})


def test_cancel_preserves_app_links_and_prevents_late_handoff(world):
    setups, _, owner, workspace, product, _ = world
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])
    cancelled = setups.cancel(
        owner, workspace, setup["id"], expected_revision=setup["revision"]
    )
    assert cancelled["state"] == "cancelled"
    with pytest.raises(ServiceError):
        setups.accept_handoff(handoff["token"], {"secret": "late"})
    assert setups.service.get_product(workspace, product)["id"] == product
    assert setups.start(owner, workspace, product, "app_store")["id"] != setup["id"]


def test_invalid_submission_does_not_burn_ticket_or_replace_credentials(world):
    setups, _, owner, workspace, product, _ = world
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])

    def reject(provider, credentials):
        raise ServiceError("Invalid credentials")

    setups.validate_credentials = reject
    with pytest.raises(ServiceError):
        setups.accept_handoff(handoff["token"], {"secret": "invalid"})
    setups.validate_credentials = lambda provider, value: dict(value)
    assert setups.accept_handoff(handoff["token"], {"secret": "valid"})[
        "credential_saved"
    ]


def test_revision_race_and_ciphertext_binding_are_enforced(world):
    setups, _, owner, workspace, product, _ = world
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])
    setups.accept_handoff(handoff["token"], {"private_key": "PRIVATE_KEY"})
    with pytest.raises(ServiceError):
        setups.cancel(
            owner, workspace, setup["id"], expected_revision=setup["revision"]
        )
    with setups.service.db() as db:
        db.execute(
            "UPDATE provider_setups SET credential_revision=credential_revision+1 WHERE id=?",
            (setup["id"],),
        )
    with pytest.raises(ServiceError):
        setups.credentials(owner, workspace, setup["id"])


def test_validator_failure_does_not_expose_private_material(world):
    setups, _, owner, workspace, product, _ = world
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])

    def broken(provider, value):
        raise RuntimeError("PRIVATE_PROVIDER_KEY_material")

    setups.validate_credentials = broken
    with pytest.raises(ServiceError, match="^Invalid provider credentials$"):
        setups.accept_handoff(
            handoff["token"], {"secret": "PRIVATE_PROVIDER_KEY_material"}
        )
    assert not setups.get(owner, workspace, setup["id"])["credential_saved"]


def test_handoff_is_bound_to_actor_workspace_setup_and_current_destination(world):
    setups, accounts, owner, workspace, product, _ = world
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])
    other = accounts._account_for_verified_identity(
        "https://id.example.test", "other-owner"
    )["id"]
    accounts.set_member(owner, workspace, other, "owner")
    for context in [
        (other, workspace, setup["id"]),
        (owner, "foreign", setup["id"]),
        (owner, workspace, "other-setup"),
    ]:
        with pytest.raises(PermissionDenied):
            setups.accept_handoff(
                handoff["token"], {"key": "private"}, expected_context=context
            )
    with setups.service.db() as db:
        config = json.loads(
            db.execute("SELECT config FROM products WHERE id=?", (product,)).fetchone()[
                0
            ]
        )
        config["ios_app_id"] = "9999999999"
        db.execute(
            "UPDATE products SET config=? WHERE id=?", (json.dumps(config), product)
        )
    with pytest.raises(ServiceError, match="destination changed"):
        setups.accept_handoff(handoff["token"], {"key": "private"})


def test_concurrent_uploads_cannot_replay_the_ticket_and_cancel_discards_staged_key(
    world,
):
    setups, _, owner, workspace, product, _ = world
    setup = setups.start(owner, workspace, product, "app_store")
    handoff = setups.handoff(owner, workspace, setup["id"])

    def upload(_):
        try:
            return setups.accept_handoff(handoff["token"], {"key": "private"})
        except ServiceError:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(upload, range(2)))
    assert sum(result is not None for result in results) == 1
    current = setups.get(owner, workspace, setup["id"])
    cancelled = setups.cancel(
        owner, workspace, setup["id"], expected_revision=current["revision"]
    )
    assert not cancelled["credential_saved"]
    with pytest.raises(ServiceError):
        setups.credentials(owner, workspace, setup["id"])
