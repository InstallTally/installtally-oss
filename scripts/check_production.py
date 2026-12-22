"""Check that InstallTally production answers the way customers depend on.

Run from anywhere with Python 3.10+ and no dependencies:

    python3 scripts/check_production.py

Exit status 1 lists every failing check, including stale scheduled backups or
a configured worker that stopped renewing its lease. Each check is retried once before it
counts, so a single dropped connection does not page anyone. The redirect
checks use the test-mode link and never follow it to the store; redirects do
not record clicks, so the checks leave no trace in customer reports.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

API = "https://api.installtally.com"
APP = "https://app.installtally.com"
SITE = "https://installtally.com"
TEST_LINK = os.environ.get("MONITOR_LINK", "fixture-link")
TEST_TOKEN = os.environ.get("MONITOR_TOKEN", "fixture-token")


def expect_status(code):
    def check(status, headers, body):
        return None if status == code else f"expected HTTP {code}, got {status}"

    return check


def check_health(status, headers, body):
    if status != 200:
        return f"expected HTTP 200, got {status}"
    try:
        data = json.loads(body)
    except ValueError:
        return "health response is not JSON"
    return None if isinstance(data, dict) and data.get("status") == "ok" else "health status is not ok"


def check_operations(status, headers, body):
    """Scheduled backups must be fresh and every configured worker alive."""
    if status != 200:
        return f"expected HTTP 200, got {status}"
    try:
        data = json.loads(body)
    except ValueError:
        return "operations response is not JSON"
    if not isinstance(data, dict):
        return "operations response is not an object"
    problems = []
    if data.get("backups") != "fresh":
        problems.append(f"backups {data.get('backups')}")
    workers = data.get("workers") if isinstance(data.get("workers"), dict) else {}
    problems += [f"{name} {state}" for name, state in workers.items() if state not in ("running", "waiting")]
    imports = data.get("imports") if isinstance(data.get("imports"), dict) else {}
    problems += [f"{name} imports {state}" for name, state in imports.items() if state not in ("fresh", "pending")]
    if data.get("status") != "ok" and not problems:
        problems.append(f"status {data.get('status')}")
    return "; ".join(problems) or None


def expect_redirect(host, parameter):
    def check(status, headers, body):
        if status != 302:
            return f"expected HTTP 302, got {status}"
        target = urlsplit(headers.get("location", ""))
        if target.scheme != "https" or target.hostname != host:
            return f"redirects to {target.scheme}://{target.hostname}, expected https://{host}"
        if parse_qs(target.query).get(parameter) != [TEST_TOKEN]:
            return f"redirect lost the campaign token in `{parameter}`"
        return None

    return check


CHECKS = [
    ("api health", "GET", f"{API}/health", check_health),
    ("mcp requires sign-in", "POST", f"{API}/mcp", expect_status(401)),
    ("oauth metadata", "GET", f"{API}/.well-known/oauth-authorization-server", expect_status(200)),
    ("background work", "GET", f"{API}/health/operations", check_operations),
    ("android link", "GET", f"{API}/r/{TEST_LINK}?platform=android", expect_redirect("play.google.com", "utm_campaign")),
    ("ios link", "GET", f"{API}/r/{TEST_LINK}?platform=ios", expect_redirect("apps.apple.com", "ct")),
    ("app sign-in page", "GET", f"{APP}/login", expect_status(200)),
    ("website health", "GET", f"{SITE}/healthz", expect_status(200)),
    ("website home", "GET", f"{SITE}/", expect_status(200)),
]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def fetch(method, url):
    request = urllib.request.Request(
        url,
        method=method,
        data=b"" if method == "POST" else None,
        headers={"User-Agent": "installtally-production-monitor"},
    )
    try:
        with _opener.open(request, timeout=20) as response:
            status, headers, raw = response.status, response.headers, response.read(65536)
    except urllib.error.HTTPError as error:
        status, headers, raw = error.code, error.headers, error.read(65536)
    lowered = {key.lower(): value for key, value in headers.items()}
    return status, lowered, raw.decode("utf-8", "replace")


def _attempt(fetcher, method, url, validate):
    try:
        return validate(*fetcher(method, url))
    except (OSError, ValueError) as error:
        return f"request failed: {type(error).__name__}"


def run_checks(fetch=fetch, *, retry_delay=20):
    failures = []
    for name, method, url, validate in CHECKS:
        reason = _attempt(fetch, method, url, validate)
        if reason is not None:
            time.sleep(retry_delay)
            reason = _attempt(fetch, method, url, validate)
        if reason is not None:
            failures.append((name, reason))
    return failures


def main():
    if not os.environ.get("MONITOR_LINK") or not os.environ.get("MONITOR_TOKEN"):
        print("Set MONITOR_LINK and MONITOR_TOKEN before running production checks.")
        return 1
    failures = run_checks()
    failed = dict(failures)
    lines = [f"- {'FAIL' if name in failed else 'PASS'} {name}" + (f": {failed[name]}" if name in failed else "")
             for name, *_ in CHECKS]
    print("\n".join(lines))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as handle:
            handle.write("## Production checks\n\n" + "\n".join(lines) + "\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
