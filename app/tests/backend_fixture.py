"""Isolated backend for built Svelte HTTP acceptance tests. Never deploy this file."""

import base64
import csv
import hashlib
import io
import json
import os
import tempfile
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx2
import uvicorn
from joserfc import jwt
from joserfc.jwk import RSAKey

from fpmeasure.accounts import Accounts
from fpmeasure.analytics_connections import AnalyticsConnections, AnalyticsRuntime
from fpmeasure.analytics_login import AnalyticsLogin, AnalyticsLoginConfig
from fpmeasure.app_store_commerce import AppStoreCommerce
from fpmeasure.app_store_connections import AppleConnections, AppleCredentialKeys
from fpmeasure.app_store_jobs import AppleJobs
from fpmeasure.browser_api import BrowserAPI
from fpmeasure.connectors.app_store_download import AppleDownloader, AppleDownloadError
from fpmeasure.connectors.google_analytics import AnalyticsError
from fpmeasure.connectors.google_play_download import DownloadedReport, DownloadError
from fpmeasure.connectors.meta import MetaError
from fpmeasure.meta_connections import MetaConnections
from fpmeasure.connectors.revenuecat import RevenueCatError
from fpmeasure.revenuecat_connections import RevenueCatConnections
from fpmeasure.meta_login import MetaLogin, MetaLoginConfig
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.play_connections import CredentialKeys, PlayConnections
from fpmeasure.play_sales import PlaySales, PlaySalesRuntime
from fpmeasure.provider_setups import ProviderSetups
from fpmeasure.server import create_app
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from fpmeasure.sync_jobs import SyncJobs
from fpmeasure.sync_worker import Plan, Source
from fpmeasure.worker_runtime import RuntimeWorker


def apple_provider(**credentials):
    AppleDownloader(**credentials)  # Validate real P-256 fixture keys locally.

    class Provider:
        async def list_requests(self, app_id):
            return [
                dict(request_id="request-1", access_type="ONGOING", stopped=False),
                dict(request_id="stopped-1", access_type="ONGOING", stopped=True),
            ]

        async def list_reports(self, app_id, request_id):
            if request_id == "empty":
                return []
            if request_id != "request-1":
                raise AppleDownloadError("request_unavailable")
            return [
                dict(report_id="standard-1", variant="standard"),
                dict(report_id="detailed-1", variant="detailed"),
            ]

    return Provider()


issuer = "https://identity.example.test"
app_origin = os.environ["FIXTURE_APP_ORIGIN"]
key = RSAKey.generate_key(2048, {"kid": "fixture"})


def provider(request):
    if request.url.path == "/.well-known/openid-configuration":
        return httpx2.Response(
            200,
            json={
                "issuer": issuer,
                "authorization_endpoint": issuer + "/authorize",
                "token_endpoint": issuer + "/token",
                "jwks_uri": issuer + "/jwks",
                "id_token_signing_alg_values_supported": ["RS256"],
            },
        )
    if request.url.path == "/jwks":
        return httpx2.Response(200, json={"keys": [key.as_dict(private=False)]})
    if request.url.path == "/token":
        data = parse_qs(request.content.decode())
        code = data["code"][0]
        evidence = json.loads(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)))
        challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(data["code_verifier"][0].encode()).digest()
            )
            .rstrip(b"=")
            .decode()
        )
        assert challenge == evidence["challenge"]
        assert data["redirect_uri"] == [app_origin + "/auth/callback"]
        token = jwt.encode(
            {"alg": "RS256", "kid": "fixture"},
            {
                "iss": issuer,
                "aud": "fixture-client",
                "sub": evidence["subject"],
                "iat": int(time.time()),
                "exp": int(time.time()) + 300,
                "nonce": evidence["nonce"],
            }
            | ({"email": evidence["email"], "email_verified": True} if evidence.get("email") else {}),
            key,
        )
        return httpx2.Response(
            200,
            json={
                "id_token": token,
                "access_token": "fixture-provider-access-token",
                "token_type": "Bearer",
            },
        )
    raise AssertionError("Unexpected fixture provider route")


