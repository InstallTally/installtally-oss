"""Method switching retains custody and invalidates stale private uploads."""
import pytest

from fpmeasure.accounts import PermissionDenied
from fpmeasure.provider_setups import ProviderSetups
from fpmeasure.service import ServiceError

pytest_plugins = ["test_provider_setups"]


def test_legacy_setup_has_no_implicit_method_or_browser_authority(world):
    setups, _, owner, ws, product, _ = world
    result = setups.start(owner, ws, product, "app_store")
    assert result["setup_method"] is None
    assert result["setup_methods"][0] == {
        "id": "assisted", "label": "Set it up for me", "available": False,
        "reason": "Assisted provider-console setup is not implemented or live-verified yet.",
    }


def test_method_is_durable_per_provider_and_same_selection_is_idempotent(world):
    setups, accounts, owner, ws, product, clock = world
    apple = setups.start(owner, ws, product, "app_store")
    google = setups.start(owner, ws, product, "google_play")
    selected = setups.select_method(owner, ws, apple["id"], "guided", expected_revision=1)
    assert selected["setup_method"] == "guided" and selected["revision"] == 2
    assert setups.select_method(owner, ws, apple["id"], "guided", expected_revision=2) == selected
    reopened = ProviderSetups(accounts, setups.keys, clock=lambda: clock[0])
    assert reopened.get(owner, ws, apple["id"])["setup_method"] == "guided"
    assert reopened.get(owner, ws, google["id"])["setup_method"] is None


def test_switch_preserves_encrypted_reader_but_fences_old_upload(world):
    setups, _, owner, ws, product, _ = world
    setup = setups.start(owner, ws, product, "app_store")
    ticket = setups.handoff(owner, ws, setup["id"])
    saved = setups.accept_handoff(ticket["token"], {"private_key": "synthetic-canary"})
    old = setups.handoff(owner, ws, setup["id"])
    selected = setups.select_method(owner, ws, setup["id"], "existing", expected_revision=saved["revision"])
    assert selected["credential_saved"]
    assert setups.credentials(owner, ws, setup["id"]) == {"private_key": "synthetic-canary"}
    with pytest.raises(ServiceError):
        setups.accept_handoff(old["token"], {"private_key": "late"})
    with pytest.raises(ServiceError, match="changed"):
        setups.select_method(owner, ws, setup["id"], "guided", expected_revision=saved["revision"])


def test_unavailable_assistance_unknown_method_and_nonowners_cannot_select(world):
    setups, accounts, owner, ws, product, _ = world
    setup = setups.start(owner, ws, product, "google_play")
    for method in ("assisted", "unknown", None, ["guided"]):
        with pytest.raises(ServiceError):
            setups.select_method(owner, ws, setup["id"], method, expected_revision=1)
    editor = accounts._account_for_verified_identity("https://id.example.test", "editor")["id"]
    accounts.set_member(owner, ws, editor, "editor")
    with pytest.raises(PermissionDenied):
        setups.select_method(editor, ws, setup["id"], "guided", expected_revision=1)
    assert setups.get(owner, ws, setup["id"])["revision"] == 1
