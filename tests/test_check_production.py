import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_production.py"
spec = importlib.util.spec_from_file_location("check_production", SCRIPT)
check_production = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_production)

API = "https://api.installtally.com"
TOKEN = "fixture-token"
HEALTHY = {
    ("GET", f"{API}/health"): (200, {}, '{"status":"ok","service":"fpmeasure"}'),
    ("POST", f"{API}/mcp"): (401, {}, ""),
    ("GET", f"{API}/.well-known/oauth-authorization-server"): (200, {}, '{"issuer":"https://api.installtally.com"}'),
    ("GET", f"{API}/r/fixture-link?platform=android"): (
        302,
        {"location": f"https://play.google.com/store/apps/details?id=org.example.app&utm_source=test&utm_campaign={TOKEN}"},
        "",
    ),
    ("GET", f"{API}/r/fixture-link?platform=ios"): (
        302,
        {"location": f"https://apps.apple.com/app/apple-store/id1234567890?ct={TOKEN}&pt=123456&mt=8"},
        "",
    ),
    ("GET", f"{API}/health/operations"): (
        200, {}, '{"status":"ok","backups":"fresh","workers":{"google_play":"waiting","app_store":"waiting"},'
        '"imports":{"google_play":"fresh","app_store":"pending"}}'),
    ("GET", "https://app.installtally.com/login"): (200, {}, "<html>"),
    ("GET", "https://installtally.com/healthz"): (200, {}, "ok"),
    ("GET", "https://installtally.com/"): (200, {}, "<html>"),
}


def fake(responses):
    calls = []

    def fetch(method, url):
        calls.append((method, url))
        if (method, url) not in responses:
            raise OSError("connection refused")
        return responses[(method, url)]

    return fetch, calls


def test_all_checks_pass_on_a_healthy_production():
    fetch, calls = fake(HEALTHY)
    failures = check_production.run_checks(fetch, retry_delay=0)
    assert failures == []
    assert set(calls) == set(HEALTHY)


def test_each_broken_signal_is_reported_by_name():
    broken = dict(HEALTHY)
    broken[("GET", f"{API}/health")] = (502, {}, "Bad gateway")
    broken[("POST", f"{API}/mcp")] = (200, {}, "{}")  # MCP open without a token
    broken[("GET", f"{API}/r/fixture-link?platform=android")] = (
        302, {"location": "https://evil.example/?utm_campaign=" + TOKEN}, "")
    broken[("GET", f"{API}/r/fixture-link?platform=ios")] = (
        302, {"location": "https://apps.apple.com/app/apple-store/id1234567890?pt=123456"}, "")
    del broken[("GET", "https://installtally.com/")]

    failures = check_production.run_checks(fetch=fake(broken)[0], retry_delay=0)

    names = [name for name, _ in failures]
    assert names == ["api health", "mcp requires sign-in", "android link", "ios link", "website home"]
    assert all(isinstance(reason, str) and reason for _, reason in failures)


def test_a_single_transient_failure_is_retried_before_alerting():
    seen = {"n": 0}
    fetch_ok, _ = fake(HEALTHY)

    def fetch(method, url):
        if url.endswith("/health") and seen["n"] == 0:
            seen["n"] += 1
            raise OSError("reset")
        return fetch_ok(method, url)

    assert check_production.run_checks(fetch, retry_delay=0) == []
    assert seen["n"] == 1


def test_unhealthy_status_body_is_a_failure():
    broken = dict(HEALTHY)
    broken[("GET", f"{API}/health")] = (200, {}, '{"status":"degraded"}')
    failures = check_production.run_checks(fake(broken)[0], retry_delay=0)
    assert [name for name, _ in failures] == ["api health"]


def test_background_work_needing_attention_is_named():
    broken = dict(HEALTHY)
    broken[("GET", f"{API}/health/operations")] = (
        200, {}, '{"status":"attention","backups":"stale","workers":{"google_play":"waiting","app_store":"error"}}')
    failures = check_production.run_checks(fake(broken)[0], retry_delay=0)
    assert failures == [("background work", "backups stale; app_store error")]


def test_background_work_without_backups_configured_fails():
    broken = dict(HEALTHY)
    broken[("GET", f"{API}/health/operations")] = (
        200, {}, '{"status":"ok","backups":"not_configured","workers":{}}')
    failures = check_production.run_checks(fake(broken)[0], retry_delay=0)
    assert failures == [("background work", "backups not_configured")]


def test_stopped_imports_are_named():
    broken = dict(HEALTHY)
    broken[("GET", f"{API}/health/operations")] = (
        200, {}, '{"status":"attention","backups":"fresh","workers":{"google_play":"waiting"},'
        '"imports":{"google_play":"stale"}}')
    failures = check_production.run_checks(fake(broken)[0], retry_delay=0)
    assert failures == [("background work", "google_play imports stale")]
