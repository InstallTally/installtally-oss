"""Guided acknowledgments never manufacture provider verification."""
import pytest

from fpmeasure.service import ServiceError

pytest_plugins = ["test_provider_setups"]


def test_guidance_survives_restart_and_mode_switch_without_claiming_access(world):
    from fpmeasure.provider_setups import ProviderSetups
    setups, accounts, owner, ws, product, clock = world
    setup = setups.start(owner, ws, product, "app_store")
    selected = setups.select_method(owner, ws, setup["id"], "guided", expected_revision=1)
    guide = setups.guide(owner, ws, setup["id"])
    assert guide["provider"] == "app_store" and guide["revision"] == "2026-11-05.1"
    assert guide["steps"][0]["status"] == "not_started"
    first = guide["steps"][0]["id"]
    done = setups.acknowledge_step(owner, ws, setup["id"], first, expected_revision=selected["revision"])
    assert done["credential_saved"] is False
    reopened = ProviderSetups(accounts, setups.keys, clock=lambda: clock[0])
    resumed = reopened.guide(owner, ws, setup["id"])
    assert resumed["steps"][0]["status"] == "owner_confirmed"
    assert resumed["provider_access_verified"] is False
    reopened.select_method(owner, ws, setup["id"], "existing", expected_revision=done["revision"])
    assert reopened.guide(owner, ws, setup["id"])["steps"][0]["status"] == "owner_confirmed"


def test_report_and_file_steps_cannot_be_completed_by_assertion(world):
    setups, _, owner, ws, product, _ = world
    setup = setups.start(owner, ws, product, "google_play")
    selected = setups.select_method(owner, ws, setup["id"], "guided", expected_revision=1)
    for step in ("private_file", "verify_reports", "invented"):
        with pytest.raises(ServiceError):
            setups.acknowledge_step(owner, ws, setup["id"], step, expected_revision=selected["revision"])
    assert not setups.get(owner, ws, setup["id"])["credential_saved"]


def test_catalog_has_exact_destinations_and_safe_recovery():
    from fpmeasure.store_setup_guides import provider_guide
    for provider in ("app_store", "google_play"):
        guide = provider_guide(provider)
        assert guide["scope"] and guide["source_reviewed_at"] == "2026-11-05"
        assert guide["console_verified_at"] is None
        assert len({step["id"] for step in guide["steps"]}) == len(guide["steps"])
        for step in guide["steps"]:
            assert step["instructions"] and step["recovery"] and step["output"]
            assert step["source_url"].startswith("https://")
    apple = str(provider_guide("app_store"))
    assert "Sales and Reports" in apple and "Admin" in apple and ".p8" in apple
    google = str(provider_guide("google_play"))
    assert "Copy Cloud Storage URI" in google and "Users and permissions" in google
    with pytest.raises(ServiceError):
        provider_guide("../secrets")


def test_public_markdown_is_rendered_from_the_same_catalog():
    from pathlib import Path
    from fpmeasure.store_setup_guides import provider_guide
    from scripts.build_store_guides import render
    for provider,page in [('app_store','app-store'),('google_play','google-play')]:
        assert render(provider_guide(provider)) in Path(f'website/src/content/docs/{page}.md').read_text()
