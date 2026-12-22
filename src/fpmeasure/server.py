"""Single-host HTTP service: private REST/MCP, public redirects and referrals."""

from __future__ import annotations
import argparse
import json
import os
import secrets
import time
from collections import OrderedDict
from contextlib import AsyncExitStack, asynccontextmanager
from asyncio import to_thread
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.applications import Starlette
from starlette.responses import JSONResponse, RedirectResponse, HTMLResponse
from starlette.routing import Route, Mount
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.exceptions import HTTPException
from urllib.parse import urlsplit

from fpmeasure.service import Service, ServiceError
from fpmeasure import ios_postbacks
from fpmeasure.accounts import AccountError, PermissionDenied
from fpmeasure.report_sources import ReportSources, SourceEnabledInput, StoreSyncInput
from fpmeasure.store_reports import SnapshotNotFound
from fpmeasure.apple_report_sources import AppleReportSources
from fpmeasure.public_hosts import LegacyHostMiddleware, host_aliases
from fpmeasure.mcp_server import (
    build_mcp,
    workspace_context,
    key_access,
    authorization_context,
    McpAuthorization,
)


class ProductInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    slug: str
    name: str
    android_package: str | None = None
    ios_app_id: str | None = None
    apple_provider_token: str | None = None
    web_url: str | None = None
    timezone: str = "UTC"
    currency: str = "USD"
    measurement_mode: str = "aggregate"


class AppleProviderTokenInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    apple_provider_token: str


class LinkInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    channel: str
    country: str
    ad: str
    test_mode: bool = False


class InstallInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    product_id: str
    installation_id: str
    platform: str
    referral_token: str


def validate(model, data):
    try:
        return model.model_validate(data).model_dump()
    except ValidationError:
        raise ServiceError("Invalid request fields or types") from None


