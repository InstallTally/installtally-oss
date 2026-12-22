"""Private application-server API; browser cookies are owned by the Svelte server.

Every request requires an application key. Account requests additionally require
an opaque user session; writes require the application's exact Origin and CSRF
proof. This key alone never grants access to customer reports or membership.
"""

import secrets
from asyncio import to_thread
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.routing import Route

from fpmeasure.account_links import AccountLinks
from fpmeasure.accounts import AccountError, Accounts, PermissionDenied
from fpmeasure.api_keys import ApiKeys
from fpmeasure.app_store_campaigns import AppStoreCampaigns
from fpmeasure.app_store_connections import AppleConnections
from fpmeasure.apple_connection_api import AppleConnectionAPI
from fpmeasure.cimd import ClientMetadata
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import OAuthGrants
from fpmeasure.oidc import OidcConfig, OidcLogin
from fpmeasure.overview import overview
from fpmeasure.play_connections import ConnectionNotFound, PlayConnections
from fpmeasure.provider_setup_api import ProviderSetupAPI

PREFIX = "/internal/app"


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class WorkspaceInput(Input):
    name: str


class MemberInput(Input):
    role: str


class NewsInput(Input):
    granted: bool


class LinkLabelInput(Input):
    label: str


class CampaignsFileInput(Input):
    text: str


class ApiKeyInput(Input):
    name: str
    access: Literal["read", "write"]
    request_id: str


class LoginInput(Input):
    state: str
    binding: str
    code: str
    previous_token: str | None = None


class AccountProofInput(Input):
    state: str
    binding: str
    code: str


class ShareInput(Input):
    workspace_ids: list[str]
    grant_ids: list[str]


class ConsentInput(Input):
    request: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    binding: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$", repr=False)


class ApprovalInput(ConsentInput):
    # A panel released before several workspaces were possible sends one ID.
    workspace_id: str | None = None
    workspace_ids: list[str] | None = None
    scopes: list[str]
    # Accounts proven in this consent window; see account_links.py.
    account_links: list[str] = Field(default_factory=list, max_length=5)


class GrantWorkspaceInput(Input):
    workspace_id: str


class OAuthConfig(Input):
    clients: list[dict] = Field(default_factory=list, max_length=100)
    cimd: bool = False
    paperclip_dcr: bool = False


class PlayConnectionInput(Input):
    bucket: str | None = Field(default=None, max_length=100)
    credentials: dict = Field(repr=False)
    expected_revision: int = Field(ge=0)
    months_back: int = Field(default=3, ge=1, le=24)
    breakdowns: list[Literal["country", "traffic_source"]] = Field(
        default_factory=lambda: ["country", "traffic_source"],
        min_length=1,
        max_length=2,
    )
    acknowledge_account_wide_access: bool


class DisconnectPlayInput(Input):
    expected_revision: int = Field(ge=1)


class MetaLoginSettings(Input):
    app_id: str
    app_secret: str = Field(min_length=1, repr=False)
    config_id: str
    workspaces: list[str] | None = None


class AnalyticsLoginSettings(Input):
    workspaces: list[str] | None = None


class BrowserConfig(Input):
    issuer: str
    client_id: str
    client_secret: str = Field(min_length=1, repr=False)
    app_origin: str
    application_key: str = Field(min_length=32, repr=False)
    oauth: OAuthConfig | None = None
    private_mcp_setup: bool = False
    background_provider_setup: bool = False
    meta_login: MetaLoginSettings | None = None
    analytics_login: AnalyticsLoginSettings | None = None


async def _body(request, model):
    try:
        return model.model_validate(await request.json()).model_dump()
    except (ValueError, UnicodeDecodeError, ValidationError):
        raise AccountError("Invalid request fields or types") from None


def _meta_connections(accounts, provider_config):
    if provider_config is None:
        return None
    from fpmeasure.meta_connections import MetaConnections

    return MetaConnections(accounts, provider_config.keys)


def _analytics_connections(accounts, provider_config, play, login_config):
    if provider_config is None:
        return None
    from fpmeasure.analytics_connections import AnalyticsConnections

    return AnalyticsConnections(accounts, provider_config.keys, play=play, login_config=login_config)


