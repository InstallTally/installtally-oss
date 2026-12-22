import runpy


def test_monitor_uses_configured_campaign(monkeypatch):
    monkeypatch.setenv("MONITOR_LINK", "example-link")
    monkeypatch.setenv("MONITOR_TOKEN", "example-token")
    monitor = runpy.run_path("scripts/check_production.py")
    assert monitor["TEST_TOKEN"] == "example-token"
    assert any("/r/example-link?" in check[2] for check in monitor["CHECKS"])