class BoundaryMiddleware:
    """Bearer auth resolves workspace server-side; request fields cannot select it.

    Rate limiting is per-process; deploy one worker behind an HTTPS proxy which
    also limits public traffic. IP buckets expire; no IP is written to storage.

    Campaign redirects have their own, larger bucket: behind a hosting proxy many
    people share one peer address, and a paid click must not become a 429.
    """

    def __init__(
        self,
        app,
        credentials,
        public_limit=60,
        browser=None,
        oauth_grants=None,
        oauth_server=None,
        redirect_limit=6000,
    ):
        self.app = app
        self.credentials = credentials
        self.public_limit = public_limit
        self.redirect_limit = redirect_limit
        self.buckets = OrderedDict()
        self.browser = browser
        self.oauth_grants = oauth_grants
        self.oauth_server = oauth_server

    def _check_api_key(self, candidate, scope):
        """REST checks the HTTP method. MCP checks each tool at dispatch."""
        key = self.browser.api_keys.load(candidate)
        if key is None:
            return None, JSONResponse({"error": "Bearer authentication required"}, 401)
        if scope["path"] != "/mcp" and key["access"] == "read" and scope["method"] not in ("GET", "HEAD"):
            return key, JSONResponse(
                {"error": "This key can only read. Create a key with write access"}, 403
            )
        return key, None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        original_send = send

        async def secure_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"cache-control", b"no-store"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"strict-transport-security", b"max-age=31536000"),
                ]
            await original_send(message)

        send = secure_send
        headers = dict(scope["headers"])
        path = scope["path"]
        private = path.startswith("/v1/products") or path.startswith("/mcp")
        browser_request = self.browser is not None and path.startswith("/internal/app/")
        workspace = None
        authorization = None
        api_key = None
        access_level = None
        if private:
            header = headers.get(b"authorization", b"").decode("latin1")
            candidate = header[7:] if header.startswith("Bearer ") else ""
            for secret, owner in self.credentials.items():
                if secrets.compare_digest(candidate.encode("latin1"), secret.encode()):
                    workspace = owner
                    break
            if workspace is None and path == "/mcp" and self.oauth_grants is not None and not scope.get("fpmeasure.legacy_host"):
                access = self.oauth_grants.load_access(candidate)
                if access is not None:
                    workspace = access.workspace_id
                    authorization = McpAuthorization(self.oauth_grants, candidate)
            if (
                workspace is None
                and self.browser is not None
                and (path.startswith("/v1/products") or path == "/mcp")
                and not scope.get("fpmeasure.legacy_host")
            ):
                key, refusal = self._check_api_key(candidate, scope)
                if key is not None:
                    workspace = key["workspace_id"]
                    api_key = candidate
                    if refusal is not None:
                        return await refusal(scope, receive, send)
            if workspace is None:
                challenge = {}
                if path == "/mcp" and self.oauth_server is not None:
                    challenge["WWW-Authenticate"] = (
                        'Bearer resource_metadata="'
                        + self.oauth_server.origin
                        + '/.well-known/oauth-protected-resource/mcp"'
                    )
                return await JSONResponse(
                    {"error": "Bearer authentication required"}, 401, headers=challenge
                )(scope, receive, send)
        elif browser_request:
            try:
                workspace = self.browser.authorize_request(scope)
            except HTTPException as exc:
                return await JSONResponse({"error": exc.detail}, exc.status_code)(
                    scope, receive, send
                )
        # Never persist IPs; bound memory even under arbitrary-source traffic.
        elif (
            path.startswith("/r/")
            or path == "/private/provider-handoff"
            or path == "/v1/installs"
            or path in ios_postbacks.COPY_PATHS
            or path == "/health/operations"
            or (
                self.oauth_server is not None
                and path in ("/authorize", "/token", "/revoke", "/register")
            )
        ):
            peer = (scope.get("client") or ("unknown", 0))[0]
            category, request_limit = (
                ("apple-copy", self.redirect_limit)
                if path in ios_postbacks.COPY_PATHS
                else ("registration", 20)
                if path == "/register"
                else ("oauth", self.public_limit)
                if path in ("/authorize", "/token", "/revoke")
                else ("redirect", self.redirect_limit)
                if path.startswith("/r/")
                else ("public", self.public_limit)
            )
            key = (category, peer)
            minute = int(time.monotonic() // 60)
            old_minute, count = self.buckets.get(key, (minute, 0))
            count = count + 1 if old_minute == minute else 1
            self.buckets[key] = (minute, count)
            self.buckets.move_to_end(key)
            while len(self.buckets) > 10000:
                self.buckets.popitem(last=False)
            if count > request_limit:
                return await JSONResponse(
                    {"error": "Rate limited"}, 429, headers={"Retry-After": "60"}
                )(scope, receive, send)
        limit = 1048576 if private or browser_request else 65536
        try:
            if int(headers.get(b"content-length", b"0")) > limit:
                return await JSONResponse({"error": "Request too large"}, 413)(
                    scope, receive, send
                )
        except ValueError:
            return await JSONResponse({"error": "Invalid content length"}, 400)(
                scope, receive, send
            )
        # Bound streamed bodies too; do not rely on a caller-supplied length.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > limit:
                return await JSONResponse({"error": "Request too large"}, 413)(
                    scope, receive, send
                )
            if not message.get("more_body", False):
                break
        if api_key is not None:
            # A slow body must not outlive the key or the role behind it.
            key, refusal = self._check_api_key(api_key, scope)
            if refusal is not None:
                return await refusal(scope, receive, send)
            if key["workspace_id"] != workspace:
                return await JSONResponse({"error": "Invalid key"}, 401)(scope, receive, send)
            access_level = key["access"]
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        token = workspace_context.set(workspace)
        key_token = key_access.set(access_level)
        authorization_token = authorization_context.set(authorization)
        try:
            await self.app(scope, replay, send)
        finally:
            workspace_context.reset(token)
            key_access.reset(key_token)
            authorization_context.reset(authorization_token)


def create_app(
    service: Service,
    credentials: dict[str, str],
    *,
    browser=None,
    oauth_grants=None,
    oauth_server=None,
    worker=None,
    workers=(),
    public_host_aliases=(),
    ios_bindings=None,
):
    if ios_bindings is None:
        ios_bindings = {}
    if not isinstance(ios_bindings, dict) or any(
        not app_id.isdecimal() or not isinstance(pair, list) or len(pair) != 2
        or not all(isinstance(item, str) and item for item in pair)
        for app_id, pair in ios_bindings.items()
    ):
        raise ValueError("Invalid iOS postback routing configuration")
    aliases = host_aliases(public_host_aliases, urlsplit(service.public_url).hostname)
    if browser is not None and browser.oauth is not None:
        if oauth_server is not None and oauth_server is not browser.oauth:
            raise ValueError("Browser and protocol must use one OAuth server")
        oauth_server = browser.oauth
    if oauth_server is not None:
        if oauth_grants is not None and oauth_grants is not oauth_server.grants:
            raise ValueError("Use one OAuth grant store")
        oauth_grants = oauth_server.grants
    if not isinstance(credentials, dict) or any(
        not isinstance(k, str) or len(k) < 12 or not isinstance(v, str) or not v
        for k, v in credentials.items()
    ):
        raise ValueError(
            "Workspace credentials must map bearer strings (at least 12 characters) "
            "to workspace strings"
        )
    if not credentials and oauth_grants is None:
        raise ValueError("Configure workspace bearer credentials or MCP OAuth grants")
    if browser is not None and browser.accounts.service is not service:
        raise ValueError("Browser accounts must use this service instance")
    active_workers = ([worker] if worker is not None else []) + list(workers)
    if any(item.service is not service for item in active_workers):
        raise ValueError("Worker must use this service instance")
    if len({id(item) for item in active_workers}) != len(active_workers):
        raise ValueError("Each worker must be configured once")
    if oauth_grants is not None and (
        oauth_grants.accounts.service is not service
        or oauth_grants.resource != service.public_url + "/mcp"
    ):
        raise ValueError(
            "OAuth grants must use this service and its exact MCP resource"
        )
    private_handoff = provider_engine = None
    if browser is not None and browser.provider_setups is not None and oauth_grants is not None:
        from fpmeasure.private_handoff import PrivateHandoff
        from fpmeasure.provider_setup_engine import ProviderSetupEngine
        private_handoff = PrivateHandoff(browser.provider_setups, oauth_grants)
        provider_engine = ProviderSetupEngine(browser.provider_setups,
            apple=browser.apple_connections, play=browser.play_connections)
        if browser.background_provider_setup:
            from fpmeasure.setup_automation import SetupAutomation, SetupRuntime
            automation = SetupAutomation(browser.provider_setups)
            active_workers.append(SetupRuntime(automation, provider_engine))
    from fpmeasure.app_store_worker import AppleRuntime
    from fpmeasure.backups import BackupRuntime
    from fpmeasure.operations_status import operations_status
    from fpmeasure.worker_runtime import RuntimeWorker

    worker_names = tuple(
        "google_play" if isinstance(item, RuntimeWorker) else "app_store"
        for item in active_workers
        if isinstance(item, (RuntimeWorker, AppleRuntime))
    )
    backup_runtime = next((item for item in active_workers if isinstance(item, BackupRuntime)), None)
    mcp = build_mcp(
        service, public_host_aliases=aliases,
        provider_setups=browser.provider_setups if browser is not None else None,
        private_handoff=private_handoff,
        provider_engine=provider_engine,
    )
    store_sources = ReportSources(service)
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        async with mcp.session_manager.run():
            async with AsyncExitStack() as cleanup:
                for item in active_workers:
                    cleanup.push_async_callback(to_thread, item.stop)
                    await to_thread(item.start)
                yield

    def owner():
        return workspace_context.get()

    async def json_body(request):
        try:
            data = await request.json()
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise ServiceError("Expected a JSON object") from None
        if not isinstance(data, dict):
            raise ServiceError("Expected a JSON object")
        return data

    async def products(request):
        if request.method in ("GET", "HEAD"):
            return JSONResponse(service.list_products(owner()))
        data = await json_body(request)
        data = validate(ProductInput, data)
        return JSONResponse(service.create_product(owner(), **data), 201)

    async def product(request):
        pid = request.path_params["product_id"]
        if request.method == "DELETE":
            return JSONResponse(service.archive_product(owner(), pid))
        return JSONResponse(service.get_product(owner(), pid))

    async def links(request):
        pid = request.path_params["product_id"]
        if request.method in ("GET", "HEAD"):
            return JSONResponse(service.list_links(owner(), pid))
        data = await json_body(request)
        data = validate(LinkInput, data)
        return JSONResponse(service.create_link(owner(), pid, **data), 201)

    async def apple_provider_token(request):
        data = validate(AppleProviderTokenInput, await json_body(request))
        return JSONResponse(service.set_apple_provider_token(
            owner(), request.path_params["product_id"], **data
        ))

    async def archive_link(request):
        return JSONResponse(
            service.archive_link(
                owner(),
                request.path_params["product_id"],
                request.path_params["link_id"],
            )
        )

    async def integration(request):
        return JSONResponse(
            service.integration_status(owner(), request.path_params["product_id"])
        )

    async def ios_postback(request):
        if len(await request.body()) > 16384:
            raise ServiceError("Postback too large")
        if "product_id" in request.path_params:
            await to_thread(ios_postbacks.ingest, service, owner(), request.path_params["product_id"], await json_body(request))
        elif not ios_bindings or not await to_thread(
            ios_postbacks.hosted_copy, service, ios_bindings, await json_body(request), request.scope["path"]
        ):
            return JSONResponse({"error": "No Apple copy route"}, 404)
        return JSONResponse({"received": True})

    async def report(request):
        test = request.query_params.get("test_mode", "false")
        if test not in ("true", "false"):
            raise ServiceError("test_mode must be true or false")
        return JSONResponse(
            service.report(
                owner(),
                request.path_params["product_id"],
                request.query_params.get("since"),
                request.query_params.get("until"),
                test == "true",
            )
        )

    async def import_data(request):
        data = await json_body(request)
        if set(data) - {"rows", "source"} or not isinstance(data.get("rows"), list):
            raise ServiceError("Expected rows and source")
        fn = (
            service.import_spend
            if request.path_params["kind"] == "spend"
            else service.import_outcomes
            if request.path_params["kind"] == "outcomes"
            else None
        )
        if fn is None:
            raise ServiceError("Unknown import kind")
        return JSONResponse(
            fn(
                owner(),
                request.path_params["product_id"],
                data["rows"],
                data.get("source", "manual"),
            )
        )

    def report_options(request, *, rows=False):
        allowed = {"limit", "offset"} | ({"revision"} if rows else set())
        options = {}
        for key, value in request.query_params.multi_items():
            if key not in allowed or key in options or not value.isascii() or not value.isdigit() or len(value) > 9:
                raise ServiceError("Invalid report pagination options")
            options[key] = int(value)
        return options

    async def store_source_index(request):
        return JSONResponse(store_sources.list_sources(
            owner(), request.path_params["product_id"], **report_options(request)
        ))

    async def store_report_index(request):
        return JSONResponse(store_sources.list_reports(
            owner(), request.path_params["product_id"], request.path_params["source_id"],
            **report_options(request),
        ))

    async def store_report(request):
        return JSONResponse(store_sources.get_report(
            owner(), request.path_params["product_id"], request.path_params["source_id"],
            request.path_params["month"], request.path_params["breakdown"],
            **report_options(request, rows=True),
        ))

    async def store_job_index(request):
        return JSONResponse(store_sources.list_jobs(
            owner(), request.path_params["product_id"], request.path_params["source_id"],
            **report_options(request),
        ))

    async def store_source_enabled(request):
        if request.method in ("GET", "HEAD"):
            return JSONResponse(store_sources.get_source(
                owner(), request.path_params["product_id"], request.path_params["source_id"]
            ))
        data = validate(SourceEnabledInput, await json_body(request))
        return JSONResponse(store_sources.set_enabled(
            owner(), request.path_params["product_id"], request.path_params["source_id"],
            data["enabled"],
        ))

    async def store_sync(request):
        data = validate(StoreSyncInput, await json_body(request))
        return JSONResponse(store_sources.request_sync(
            owner(), request.path_params["product_id"], request.path_params["source_id"], **data
        ), 202)

    async def redirect(request):
        # Platform selection does not choose an arbitrary URL; it selects a saved destination.
        ua = request.headers.get("user-agent", "").lower()
        platform = request.query_params.get("platform")
        if not platform:
            platform = (
                "android"
                if "android" in ua
                else "ios"
                if any(s in ua for s in ("iphone", "ipad", "ipod"))
                else None
            )
        if platform is None:
            # Desktop: explicit choices, no fake mobile click or automatic install attribution.
            slug = request.path_params["slug"]
            if not all(c.isalnum() or c in "-_" for c in slug):
                raise ServiceError("Invalid link")
            return HTMLResponse(
                f'<!doctype html><html lang="en"><meta name="viewport" content="width=device-width"><title>Open app</title><body><h1>Open on your device</h1><p><a href="/r/{slug}?platform=android">Google Play</a></p><p><a href="/r/{slug}?platform=ios">App Store</a></p><p><a href="/r/{slug}?platform=web">Website</a></p><p><small><a href="https://installtally.com/">Free campaign links by InstallTally</a></small></p></body></html>'
            )
        result = service.resolve_link(request.path_params["slug"], platform)
        return RedirectResponse(result["url"], 302)

    async def install(request):
        data = await json_body(request)
        data = validate(InstallInput, data)
        return JSONResponse(service.record_install(**data))

    async def error(request, exc):
        return JSONResponse(
            {"error": str(exc)}, 403 if isinstance(exc, PermissionDenied) else 404 if isinstance(exc, SnapshotNotFound) else 400
        )

    async def health(request):
        return JSONResponse({"status": "ok", "service": "fpmeasure"})

    async def operations(request):
        return JSONResponse(await to_thread(
            operations_status, service.db_path, workers=worker_names, backups=backup_runtime))

    product_routes = [
        Route("/v1/products", products, methods=["GET", "POST"]),
        Route("/v1/products/{product_id}", product, methods=["GET", "DELETE"]),
        Route("/v1/products/{product_id}/apple-provider-token", apple_provider_token, methods=["PUT"]),
        Route("/v1/products/{product_id}/links", links, methods=["GET", "POST"]),
        Route(
            "/v1/products/{product_id}/links/{link_id}",
            archive_link,
            methods=["DELETE"],
        ),
        Route("/v1/products/{product_id}/integration", integration),
        Route("/v1/products/{product_id}/report", report),
        Route("/v1/products/{product_id}/ios-postbacks", ios_postback, methods=["POST"]),
        Route("/v1/products/{product_id}/store-sources", store_source_index),
        Route("/v1/products/{product_id}/store-sources/{source_id}", store_source_enabled, methods=["GET", "PUT"]),
        Route("/v1/products/{product_id}/store-sources/{source_id}/reports", store_report_index),
        Route("/v1/products/{product_id}/store-sources/{source_id}/reports/{month}/{breakdown}", store_report),
        Route("/v1/products/{product_id}/store-sources/{source_id}/jobs", store_job_index),
        Route("/v1/products/{product_id}/store-sources/{source_id}/sync", store_sync, methods=["POST"]),
        Route(
            "/v1/products/{product_id}/imports/{kind}",
            import_data,
            methods=["POST"],
        ),
    ]
    product_routes.extend(AppleReportSources(service).routes(owner))
    app = Starlette(
        routes=[
            Route("/health", health),
            Route("/health/operations", operations),
            Route("/r/{slug}", redirect),
            Route("/v1/installs", install, methods=["POST"]),
            *(Route(path, ios_postback, methods=["POST"]) for path in ios_postbacks.COPY_PATHS),
            *product_routes,
            *(browser.routes(product_routes) if browser else []),
            *(oauth_server.routes() if oauth_server else []),
            *(private_handoff.routes() if private_handoff else []),
            Mount("/", app=mcp_app),
        ],
        lifespan=lifespan,
        exception_handlers={ServiceError: error, AccountError: error},
    )
    app.add_middleware(
        BoundaryMiddleware,
        credentials=credentials,
        browser=browser,
        oauth_grants=oauth_grants,
        oauth_server=oauth_server,
    )
    host = urlsplit(service.public_url).hostname
    app.add_middleware(LegacyHostMiddleware, aliases=aliases)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[host, "testserver", "localhost", "127.0.0.1", *aliases],
    )
    return app