def _revenuecat_connections(accounts, provider_config):
    if provider_config is None:
        return None
    from fpmeasure.revenuecat_connections import RevenueCatConnections

    return RevenueCatConnections(accounts, provider_config.keys)


def _play_sales(accounts, play):
    if play is None:
        return None
    from fpmeasure.play_sales import PlaySales

    return PlaySales(accounts, play)


def _limit(settings):
    """The workspaces that see a button, or None for all."""
    workspaces = settings.pop("workspaces")
    return None if workspaces is None else tuple(workspaces)


def _meta_login_config(settings, app_origin):
    if settings is None:
        return None
    from fpmeasure.meta_login import MetaLoginConfig

    workspaces = _limit(settings)
    return MetaLoginConfig(**settings, app_origin=app_origin, workspaces=workspaces)


def _analytics_login_config(settings, oidc_config):
    """The Google client of the sign-in, which also reads the connections made with the button.

    The settings decide only about the button. Without them the saved connections must keep importing.
    """
    from fpmeasure.analytics_login import AnalyticsLoginConfig

    try:
        return AnalyticsLoginConfig(client_id=oidc_config.client_id, client_secret=oidc_config.client_secret,
                                    app_origin=oidc_config.app_origin, workspaces=_limit(settings) if settings else None)
    except ValueError:
        if settings is not None:
            raise
        return None  # this server signs people in elsewhere, so nobody has used the button