if __name__ == "__main__":
    port = int(os.environ["FIXTURE_BACKEND_PORT"])
    with tempfile.TemporaryDirectory(prefix="fpmeasure-app-test-") as directory:
        service = Service(
            Path(directory) / "fixture.sqlite", f"http://127.0.0.1:{port}"
        )
        login = OidcLogin(
            Accounts(service),
            OidcConfig(
                issuer=issuer,
                client_id="fixture-client",
                client_secret="fixture-client-secret",
                app_origin=app_origin,
            ),
            transport=httpx2.MockTransport(provider),
        )
        oauth = OAuthServer(
            OAuthGrants(login.accounts, service.public_url + "/mcp"),
            app_origin,
            [
                {
                    "client_id": "fixture-mcp",
                    "client_name": "Codex <fixture>",
                    "redirect_uris": ["http://127.0.0.1:59999/callback"],
                    "scope": "fpmeasure:read fpmeasure:write",
                },
            ],
        )
        store_owner = login.accounts._account_for_verified_identity(
            issuer, "store-owner"
        )["id"]
        store_viewer = login.accounts._account_for_verified_identity(
            issuer, "store-viewer"
        )["id"]
        store_workspace = login.accounts.create_workspace(
            store_owner, "Store evidence"
        )["id"]
        login.accounts.set_member(store_owner, store_workspace, store_viewer, "viewer")
        store_product = service.create_product(
            store_workspace,
            "store-app",
            "Store App",
            android_package="com.example.store",
            ios_app_id="1234567890",
        )["id"]
        with service.db() as db:
            db.executemany(
                "INSERT INTO ios_counts VALUES (?,?,?,?,?,?,?,?,?)",
                [(store_product, "2026-10-30", "AdAttributionKit", "sample.network", "0012",
                  "download", 0, "fine:3", 7),
                 (store_product, "2026-10-30", "SKAdNetwork", "hidden.network", "0013",
                  "redownload", 1, "fine:2", 4)],
            )
        reports = StoreReports(service)
        for source_id in ("play", "empty"):
            reports.bind_google_play(
                store_workspace,
                store_product,
                source_id,
                "com.example.store",
                "pubsite_prod_rev_1234567890",
            )
        for breakdown, dimensions, rows in (
            (
                "country",
                "Country",
                "2026-10-01,com.example.store,GB,12,120,0.1\n2026-10-02,com.example.store,PL,,10,\n",
            ),
            (
                "traffic_source",
                "Traffic source,Search term,UTM source,UTM campaign",
                "2026-10-01,com.example.store,Google Play search,"
                "<img src=x onerror=alert(1)>,google,launch,12,120,0.1\n",
            ),
        ):
            reports.replace_google_play(
                store_workspace,
                store_product,
                "play",
                "2026-10",
                breakdown,
                data=(
                    f"Date,Package name,{dimensions},Store listing acquisitions,"
                    "Store listing visitors,Store listing conversion rate\n" + rows
                ).encode(),
                generation="1",
                object_updated_at="2026-11-01T00:00:00Z",
                retrieved_at=1793577600,
                expected_revision=0,
                expected_binding_revision=1,
            )
        jobs = SyncJobs(reports)
        jobs.enqueue(store_workspace, store_product, "play", ["2026-10"], ["country"])
        jobs.fail(
            jobs.claim(store_workspace, store_product, "play"), "permission_denied"
        )
        # A completed runtime cycle with an expired heartbeat; no thread or Google call.
        worker_plan = Plan(
            Path(service.db_path),
            service.public_url,
            (
                Source(
                    store_workspace,
                    store_product,
                    "play",
                    "com.example.store",
                    "pubsite_prod_rev_1234567890",
                    ("2026-10",),
                    ("country",),
                    None,
                    "existing",
                    True,
                ),
            ),
            1,
            3,
            24,
        )
        worker = RuntimeWorker.from_config(
            service,
            {"config_file": "/fixture/worker.json"},
            loader=lambda p: worker_plan,
            clock=lambda: int(time.time()) - RuntimeWorker.LEASE_SECONDS - 1,
        )
        assert worker.step()["attempted"] == 0
        connections = PlayConnections(
            login.accounts,
            CredentialKeys.from_config(
                {
                    "active_key": "fixture",
                    "keys": {
                        "fixture": base64.urlsafe_b64encode(os.urandom(32)).decode()
                    },
                }
            ),
        )
        apple = AppleConnections(
            login.accounts,
            AppleCredentialKeys.from_config(
                {
                    "active_key": "fixture",
                    "keys": {
                        "fixture": base64.urlsafe_b64encode(os.urandom(32)).decode()
                    },
                }
            ),
            downloader_factory=apple_provider,
        )
        # Typed report fixtures stay separate from owner-managed key connections.
        columns = [
            "Date",
            "App Name",
            "App Apple Identifier",
            "Download Type",
            "App Version",
            "Device",
            "Platform Version",
            "Source Type",
            "Page Type",
            "Pre-Order",
            "Territory",
            "Counts",
            "Source Info",
            "Campaign",
            "Page Title",
        ]
        for source_id, variant in (
            ("apple-detailed", "detailed"),
            ("apple-standard", "standard"),
            ("apple-empty", "detailed"),
        ):
            apple.reports.bind(
                store_workspace,
                store_product,
                source_id,
                "1234567890",
                "private-request",
                "private-report",
                variant=variant,
            )
            if source_id == "apple-empty":
                # A connection nobody uses any more, next to ones that import.
                apple.reports.set_enabled(store_workspace, store_product, source_id, False)
                continue
            stream = io.StringIO(newline="")
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(columns if variant == "detailed" else columns[:12])
            for kind, count, campaign in [
                ("First-time Download", "7", "launch"),
                ("Redownload", "", "other"),
                (
                    "Auto-update",
                    "-2" if variant == "detailed" else "2",
                    "<img src=x onerror=alert(1)>",
                ),
            ]:
                values = [
                    "2026-10-30",
                    "Store App",
                    "1234567890",
                    kind,
                    "1.0",
                    "iPhone",
                    "iOS 26",
                    "Web referrer",
                    "Product page",
                    "",
                    "USA",
                    count,
                    "example.test",
                    campaign,
                    "Product page",
                ]
                writer.writerow(values if variant == "detailed" else values[:12])
            apple.reports.replace_instance(
                store_workspace,
                store_product,
                source_id,
                segments={"part-1": stream.getvalue().encode()},
                expected_segment_ids=["part-1"],
                instance_id="instance-1",
                processing_date="2026-11-01",
                retrieved_at=1793577600,
                expected_binding_revision=1,
            )
            if variant == "detailed":
                # A day that only the detailed report covers.
                earlier = io.StringIO(newline="")
                writer = csv.writer(earlier, delimiter="\t")
                writer.writerow(columns)
                writer.writerow(["2026-10-21", "Store App", "1234567890", "First-time Download", "1.0", "iPhone",
                                 "iOS 26", "Web referrer", "Product page", "", "USA", "5", "", "", "Product page"])
                apple.reports.replace_instance(
                    store_workspace, store_product, source_id,
                    segments={"part-1": earlier.getvalue().encode()}, expected_segment_ids=["part-1"],
                    instance_id="instance-0", processing_date="2026-10-23", retrieved_at=1793577600,
                    expected_binding_revision=1,
                )
        # Whole-app totals, purchases and ad spend for the cost and return block.
        economics_owner = login.accounts._account_for_verified_identity(issuer, "economics-owner")["id"]
        economics_workspace = login.accounts.create_workspace(economics_owner, "Cost evidence")["id"]
        economics_product = service.create_product(
            economics_workspace, "cost-app", "Cost App", android_package="com.example.cost", ios_app_id="1234567891",
        )["id"]
        commerce = AppStoreCommerce(service)
        daily = [90, 100, 95, 85, 90, 100, 95, 85, 90, 110, 130, 150]
        commerce.store_totals(economics_product, "downloads_total", "d1", "2026-12-14", [
            {"day": f"2026-12-{day:02d}", "item": "first_time_download", "source_type": "App Store search",
             "count": count, "proceeds_usd": None} for day, count in enumerate(daily, 1)
        ])
        commerce.store_totals(economics_product, "purchases_total", "p1", "2026-12-14", [
            {"day": "2026-12-11", "item": "", "source_type": "App Store search", "count": 40, "proceeds_usd": 1200.4},
            {"day": "2026-12-12", "item": "2026-12-11", "source_type": "App Store search", "count": 2, "proceeds_usd": 8.5},
        ])
        service.import_exchange_rates([{"day": "2026-12-11", "base": "USD", "quote": "PLN", "rate": 4.0}], "nbp")
        service.import_spend(economics_workspace, economics_product, [
            {"day": day, "channel": "meta", "campaign": "winter", "ad": "", "country": "PL", "currency": "PLN",
             "spend": amount, "clicks": 1, "platform": platform}
            for day, amount, platform in (
                ("2026-12-11", 30.0, "ios"), ("2026-12-12", 34.0, "ios"), ("2026-12-13", 11.0, "ios"),
                ("2026-12-12", 25.5, "android"), ("2026-12-12", 7.0, ""))
        ], "meta_ads")
        apple_jobs = AppleJobs(apple.reports)
        apple_jobs.enqueue(
            store_workspace,
            store_product,
            "apple-detailed",
            [
                dict(
                    instance_id="instance-2",
                    processing_date="2026-11-02",
                    granularity="DAILY",
                )
            ],
            expected_binding_revision=1,
        )
        apple_jobs.fail(
            apple_jobs.claim(store_workspace, store_product, "apple-detailed"),
            "permission",
        )
        def meta_check(ad_account_id, token):
            if "rejected" in token:
                raise MetaError("auth")
            return "PLN"

        def meta_exchange(config, code):
            if code == "rejected":
                raise MetaError("invalid")
            return "EAAB" + ("uiempty" if code == "empty" else "uilogin") * 8

        def meta_accounts(token):
            return [] if "uiempty" in token else [
                {"id": "1234567890", "name": "Orbit PL", "currency": "PLN"},
                {"id": "2234567890", "name": "Orbit US", "currency": "USD"},
            ]

        class AnalyticsReader:
            def __init__(self, credential):
                self.token = credential.get("refresh_token", "")

            def properties(self):
                if "single" in self.token:
                    return [{"id": "223456789", "name": "Other app", "account": "Other Studio"}]
                return [] if "empty" in self.token else [
                    {"id": "123456789", "name": "Orbit app", "account": "Orbit Studio"},
                    {"id": "999999999", "name": "Closed property", "account": "Orbit Studio"},
                ]

            def first_opens(self, property_id, campaigns, since, until):
                if property_id == "999999999":
                    raise AnalyticsError("permission_denied")
                if "ended" in self.token and campaigns != ["fp_"]:
                    raise AnalyticsError("authentication")
                return {"time_zone": "UTC", "rows": [
                    {"day": until.isoformat(), "campaign": c, "users": 12} for c in campaigns if c != "fp_"]}

        class StoreWorkspaceLogin(AnalyticsLogin):
            """The button is on in some workspaces, and goes off where Google ended a sign-in."""

            def available(self, workspace):
                with service.db() as db:
                    named = db.execute("SELECT 1 FROM workspaces WHERE id=? AND name='Button Studio'", (workspace,)).fetchone()
                    ended = db.execute("SELECT 1 FROM analytics_connections WHERE workspace=? AND last_status='authentication'",
                                       (workspace,)).fetchone()
                return workspace == store_workspace or bool(named and not ended)

        def google_exchange(config, code):
            if code == "rejected":
                raise AnalyticsError("authentication")
            return "1//fixture-" + (code if code in ("empty", "single", "ended") else "uirefresh")

        analytics = AnalyticsConnections(
            login.accounts, connections.keys, play=connections, reader_factory=AnalyticsReader,
            login_config=AnalyticsLoginConfig(client_id="1234567890-fixture.apps.googleusercontent.com",
                                              client_secret="fixture-google-client-secret", app_origin=app_origin))
        # The panel suite tests the page. Real key checks are covered by the service tests.
        analytics._safe = lambda credentials: credentials
        class SalesDownloader:
            """One developer account without the financial permission and one with a few orders ten days ago."""

            def __init__(self, credential):
                pass

            def fetch_sales(self, *, bucket, month, known_generation=None):
                if bucket == "pubsite_prod_rev_0000000000":
                    raise DownloadError("permission_denied")
                built = datetime.now(UTC)
                day = (built - timedelta(days=10)).date().isoformat()
                text = io.StringIO(newline="")
                writer = csv.writer(text)
                writer.writerow(["Order Number", "Order Charged Date", "Financial Status", "Package ID", "Currency of Sale", "Item Price"])
                if day.startswith(month):
                    for number, (status, currency, price) in enumerate([
                        ("Charged", "PLN", "20.00"), ("Charged", "PLN", "20.00"), ("Charged", "PLN", "20.00"),
                        ("Refund", "PLN", "20.00"), ("Charged", "IRR", "900.00"),
                    ]):
                        writer.writerow([f"GPA.{number}", day, status, "com.example.store", currency, price])
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as files:
                    files.writestr(f"salesreport_{month.replace('-', '')}.csv", text.getvalue())
                return DownloadedReport(archive.getvalue(), "1", built.strftime("%Y-%m-%dT%H:%M:%SZ"), int(built.timestamp()))

        def sales_rates(since, until):
            return [{"day": (since + timedelta(days=n)).isoformat(), "base": "USD", "quote": "PLN", "rate": 4.0}
                    for n in range((until - since).days + 1)]

        def revenuecat_proceeds(project_id, api_key, since, until, currency):
            if "rejected" in api_key:
                raise RevenueCatError("auth")
            return {"currency": currency, "rows": []}

        sales = PlaySales(login.accounts, connections, downloader_factory=SalesDownloader)
        meta = MetaConnections(login.accounts, connections.keys, check=meta_check)
        app = create_app(
            service,
            {},
            browser=BrowserAPI(
                login,
                os.environ["FIXTURE_APP_KEY"],
                oauth=oauth,
                play_connections=connections,
                apple_connections=apple,
                provider_setups=ProviderSetups(login.accounts, connections.keys),
                meta_connections=meta,
                meta_login=MetaLogin(
                    meta,
                    MetaLoginConfig(app_id="1111111111", app_secret="fixture-meta-app-secret",
                                    config_id="2222222222", app_origin=app_origin),
                    exchange=meta_exchange, list_accounts=meta_accounts,
                ),
                background_provider_setup=True,
                analytics_connections=analytics,
                analytics_login=StoreWorkspaceLogin(analytics, exchange=google_exchange),
                revenuecat_connections=RevenueCatConnections(login.accounts, connections.keys, fetch=revenuecat_proceeds),
                play_sales=sales,
            ),
            workers=[
                AnalyticsRuntime(analytics, 3600, log=lambda line: None),
                PlaySalesRuntime(sales, 3600, log=lambda line: None, rates=sales_rates),
            ],
        )
        uvicorn.run(
            app, host="127.0.0.1", port=port, access_log=False, log_level="error"
        )