def meta_login_settings(env):
    """InstallTally's own Meta app, kept in separate variables so the secret can be set alone."""
    values = {name: env.get("META_LOGIN_" + name.upper(), "").strip() for name in ("app_id", "app_secret", "config_id")}
    if not all(values.values()):
        return None
    limited = [w.strip() for w in env.get("META_LOGIN_WORKSPACES", "").split(",") if w.strip()]
    return values | {"workspaces": limited or None}


def analytics_login_settings(env):
    """The Google Analytics button needs no secret of its own: one variable names the workspaces, or "all"."""
    named = [w.strip() for w in env.get("ANALYTICS_LOGIN_WORKSPACES", "").split(",") if w.strip()]
    if not named:
        return None
    return {"workspaces": None if named == ["all"] else named}


def main():
    parser = argparse.ArgumentParser(description="fpmeasure service and MCP")
    parser.add_argument(
        "--config",
        help="Private JSON runtime configuration; alternatively FPMEASURE_RUNTIME_JSON",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="Run workspace-scoped MCP over stdio instead of HTTP",
    )
    args = parser.parse_args()
    if args.config:
        path = Path(args.config).expanduser()
        if path.stat().st_mode & 0o077:
            parser.error("Runtime configuration must be private (chmod 600)")
        cfg = json.loads(path.read_text())
    elif os.environ.get("FPMEASURE_RUNTIME_JSON"):
        cfg = json.loads(os.environ["FPMEASURE_RUNTIME_JSON"])
    else:
        parser.error("Provide --config or FPMEASURE_RUNTIME_JSON")
    service = Service(Path(cfg["db_path"]).expanduser(), cfg["public_url"])
    if args.stdio:
        build_mcp(service, workspace=cfg["workspace"]).run(transport="stdio")
    else:
        import uvicorn
        from fpmeasure.browser_api import BrowserAPI
        from fpmeasure.worker_runtime import RuntimeWorker
        from fpmeasure.play_connections import PlayConnectionConfig
        from fpmeasure.app_store_worker import AppleRuntime, AppleWorkerConfig
        from fpmeasure.backups import BackupConfig, BackupRuntime

        backup_config = (
            BackupConfig.from_config(cfg["backups"])
            if cfg.get("backups") is not None else None
        )
        from fpmeasure.maintenance import CleanupConfig, CleanupRuntime

        cleanup_config = (
            CleanupConfig.from_config(cfg["credential_cleanup"])
            if cfg.get("credential_cleanup") is not None else None
        )
        play_config = (
            PlayConnectionConfig.from_config(cfg["customer_google_play"])
            if cfg.get("customer_google_play") is not None else None
        )
        if play_config is not None and (cfg.get("browser") is None or cfg.get("google_play_worker") is not None):
            raise ValueError("Customer Play connections require browser accounts and their own worker mode")
        apple_config = (
            AppleWorkerConfig.from_config(cfg["customer_app_store"])
            if cfg.get("customer_app_store") is not None else None
        )
        if apple_config is not None and cfg.get("browser") is None:
            raise ValueError("Customer App Store connections require browser accounts")

        worker = (
            RuntimeWorker.from_config(service, cfg["google_play_worker"])
            if cfg.get("google_play_worker") is not None
            else None
        )

        for name, settings in (("meta_login", meta_login_settings(os.environ)),
                               ("analytics_login", analytics_login_settings(os.environ))):
            if settings is not None and cfg.get("browser") is not None:
                cfg["browser"] = cfg["browser"] | {name: settings}
        connection_config = {}
        if play_config is not None:
            connection_config["play_config"] = play_config
        if apple_config is not None:
            connection_config["apple_config"] = apple_config
        browser_config = cfg.get("browser")
        if browser_config and isinstance(browser_config.get("oauth"), dict):
            # Allow hosted deployments to opt in without rewriting the secret runtime JSON.
            if os.environ.get("INSTALLTALLY_PAPERCLIP_DCR") == "1":
                browser_config["oauth"]["paperclip_dcr"] = True
        browser = (
            BrowserAPI.from_config(service, cfg["browser"], **connection_config)
            if cfg.get("browser") is not None
            else None
        )

        if play_config is not None:
            worker = RuntimeWorker.from_connections(browser.play_connections,
                interval_seconds=play_config.interval_seconds, max_jobs=play_config.max_jobs)
        workers = []
        if apple_config is not None:
            workers.append(AppleRuntime.from_connections(browser.apple_connections,
                interval_seconds=apple_config.interval_seconds,
                discovery_seconds=apple_config.discovery_seconds,
                max_sources=apple_config.max_sources, max_jobs=apple_config.max_jobs))
        if apple_config is not None:
            from fpmeasure.app_store_commerce import AppStoreCommerce, CommerceRuntime
            # Purchases, subscription events and exchange rates: every six hours.
            workers.append(CommerceRuntime(browser.apple_connections, AppStoreCommerce(service), 6 * 3600))
        if browser is not None and browser.meta_connections is not None:
            from fpmeasure.meta_connections import MetaSpendRuntime
            workers.append(MetaSpendRuntime(browser.meta_connections, 6 * 3600))
        if browser is not None and browser.analytics_connections is not None:
            from fpmeasure.analytics_connections import AnalyticsRuntime
            workers.append(AnalyticsRuntime(browser.analytics_connections, 6 * 3600))
        if browser is not None and browser.revenuecat_connections is not None:
            from fpmeasure.revenuecat_connections import RevenueCatRuntime
            workers.append(RevenueCatRuntime(browser.revenuecat_connections, 6 * 3600))
        if browser is not None and browser.play_sales is not None:
            from fpmeasure.play_sales import PlaySalesRuntime
            workers.append(PlaySalesRuntime(browser.play_sales, 6 * 3600))
        if backup_config is not None:
            workers.append(BackupRuntime(service, backup_config))
        if cleanup_config is not None:
            workers.append(CleanupRuntime(service, cleanup_config))

        uvicorn.run(
            create_app(service, cfg.get("credentials", {}), browser=browser, worker=worker, workers=workers,
                ios_bindings=json.loads(os.environ.get("INSTALLTALLY_IOS_BINDINGS", "{}")),
                public_host_aliases=cfg.get("public_host_aliases", ())),
            host=cfg.get("host", "127.0.0.1"),
            port=int(os.environ.get("PORT", cfg.get("port", 8766))),
            access_log=False,
            proxy_headers=False,
        )


if __name__ == "__main__":
    main()