class BrowserAPI:
    @classmethod
    def from_config(cls, service, config, *, play_config=None, apple_config=None):
        try:
            data = BrowserConfig.model_validate(config).model_dump()
            application_key = data.pop("application_key")
            oauth_config = data.pop("oauth")
            private_mcp_setup = data.pop("private_mcp_setup")
            background_provider_setup = data.pop("background_provider_setup")
            if background_provider_setup and not private_mcp_setup:
                raise ValueError("Background setup requires private credential custody")
            if private_mcp_setup and (oauth_config is None or (play_config is None and apple_config is None)):
                raise ValueError("Private MCP setup requires OAuth and provider encryption")
            meta_settings = data.pop("meta_login")
            analytics_settings = data.pop("analytics_login")
            oidc_config = OidcConfig(**data)
            meta_login_config = _meta_login_config(meta_settings, oidc_config.app_origin)
            analytics_login_config = _analytics_login_config(analytics_settings, oidc_config)
            if oauth_config is not None:
                OAuthServer.validate_configuration(
                    service.public_url,
                    oidc_config.app_origin,
                    oauth_config["clients"],
                    allow_metadata=oauth_config["cimd"] or oauth_config["paperclip_dcr"],
                )
        except ValueError:
            # Pydantic errors include input values; do not expose secrets.
            raise ValueError("Invalid browser configuration fields") from None
        accounts = Accounts(service)
        oauth = (
            OAuthServer(
                OAuthGrants(accounts, service.public_url + "/mcp"),
                oidc_config.app_origin,
                oauth_config["clients"],
                metadata=ClientMetadata() if oauth_config["cimd"] else None,
                paperclip_dcr=oauth_config["paperclip_dcr"],
            )
            if oauth_config is not None
            else None
        )
        provider_setups = None
        if private_mcp_setup:
            from fpmeasure.provider_setups import ProviderSetups
            keys = apple_config.keys if apple_config is not None else play_config.keys
            provider_setups = ProviderSetups(accounts, keys)
        # Ad spend connections share the provider encryption keys.
        meta_connections = _meta_connections(accounts, apple_config or play_config)
        meta_login = None
        if meta_connections is not None and meta_login_config is not None:
            from fpmeasure.meta_login import MetaLogin
            meta_login = MetaLogin(meta_connections, meta_login_config)
        play_connections = (
            PlayConnections(accounts, play_config.keys, managed_readers=play_config.managed_readers)
            if play_config is not None
            else None
        )
        analytics_connections = _analytics_connections(
            accounts, apple_config or play_config, play_connections, analytics_login_config)
        analytics_login = None
        if analytics_connections is not None and analytics_settings is not None:
            from fpmeasure.analytics_login import AnalyticsLogin
            analytics_login = AnalyticsLogin(analytics_connections)
        return cls(
            OidcLogin(accounts, oidc_config),
            application_key,
            oauth=oauth,
            provider_setups=provider_setups,
            background_provider_setup=background_provider_setup,
            play_connections=play_connections,
            apple_connections=AppleConnections(accounts, apple_config.keys)
            if apple_config is not None
            else None,
            meta_connections=meta_connections,
            meta_login=meta_login,
            analytics_connections=analytics_connections,
            analytics_login=analytics_login,
            revenuecat_connections=_revenuecat_connections(accounts, apple_config or play_config),
            play_sales=_play_sales(accounts, play_connections),
        )

    def __init__(
        self,
        login: OidcLogin,
        application_key: str,
        *,
        oauth=None,
        play_connections=None,
        apple_connections=None,
        provider_setups=None,
        background_provider_setup=False,
        meta_connections=None,
        meta_login=None,
        analytics_connections=None,
        analytics_login=None,
        revenuecat_connections=None,
        play_sales=None,
    ):
        if not isinstance(application_key, str) or len(application_key) < 32:
            raise ValueError(
                "Configure a separate application key of at least 32 characters"
            )
        self.login = login
        self.accounts = login.accounts
        self.account_links = AccountLinks(login, oauth)
        self.api_keys = ApiKeys(self.accounts, clock=self.accounts.clock)
        self._application_key = application_key.encode()
        if oauth is not None and (
            oauth.grants.accounts is not self.accounts
            or oauth.app_origin != login.config.app_origin
        ):
            raise ValueError("Browser OAuth must use the same accounts and app origin")
        self.oauth = oauth
        if (
            play_connections is not None
            and play_connections.accounts is not self.accounts
        ):
            raise ValueError("Play connections must use the same accounts")
        self.play_connections = play_connections
        if (
            apple_connections is not None
            and apple_connections.accounts is not self.accounts
        ):
            raise ValueError("Apple connections must use the same accounts")
        self.apple_connections = apple_connections
        if meta_connections is not None and meta_connections.accounts is not self.accounts:
            raise ValueError("Meta connections must use the same accounts")
        self.meta_connections = meta_connections
        if meta_login is not None and meta_login.connections is not meta_connections:
            raise ValueError("Meta login must use the same connections")
        self.meta_login = meta_login
        if analytics_connections is not None and analytics_connections.accounts is not self.accounts:
            raise ValueError("Analytics connections must use the same accounts")
        self.analytics_connections = analytics_connections
        if analytics_login is not None and analytics_login.connections is not analytics_connections:
            raise ValueError("Analytics login must use the same connections")
        self.analytics_login = analytics_login
        if revenuecat_connections is not None and revenuecat_connections.accounts is not self.accounts:
            raise ValueError("RevenueCat connections must use the same accounts")
        self.revenuecat_connections = revenuecat_connections
        if play_sales is not None and play_sales.accounts is not self.accounts:
            raise ValueError("Google Play sales must use the same accounts")
        self.play_sales = play_sales
        if provider_setups is not None and provider_setups.accounts is not self.accounts:
            raise ValueError("Provider setups must use the same accounts")
        self.provider_setups = provider_setups
        if background_provider_setup and provider_setups is None:
            raise ValueError("Background setup requires private credential custody")
        self.background_provider_setup = background_provider_setup

    def authorize_request(self, scope):
        headers = dict(scope["headers"])
        auth = headers.get(b"authorization", b"")
        candidate = auth[4:] if auth.startswith(b"App ") else b""
        if not secrets.compare_digest(candidate, self._application_key):
            raise HTTPException(401, "Application authentication required")
        unsafe = scope["method"] not in ("GET", "HEAD", "OPTIONS")
        if (
            unsafe
            and headers.get(b"origin", b"") != self.login.config.app_origin.encode()
        ):
            raise HTTPException(403, "Application origin required")
        if scope["path"] in (PREFIX + "/login/start", PREFIX + "/login/complete") or (
            self.oauth is not None and scope["path"] == PREFIX + "/oauth/start"
        ):
            return None
        token = headers.get(b"x-fpmeasure-session", b"").decode("latin1")
        try:
            account_id = self.accounts.authenticate(token)
        except AccountError:
            raise HTTPException(401, "Valid customer session required") from None
        if unsafe:
            try:
                self.accounts.check_csrf(
                    token, headers.get(b"x-fpmeasure-csrf", b"").decode("latin1")
                )
            except AccountError:
                raise HTTPException(403, "Session CSRF proof required") from None
        scope.setdefault("state", {})["account_id"] = account_id
        if scope["path"] == PREFIX + "/products" or scope["path"].startswith(
            PREFIX + "/products/"
        ):
            workspace = headers.get(b"x-fpmeasure-workspace", b"").decode("latin1")
            try:
                self.accounts.authorize(
                    account_id, workspace, "write" if unsafe else "read"
                )
            except PermissionDenied:
                raise HTTPException(
                    403, "Workspace not found or permission denied"
                ) from None
            return workspace
        return None

    def routes(self, product_routes):
        async def begin(request):
            await _body(request, Input)
            result = await self.login.begin()
            return JSONResponse(
                {
                    "url": result.url,
                    "binding": result.binding,
                    "expires_at": result.expires_at,
                }
            )

        async def complete(request):
            data = await _body(request, LoginInput)
            session = await self.login.complete(**data)
            return JSONResponse(
                {
                    "token": session.token,
                    "csrf_token": session.csrf_token,
                    "expires_at": session.expires_at,
                }
            )

        async def me(request):
            account_id = request.state.account_id
            with self.accounts.service.db() as db:
                account = self.accounts._account(db, account_id)
            return JSONResponse(
                {
                    "account": account,
                    "contact": self.login.contacts.view(account_id),
                    "workspaces": self.accounts.list_workspaces(account_id),
                    "capabilities": {
                        "google_play_connections": self.play_connections is not None,
                        "app_store_connections": self.apple_connections is not None,
                        "meta_ads_connections": self.meta_connections is not None,
                        "google_analytics_connections": self.analytics_connections is not None,
                        "revenuecat_connections": self.revenuecat_connections is not None,
                        "google_play_sales": self.play_sales is not None,
                        "provider_setups": self.provider_setups is not None,
                        "background_provider_setup": self.provider_setups is not None and self.provider_setups.automation is not None,
                    },
                }
            )

        async def account_overview(request):
            return JSONResponse(
                overview(self.accounts, request.state.account_id, meta_ads=self.meta_connections is not None)
            )

        async def news(request):
            data = await _body(request, NewsInput)
            self.login.contacts.choose_news(request.state.account_id, **data)
            return JSONResponse(self.login.contacts.view(request.state.account_id))

        def link_scope(request):
            return request.headers.get("x-fpmeasure-workspace", ""), request.path_params["product_id"]

        async def link_labels(request):
            return JSONResponse(self.accounts.service.link_labels(*link_scope(request)))

        async def link_label(request):
            data = await _body(request, LinkLabelInput)
            return JSONResponse(self.accounts.service.label_link(
                *link_scope(request), request.path_params["link_id"], **data
            ))

        async def app_store_campaigns(request):
            data = await _body(request, CampaignsFileInput)
            # The first file creates the table, so reading never does.
            return JSONResponse(AppStoreCampaigns(self.accounts.service).save(*link_scope(request), **data))

        async def workspaces(request):
            if request.method in ("GET", "HEAD"):
                return JSONResponse(
                    self.accounts.list_workspaces(request.state.account_id)
                )
            data = await _body(request, WorkspaceInput)
            return JSONResponse(
                self.accounts.create_workspace(request.state.account_id, **data), 201
            )

        async def members(request):
            return JSONResponse(
                self.accounts.members(
                    request.state.account_id, request.path_params["workspace_id"]
                )
            )

        async def member(request):
            args = (
                request.state.account_id,
                request.path_params["workspace_id"],
                request.path_params["member_id"],
            )
            if request.method == "DELETE":
                self.accounts.remove_member(*args)
            else:
                data = await _body(request, MemberInput)
                self.accounts.set_member(*args, **data)
            return JSONResponse({"updated": True})

        async def start_account_link(request):
            await _body(request, Input)
            begun = await self.account_links.start(request.state.account_id)
            return JSONResponse({"url": begun.url, "binding": begun.binding})

        async def complete_account_link(request):
            data = await _body(request, AccountProofInput)
            return JSONResponse(
                await self.account_links.complete(request.state.account_id, **data)
            )

        async def account_link(request):
            args = request.state.account_id, request.path_params["link"]
            if request.method in ("GET", "HEAD"):
                return JSONResponse(self.account_links.view(*args))
            data = await _body(request, ShareInput)
            return JSONResponse(self.account_links.share(*args, **data))

        async def api_keys(request):
            args = (request.state.account_id, request.path_params["workspace_id"])
            if request.method in ("GET", "HEAD"):
                return JSONResponse(self.api_keys.list(*args))
            data = await _body(request, ApiKeyInput)
            return JSONResponse(self.api_keys.create(*args, **data), 201)

        async def api_key(request):
            self.api_keys.revoke(
                request.state.account_id,
                request.path_params["workspace_id"],
                request.path_params["key_id"],
            )
            return JSONResponse({"revoked": True})

        async def logout(request):
            await _body(request, Input)
            token = request.headers["x-fpmeasure-session"]
            if request.url.path.endswith("/logout-all"):
                self.accounts.logout_all(token)
            else:
                self.accounts.logout(token)
            return JSONResponse({"logged_out": True})

        routes = [
            Route(PREFIX + "/login/start", begin, methods=["POST"]),
            Route(PREFIX + "/login/complete", complete, methods=["POST"]),
            Route(PREFIX + "/me", me),
            Route(PREFIX + "/me/news", news, methods=["POST"]),
            Route(PREFIX + "/overview", account_overview),
            Route(PREFIX + "/products/{product_id}/link-labels", link_labels),
            Route(PREFIX + "/products/{product_id}/app-store-campaigns", app_store_campaigns, methods=["POST"]),
            Route(PREFIX + "/products/{product_id}/links/{link_id}/label", link_label, methods=["PUT"]),
            Route(PREFIX + "/workspaces", workspaces, methods=["GET", "POST"]),
            Route(PREFIX + "/account-links/start", start_account_link, methods=["POST"]),
            Route(PREFIX + "/account-links/complete", complete_account_link, methods=["POST"]),
            Route(PREFIX + "/account-links/{link}", account_link, methods=["GET", "POST"]),
            Route(PREFIX + "/workspaces/{workspace_id}/members", members),
            Route(
                PREFIX + "/workspaces/{workspace_id}/members/{member_id}",
                member,
                methods=["PUT", "DELETE"],
            ),
            Route(
                PREFIX + "/workspaces/{workspace_id}/api-keys",
                api_keys,
                methods=["GET", "POST"],
            ),
            Route(
                PREFIX + "/workspaces/{workspace_id}/api-keys/{key_id}",
                api_key,
                methods=["DELETE"],
            ),
            Route(PREFIX + "/logout", logout, methods=["POST"]),
            Route(PREFIX + "/logout-all", logout, methods=["POST"]),
        ]
        if self.oauth is not None:

            async def oauth_start(request):
                data = await _body(request, ConsentInput)
                client = await self.oauth.client_for_request(data["request"])
                return JSONResponse(
                    self.oauth.start_request(
                        data["request"], data["binding"], client=client
                    )
                )

            async def oauth_consent(request):
                data = await _body(request, ConsentInput)
                client = await self.oauth.client_for_request(data["request"])
                return JSONResponse(
                    self.oauth.bind_request(
                        data["request"],
                        data["binding"],
                        request.state.account_id,
                        client=client,
                    )
                )

            async def oauth_approve(request):
                data = await _body(request, ApprovalInput)
                client = await self.oauth.client_for_request(data["request"])
                account_id = request.state.account_id
                workspace_ids = data["workspace_ids"] or [ws for ws in [data["workspace_id"]] if ws]
                url = self.oauth.approve(
                    data["request"],
                    data["binding"],
                    account_id,
                    workspace_ids,
                    data["scopes"],
                    client=client,
                    prepare=lambda db: self.account_links.join(
                        db, account_id, data["account_links"], workspace_ids
                    ),
                )
                return JSONResponse({"url": url})

            async def oauth_deny(request):
                data = await _body(request, ConsentInput)
                client = await self.oauth.client_for_request(data["request"])
                return JSONResponse(
                    {
                        "url": self.oauth.deny(
                            data["request"],
                            data["binding"],
                            request.state.account_id,
                            client=client,
                        )
                    }
                )

            async def oauth_grants(request):
                return JSONResponse(self.oauth.list_grants(request.state.account_id))

            async def oauth_revoke(request):
                await _body(request, Input)
                self.oauth.grants.revoke_grant(
                    request.state.account_id, request.path_params["grant_id"]
                )
                return JSONResponse({"revoked": True})

            async def oauth_add_workspace(request):
                data = await _body(request, GrantWorkspaceInput)
                self.oauth.grants.add_workspace(
                    request.state.account_id,
                    request.path_params["grant_id"],
                    data["workspace_id"],
                )
                return JSONResponse({"added": True})

            async def oauth_remove_workspace(request):
                self.oauth.grants.remove_workspace(
                    request.state.account_id,
                    request.path_params["grant_id"],
                    request.path_params["workspace_id"],
                )
                return JSONResponse({"removed": True})

            routes.extend(
                [
                    Route(PREFIX + "/oauth/start", oauth_start, methods=["POST"]),
                    Route(PREFIX + "/oauth/consent", oauth_consent, methods=["POST"]),
                    Route(PREFIX + "/oauth/approve", oauth_approve, methods=["POST"]),
                    Route(PREFIX + "/oauth/deny", oauth_deny, methods=["POST"]),
                    Route(PREFIX + "/oauth/grants", oauth_grants),
                    Route(
                        PREFIX + "/oauth/grants/{grant_id}/revoke",
                        oauth_revoke,
                        methods=["POST"],
                    ),
                    Route(
                        PREFIX + "/oauth/grants/{grant_id}/workspaces",
                        oauth_add_workspace,
                        methods=["POST"],
                    ),
                    Route(
                        PREFIX + "/oauth/grants/{grant_id}/workspaces/{workspace_id}",
                        oauth_remove_workspace,
                        methods=["DELETE"],
                    ),
                ]
            )
        if self.play_connections is not None:

            async def play_connection(request):
                args = (
                    request.state.account_id,
                    request.headers.get("x-fpmeasure-workspace", ""),
                    request.path_params["product_id"],
                    request.path_params["source_id"],
                )
                if request.method in ("GET", "HEAD"):
                    try:
                        return JSONResponse(self.play_connections.get(*args))
                    except ConnectionNotFound:
                        return JSONResponse(
                            {"error": "Customer source credentials not configured"}, 404
                        )
                if request.method == "DELETE":
                    data = await _body(request, DisconnectPlayInput)
                    return JSONResponse(self.play_connections.disconnect(*args, **data))
                data = await _body(request, PlayConnectionInput)
                if not data.pop("acknowledge_account_wide_access"):
                    raise AccountError(
                        "Confirm read-only account-wide Play report access"
                    )
                result = await to_thread(self.play_connections.connect, *args, **data)
                return JSONResponse(
                    result, 201 if data["expected_revision"] == 0 else 200
                )

            routes.append(
                Route(
                    PREFIX + "/products/{product_id}/play-connections/{source_id}",
                    play_connection,
                    methods=["GET", "PUT", "DELETE"],
                )
            )

        if self.apple_connections is not None:
            routes.extend(AppleConnectionAPI(self.apple_connections).routes(PREFIX))

        if self.meta_connections is not None:
            from fpmeasure.meta_connection_api import MetaConnectionAPI
            routes.extend(MetaConnectionAPI(self.meta_connections, self.meta_login).routes(PREFIX))

        if self.analytics_connections is not None:
            from fpmeasure.analytics_connection_api import AnalyticsConnectionAPI
            routes.extend(AnalyticsConnectionAPI(self.analytics_connections, self.analytics_login).routes(PREFIX))

        if self.revenuecat_connections is not None:
            from fpmeasure.revenuecat_connection_api import RevenueCatConnectionAPI
            routes.extend(RevenueCatConnectionAPI(self.revenuecat_connections).routes(PREFIX))

        if self.play_sales is not None:
            from fpmeasure.play_sales_api import PlaySalesAPI
            routes.extend(PlaySalesAPI(self.play_sales).routes(PREFIX))

        if self.provider_setups is not None:
            routes.extend(ProviderSetupAPI(self.provider_setups).routes(PREFIX))

        # Reuse the REST handlers and service calculations; only the auth
        # boundary differs. No management bearer or duplicate reporting logic.
        routes.extend(
            Route(
                PREFIX + route.path.removeprefix("/v1"),
                route.endpoint,
                methods=route.methods,
            )
            for route in product_routes
        )
        return routes
