"""MCP primitives use the same service/authorization boundary as REST."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from mcp.server.transport_security import TransportSecuritySettings
from urllib.parse import urlsplit
from fpmeasure.service import Service
from fpmeasure.public_hosts import host_aliases
from fpmeasure.sdk_bundle import flutter_bundle, ios_quality_kit
from fpmeasure.accounts import PermissionDenied
from fpmeasure.oauth_grants import OAuthGrants, READ, WRITE
from fpmeasure.report_sources import ReportSources
from fpmeasure.apple_report_sources import AppleReportSources
from pydantic import StrictBool, StrictInt

workspace_context: ContextVar[str | None] = ContextVar("workspace", default=None)
key_access: ContextVar[str | None] = ContextVar("workspace_key_access", default=None)


class WorkspaceMCP(FastMCP):
    """Keep panel keys limited to the campaign and reporting tools."""

    @staticmethod
    def _allowed(name):
        access = key_access.get()
        return access is None or name in {
            "list_workspaces", "list_products", "get_product", "get_integration",
            "list_links", "get_report",
        } or (access == "write" and name == "create_link")

    async def list_tools(self):
        return [tool for tool in await super().list_tools() if self._allowed(tool.name)]

    async def call_tool(self, name, arguments):
        if not self._allowed(name):
            raise PermissionDenied("This workspace key does not permit that tool")
        return await super().call_tool(name, arguments)


@dataclass(frozen=True)
class McpAuthorization:
    grants: OAuthGrants = field(repr=False)
    token: str = field(repr=False)

    def workspaces(self, action):
        """Workspaces where this connection may read, or may change data."""
        access = self.grants.load_access(self.token)
        scope = {"read": READ, "write": WRITE}.get(action)
        if access is None or scope is None or scope not in access.scopes:
            raise PermissionDenied("MCP grant or current membership lacks permission")
        return [ws for ws in access.workspaces if action == "read" or ws.writable]

    def workspace(self, action, table=None, record_id=None):
        """The workspace holding one app or store setup, or the first one.

        The caller still looks the record up inside the returned workspace, so an
        ID from outside this connection ends as "not found".
        """
        allowed = self.workspaces(action)
        if table is not None:
            with self.grants.accounts.service.db() as db:
                row = db.execute(
                    {
                        "products": "SELECT workspace FROM products WHERE id=?",
                        "provider_setups": "SELECT workspace FROM provider_setups WHERE id=?",
                    }[table],
                    (record_id,),
                ).fetchone()
            if row and row["workspace"] in {ws.id for ws in allowed}:
                return row["workspace"]
            if row and action == "write" and row["workspace"] in {
                ws.id for ws in self.workspaces("read")
            }:
                raise PermissionDenied(
                    "Your role in this app's workspace does not have permission to change it"
                )
        return allowed[0].id

    def target(self, workspace_id):
        """Where a new app goes. Never guess between several workspaces."""
        allowed = self.workspaces("write")
        if workspace_id is None and len(allowed) == 1:
            return allowed[0].id
        if workspace_id in {ws.id for ws in allowed}:
            return workspace_id
        if workspace_id is not None:
            raise PermissionDenied(
                "This connection does not have permission to add apps to that workspace"
            )
        raise ValueError(
            "This connection covers several workspaces. Ask which one the app belongs "
            "to and pass its workspace_id: "
            + ", ".join(f"{ws.name} ({ws.id})" for ws in allowed)
        )

    def setup_guard(self, action):
        def authorize(db, actor, workspace):
            row, grant = self.grants._token(db, "access", self.token)
            scope = {"read": READ, "write": WRITE}[action]
            if (
                row is None
                or grant["account_id"] != actor
                or self.grants.role_in(grant, workspace) != "owner"
                or scope not in self.grants._effective(grant, row["scopes"])
            ):
                raise PermissionDenied("MCP grant or owner permission changed")
        return authorize


authorization_context: ContextVar[McpAuthorization | None] = ContextVar(
    "mcp_authorization", default=None
)

GUIDE = """InstallTally measures acquisition for independent products.
Automatically detect platforms from verified repository store IDs and the matching
registered app. Preserve the user's explicit or previously selected scope. Otherwise
configure both when both have verified IDs, or the single verified platform. Start
without a platform confirmation when the scope is clear. Ask only for conflicting
IDs, ambiguous app/workspace matches or absent reliable platform evidence.
Load setup-app-store-reports for iOS and setup-google-play-reports for Android
immediately after identifying the scope, before provider actions. Missing skills
block that provider workflow; do not substitute generic instructions.
If a selected store has no saved reader, load prepare-store-access to prepare
approved local files before asking for finished JSON. Reuse existing transfer
approval; obtain separate approval for any new provider key creation.
On a repeat run reuse the registered app; do not restart or duplicate it.
List existing links and store sources before creating or connecting anything.
Reuse matching test links and working report sources; ask only for missing inputs
or permissions. Do not ask for an already-configured pt or upload keys again for
an existing working source. A report connection can be pending or broken rather
than missing: explain its actual state and the required next action.
Start with list_products. It covers every workspace this connection can use and
names the workspace of each app. Create a product only when absent; the slug is
scoped to its workspace. If list_workspaces returns several, ask the owner which
one a new app belongs to. The same store ID in two workspaces is two separate
apps with separate data: ask which one is meant, never merge or add them up.
A missing app may belong to another Google account of the owner: ask before you
create it again. The owner can add that account with Add another Google account at
https://app.installtally.com/connections .
Register the product's real destinations.
Inspect the product repository manifest/build configuration for real store IDs; do not guess app IDs or Apple provider tokens.
An iOS app may be registered without its provider token. Add a verified public pt tag later
with set_apple_provider_token; it cannot replace an existing tag. Never ask for an API key here.
When pt is missing, explain where to get it: App Store Connect > Apps > your app >
Analytics > Acquisition > Campaigns > +, enter a campaign name, copy the generated
link and read the digits after pt=. It is a developer-account tag, not the App Store
ID or the campaign ct. Apple documents link generation, not a public pt lookup API.
If Campaigns/+ is unavailable, continue without pt and explain that Apple needs
analytics data. Reference https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links .
Include private report setup from the start independently of pt. Reuse current
OAuth owner authorization and the official local MCP companion. Do not open a
browser, panel, provider console or login URL. The local companion handles an
explicitly selected reader file outside model context. begin_provider_setup,
prepare_provider_handoff and advance_provider_setup require enabled server
capabilities; never invent them on older deployments. Missing first-time identity,
provider credentials or provider permissions are explicit prerequisites, not a
reason for browser fallback. Apple Admin bootstrap stays local; a Sales and Reports
reader stays separate. When the owner requests unattended integration, explain
encrypted server reader custody and durable background scope once, reusing an
identifiable existing approval. If get_provider_setup exposes background_setup,
enable set_provider_setup_background with the current revision and explicit
acknowledgment. A verified Google bucket is the only provider-specific input.
Waiting tasks resume after private transfer and pending Apple report generation
without another client session. Reuse existing tasks and credential_location=source;
never request another upload for a retained reader. Do not invent this capability
on older servers. Missing provider authority/Admin/bootstrap still needs its own
action. Pausing/cancelling setup does not pause existing source imports; those
have separate controls. Durable store consent survives MCP session expiration or
revocation; current owner membership and reader/lease fencing govern task writes.
A saved reader, shared link or queued job does not prove imported acquisitions.
Default to aggregate mode: shared campaign links and provider aggregate reports.
No SDK, per-click identifier, cross-product identity or account-level purchase join.
Only choose referral mode when the owner explicitly asks for individual attribution;
AI must never enable it to fill a reporting gap. get_integration returns actual
capabilities. get_flutter_sdk is available only for explicitly opted-in referral products.
Create a test-mode link first; never count a synthetic test as production proof.
Android aggregate mode uses Play campaign exports without an app integration.
Referral mode alone requires Play Install Referrer in a released app. iOS uses
App Store campaign aggregates, not per-person deferred matching. Existing Branch partner
invitations and app handoffs must remain until separately migrated.
Use import_spend/import_outcomes for product-scoped aggregates from existing
provider connectors or exported files. Never pass provider secrets to these tools.
Use get_report for evidence, dates, currencies and limitations. Unknown outcomes
are not zero installs. Missing revenue is not zero revenue. Check source_summary
for store dates, store revenue and GA4 first opens on active and archived links.
first_opens_after_play is part of first_opens. Never add either count to Play.
revenue_status covers imported outcomes only. Product revenue and
campaign revenue are separate claims: Apple may supply aggregate campaign sales;
Play UTM acquisition exports do not themselves attribute later purchases.
Never infer an exact campaign ROAS from overall product revenue.
get_report link_results[].economics gives cost per install and return on ad spend per
link and platform, only from matched spend, store installs and campaign revenue;
read cpi_status and roas_status and never fill a null ratio from other numbers.
When a store does not list a link, read link_results[].google_play.missing or
app_store.missing and tell the owner the reason: report_not_there_yet means wait;
report_before_spend means the report may not cover the ads yet; not_named means the
store hid a small campaign or had no installs; no_campaign_report means connecting the
detailed App Store Downloads report. The count is unknown in every case.
Avoid recommendations from stale/incomplete data.
Use list_store_sources for operator-provisioned Google Play report connections.
Enabled candidates support private reader transfer through the official local
MCP companion and an OAuth-owner delegated encrypted handoff. Never direct agents
to a panel or request raw keys in tools/chat. Reuse existing sources; report a
missing capability rather than substituting browser automation.
Its worker observation describes recent execution/heartbeat and the next check,
not provider access or report freshness. stale means no recent heartbeat;
not_configured means this source has no observed automatic worker assignment.
list_store_reports lists distinct monthly breakdowns; get_store_report reads one.
Keep the returned revision for later row pages. Alternative breakdowns overlap.
Store-listing acquisitions use the visit date, not a proven install timestamp.
list_store_sync_jobs shows actual attempt state. request_store_sync only queues;
it does not prove a worker or schedule is running. Never request a source key,
raw credential through remote MCP. A verified nonsecret Google report bucket
may be supplied to advance_provider_setup; never guess or discover it with private console APIs. set_store_source_enabled controls local
sync, not Google account permissions. Re-enabling invalidates old attempts.
Apple candidates expose list_app_store_sources and get_app_store_source, with
separate worker and discovery observations. Read list_app_store_periods then
get_app_store_period, pinning its revision for subsequent row pages. Keep
download types separate: first-time downloads, redownloads, updates and restores
are not first opens or individually attributed installations. Detailed Apple
reports apply privacy noise/thresholds; absent or null counts are not zero.
Standard/detailed and daily/weekly/monthly sources overlap; never sum them.
Processing dates describe corrections, not user events or retrieval freshness.
list_app_store_sync_jobs shows instance attempts; empty successful instances do
not establish a new period or completeness. Use available authorized MCP controls; unsupported connection lifecycle operations
remain explicit blockers. Never open a browser or accept an Apple
issuer/key ID or .p8 key in chat or MCP. These read tools perform no provider I/O.
External account permissions, DNS, app releases and production verification are
explicit outstanding steps, never silently marked complete. Changing ad budgets
or replacing active campaign links is outside these tools.
"""


def _ga4_summary(links, *, archived):
    observed = []
    for row in links:
        android = (row.get("economics") or {}).get("android") or {}
        if bool(row.get("archived")) == archived and android.get("first_opens") is not None:
            observed.append(android)
    if not observed:
        return None
    recent = [item["first_opens_after_play"] for item in observed if item.get("first_opens_after_play") is not None]
    return {
        "through": max(item["first_opens_through"] for item in observed),
        "first_opens": sum(item["first_opens"] for item in observed),
        "first_opens_after_play": sum(recent) if recent else None,
    }


def _source_summary(report):
    """Keep campaign signals separate from whole-app store results."""
    if report["test_mode"]:
        return None
    stores = report.get("store_results") or {}
    play = stores.get("google_play") or {}
    apple = stores.get("app_store") or {}
    links = report["link_results"]
    return {
        "google_play_through": play.get("report_through"),
        "play_campaigns_through": next((row["google_play"]["report_through"] for row in links
                                        if (row.get("google_play") or {}).get("report_through")), None),
        "app_store_through": apple.get("report_through"),
        "ga4_android": _ga4_summary(links, archived=False),
        "ga4_android_archived": _ga4_summary(links, archived=True),
        "app_store_revenue": apple.get("revenue"),
        "google_play_sales": play.get("sales"),
    }


def build_mcp(service: Service, workspace: str | None = None, sources=None, *, public_host_aliases=(), provider_setups=None, private_handoff=None, provider_engine=None):
    if provider_setups is not None and provider_setups.service is not service:
        raise ValueError("Provider setups must use this service")
    store_sources = getattr(service, "store_sources", None) or ReportSources(service)
    apple_sources = getattr(service, "apple_sources", None) or AppleReportSources(service)
    host = urlsplit(service.public_url).hostname
    aliases = host_aliases(public_host_aliases, host)
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[host, host + ":*", "localhost:*", "127.0.0.1:*", *[value for alias in aliases for value in (alias, alias + ":*")]],
        allowed_origins=[
            service.public_url,
            "http://localhost:*",
            "http://127.0.0.1:*",
            *[urlsplit(service.public_url).scheme + "://" + alias for alias in aliases],
        ],
    )
    mcp = WorkspaceMCP(
        "InstallTally",
        instructions=GUIDE,
        transport_security=security,
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
    )

    label_only = getattr(service, "workspace_is_label", False)

    def connection():
        return authorization_context.get() if workspace is None else None

    def key_workspace():
        scope = workspace if workspace is not None else workspace_context.get()
        if not scope:
            raise ValueError("Authenticated workspace required")
        return scope

    def owner(product_id, action="read"):
        """Workspace of one app. The service checks that the app is really there."""
        authorization = connection()
        if authorization is not None:
            return authorization.workspace(action, "products", product_id)
        return key_workspace()

    read = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, openWorldHint=False
    )
    write = ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
    update = ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=True,
        openWorldHint=False,
    )

    def setup_owner(action, setup_id=None, product_id=None):
        authorization = authorization_context.get()
        if workspace is not None or authorization is None:
            raise PermissionDenied("Provider setup requires an OAuth workspace owner")
        access = authorization.grants.load_access(authorization.token)
        required = {"read": READ, "write": WRITE}[action]
        if access is None or required not in access.scopes:
            raise PermissionDenied("MCP grant lacks provider setup permission")
        if provider_setups is None:
            raise ValueError("Automatic provider setup is not enabled on this server")
        scope = (
            authorization.workspace("read", "products", product_id)
            if setup_id is None
            else authorization.workspace("read", "provider_setups", setup_id)
        )
        # The store checks current owner membership in the same transaction as
        # each intent read/write. Bearer workspace strings carry no owner ID.
        return access.subject, scope, authorization.setup_guard(action)

    @mcp.tool(title="Begin store report setup", annotations=write)
    def begin_provider_setup(product_id: str, provider: str) -> dict:
        """Create or resume an owner-only report setup intent for app_store or google_play. Requires OAuth write access. No provider access is provisioned and no upload token or key is returned."""
        actor, scope, guard = setup_owner("write", product_id=product_id)
        return provider_setups.start(actor, scope, product_id, provider, authorization=guard)

    @mcp.tool(title="Read store report setup", annotations=read)
    def get_provider_setup(setup_id: str) -> dict:
        """Read an OAuth owner's current setup state. Stored credentials do not establish provider access or an imported report."""
        actor, scope, guard = setup_owner("read", setup_id)
        return provider_setups.get(actor, scope, setup_id, authorization=guard)

    @mcp.tool(title="Choose a store setup method", annotations=update)
    def select_provider_setup_method(setup_id: str, method: str, expected_revision: StrictInt) -> dict:
        """Choose existing or guided access using the current revision. Read setup_methods first; unavailable assisted setup is rejected. Selection grants no provider/browser permission. Switching invalidates pending uploads but preserves saved readers and imports. Requires OAuth owner write access."""
        actor, scope, guard = setup_owner("write", setup_id)
        return provider_setups.select_method(actor, scope, setup_id, method, expected_revision=expected_revision, authorization=guard)

    @mcp.tool(title="Read the store setup guide", annotations=read)
    def get_provider_setup_guide(setup_id: str) -> dict:
        """Return maintained provider steps, official links, recovery instructions and durable owner acknowledgments. Does not open a browser, expose secrets or verify report access. Requires OAuth owner read access."""
        actor, scope, guard = setup_owner("read", setup_id)
        return provider_setups.guide(actor, scope, setup_id, authorization=guard)

    @mcp.tool(title="Confirm a guided setup step", annotations=write)
    def confirm_provider_setup_step(setup_id: str, step_id: str, expected_revision: StrictInt) -> dict:
        """Record the owner's explicit confirmation of a navigation/configuration step. Never infer confirmation from instructions being shown. Private transfer and report verification steps cannot be self-confirmed. Requires selected guided method, current revision and OAuth owner write access."""
        actor, scope, guard = setup_owner("write", setup_id)
        return provider_setups.acknowledge_step(actor, scope, setup_id, step_id, expected_revision=expected_revision, authorization=guard)

    @mcp.tool(title="Authorize a private local credential transfer", annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False))
    def prepare_provider_handoff(setup_id: str, recipient_id: str,
                                 recipient_public_key: str,
                                 acknowledge_provider_access: StrictBool) -> dict:
        """Authorize one credential upload from the official local MCP companion. Pass only its ephemeral public recipient and ID. Returns an encrypted envelope the companion alone can open. No browser, provider key or plaintext upload capability belongs in MCP. Requires current OAuth owner write access and explicit provider access acknowledgement; expires after five minutes."""
        actor, scope, guard = setup_owner("write", setup_id)
        if private_handoff is None:
            raise ValueError("Private MCP credential transfer is not enabled on this server")
        return private_handoff.prepare(actor, scope, setup_id, recipient_id, recipient_public_key,
            acknowledge_provider_access, authorization=guard,
            access_token=authorization_context.get().token)

    @mcp.tool(title="Resume private store report setup", annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True))
    async def advance_provider_setup(setup_id: str, bucket: str | None = None) -> dict:
        """Discover Apple requests and Detailed/DAILY report IDs and bind the staged reader, or bind a Google reader to its verified nonsecret report bucket. Reuses existing sources without rotating keys or resuming paused sources. No browser or credentials in arguments. Pending reports remain pending; source_connected is not proof of imports. Requires OAuth owner write access."""
        actor, scope, guard = setup_owner("write", setup_id)
        if provider_engine is None:
            raise ValueError("Private MCP provider setup is not enabled on this server")
        return await provider_engine.advance(actor, scope, setup_id, authorization=guard, bucket=bucket)

    @mcp.tool(title="Cancel store report setup", annotations=update)
    def cancel_provider_setup(setup_id: str, expected_revision: StrictInt) -> dict:
        """Cancel a setup intent and delete its staged credentials. Retains the app, links and existing report connections. Requires the current revision and OAuth owner write access."""
        actor, scope, guard = setup_owner("write", setup_id)
        return provider_setups.cancel(actor, scope, setup_id, expected_revision=expected_revision, authorization=guard)

    @mcp.tool(title="Configure server-owned report setup continuation", annotations=update)
    def set_provider_setup_background(
        setup_id: str, enabled: StrictBool, expected_revision: StrictInt,
        acknowledge_background_setup: StrictBool = False, bucket: str | None = None,
    ) -> dict:
        """Authorize or pause server-owned report discovery/binding after the AI session closes. Enabling requires explicit owner consent and the current setup revision; optional Google bucket must be verified. Uses encrypted server-held readers, never an MCP token. Current owner authority and reader revision are rechecked before binding. Does not create provider keys, rotate existing sources or prove imported data. Pausing only stops pending setup, not an already connected source's imports. Requires enabled server support and OAuth owner write access."""
        actor, scope, guard = setup_owner("write", setup_id)
        if provider_setups.automation is None:
            raise ValueError("Server-owned provider setup is not enabled")
        return provider_setups.automation.configure(
            actor, scope, setup_id, enabled=enabled, expected_revision=expected_revision,
            acknowledge_background_setup=acknowledge_background_setup,
            bucket=bucket, authorization=guard,
        )

    @mcp.tool(title="List workspaces", annotations=read)
    def list_workspaces() -> list[dict]:
        """List the workspaces this connection can use and whether it can change data in each. Pass an ID to create_product when there are several. Other tools find the workspace from the app. Null values mean that the key of a local bridge decides: there is one workspace and no ID to pass."""
        authorization = connection()
        if authorization is None:
            scope = key_workspace()
            if label_only:
                return [{"id": None, "name": None, "role": None, "can_change": None}]
            return [{"id": scope, "name": scope, "role": None, "can_change": key_access.get() != "read"}]
        access = authorization.workspaces("read")
        try:
            writable = {ws.id for ws in authorization.workspaces("write")}
        except PermissionDenied:
            writable = set()
        return [
            {"id": ws.id, "name": ws.name, "role": ws.role, "can_change": ws.id in writable}
            for ws in access
        ]

    @mcp.tool(title="List apps", annotations=read)
    def list_products() -> list[dict]:
        """Discover products in every workspace this connection can use. Each one names its workspace. No workspace argument is needed."""
        authorization = connection()
        if authorization is None:
            return service.list_products(key_workspace())
        return [
            product | {"workspace_name": ws.name}
            for ws in authorization.workspaces("read")
            for product in service.list_products(ws.id)
        ]

    @mcp.tool(title="Register an app", annotations=write)
    def create_product(
        slug: str,
        name: str,
        android_package: str | None = None,
        ios_app_id: str | None = None,
        apple_provider_token: str | None = None,
        web_url: str | None = None,
        timezone: str = "UTC",
        currency: str = "USD",
        measurement_mode: str = "aggregate",
        workspace_id: str | None = None,
    ) -> dict:
        """Register any product from its store IDs or approved HTTPS website. Safe to retry identical settings. When list_workspaces returns several workspaces, ask the owner which one the app belongs to and pass its workspace_id."""
        authorization = connection()
        if authorization is not None:
            scope = authorization.target(workspace_id)
        else:
            scope = key_workspace()
            if label_only and workspace_id is not None:
                raise ValueError("The key decides the workspace. Leave workspace_id out")
            if workspace_id not in (None, scope):
                raise PermissionDenied("This key belongs to another workspace")
        return service.create_product(
            scope,
            slug,
            name,
            android_package,
            ios_app_id,
            apple_provider_token,
            web_url,
            timezone,
            currency,
            measurement_mode,
        )

    @mcp.tool(title="Read app settings", annotations=read)
    def get_product(product_id: str) -> dict:
        """Read a product's registered destinations and reporting configuration."""
        return service.get_product(owner(product_id), product_id)

    @mcp.tool(title="Complete iOS campaign setup", annotations=write)
    def set_apple_provider_token(product_id: str, apple_provider_token: str) -> dict:
        """Add a missing public Apple pt tag later. Retains the app and links; cannot replace an existing token. Never guess it or pass an API key."""
        return service.set_apple_provider_token(
            owner(product_id, "write"), product_id, apple_provider_token
        )

    @mcp.tool(title="Archive an app", annotations=update)
    def archive_product(product_id: str) -> dict:
        """Archive an owned product and stop its links. Retains historic records."""
        return service.archive_product(owner(product_id, "write"), product_id)

    @mcp.tool(title="Read app integration guidance", annotations=read)
    def get_integration(product_id: str) -> dict:
        """Read integration capabilities, test evidence and outstanding release steps."""
        status = service.integration_status(owner(product_id), product_id)
        if status.get("measurement_mode") == "aggregate":
            status["instructions"] = (
                "Use shared campaign links and import store aggregates. No attribution SDK or individual install event. Do not claim consent exemption or full anonymity without reviewing link handling and infrastructure logs."
            )
            return status
        status["event_example"] = {
            "product_id": product_id,
            "installation_id": "persisted-random-installation-uuid",
            "platform": "android",
            "referral_token": "fp_click from Play Install Referrer",
        }
        status["instructions"] = (
            "POST JSON to endpoint. After consent, read fp_product/fp_click from Play Install Referrer; persist anonymous installation UUID; retry the same payload. Do not send email, advertising IDs or health data."
        )
        return status

    @mcp.tool(title="Create a campaign link", annotations=write)
    def create_link(
        product_id: str,
        name: str,
        channel: str,
        country: str,
        ad: str,
        test_mode: bool = False,
    ) -> dict:
        """Create a product campaign/ad link. Use test_mode for QA, then a separate live link."""
        return service.create_link(
            owner(product_id, "write"), product_id, name, channel, country, ad, test_mode
        )

    @mcp.tool(title="List campaign links", annotations=read)
    def list_links(product_id: str) -> list[dict]:
        """List campaign links and their Apple campaign tokens for one product."""
        return service.list_links(owner(product_id), product_id)

    @mcp.tool(title="Archive a campaign link", annotations=update)
    def archive_link(product_id: str, link_id: str) -> dict:
        """Stop an owned link without deleting history."""
        return service.archive_link(owner(product_id, "write"), product_id, link_id)

    @mcp.tool(title="Import aggregate ad spend", annotations=update)
    def import_spend(product_id: str, rows: list[dict], source: str = "manual") -> dict:
        """Upsert aggregate cost rows: day, channel, campaign, ad, country, currency, spend, clicks, optional platform (android or ios). Same source/key replaces a row. To get cost per install and return on ad spend for a link in get_report, set campaign to that link's campaign_token or name and set platform."""
        return service.import_spend(owner(product_id, "write"), product_id, rows, source)

    @mcp.tool(title="Import aggregate acquisition outcomes", annotations=update)
    def import_outcomes(product_id: str, rows: list[dict], source: str) -> dict:
        """Upsert provider aggregates: day, channel, campaign, country, platform, installs; optional revenue and currency. Apple and RevenueCat stay separate sources. Revenue counts toward a link's return on ad spend when campaign is the link's campaign_token or name and platform is android or ios; use one revenue source per link and platform."""
        return service.import_outcomes(owner(product_id, "write"), product_id, rows, source)

    @mcp.tool(title="Read app acquisition report", annotations=read)
    def get_report(
        product_id: str,
        since: str | None = None,
        until: str | None = None,
        test_mode: bool = False,
    ) -> dict:
        """Read inclusive dates by source and currency. Check source_summary and incomplete store days. Keep GA4 first opens separate from Play installs. Check store revenue independently of revenue_status and campaign ROAS. Keep ios_postbacks separate by local receipt date and window. Small groups are hidden and unsigned values cannot verify revenue."""
        report = service.report(owner(product_id), product_id, since, until, test_mode)
        return {"source_summary": _source_summary(report), **report}

    @mcp.tool(title="Prepare optional Apple quality measurement", annotations=read)
    def get_ios_quality_kit(product_id: str, events: list[str]) -> dict:
        """Return Swift source and setup for selected events (onboarding, returnDayOne, trial, paid). No app changes. Requires host consent integration, a release and supported Apple attribution. Review network disclosure first."""
        service.get_product(owner(product_id), product_id)
        return ios_quality_kit(events)

    @mcp.tool(title="Download optional referral-mode Flutter SDK", annotations=read)
    def get_flutter_sdk(product_id: str) -> dict:
        """Get complete Flutter/Android plugin source and product-specific initialization. Install into the app repository, test its consent gate and verify through Play before migration."""
        service.get_product(owner(product_id), product_id)
        product = service.get_product(owner(product_id), product_id)
        if product["config"].get("measurement_mode", "aggregate") != "referral":
            raise ValueError(
                "Aggregate mode needs no attribution SDK. Do not enable person-level attribution automatically."
            )
        return flutter_bundle(service.public_url, product_id)

    @mcp.tool(title="List configured data sources", annotations=read)
    def list_data_sources(product_id: str) -> list[dict]:
        """Discover configured product-scoped data sources. Returns no credentials or local paths."""
        if sources is None:
            service.get_product(owner(product_id), product_id)
            return []
        return sources.list_sources(owner(product_id), product_id)

    @mcp.tool(title="Refresh a configured data source", annotations=update)
    def sync_data_source(
        product_id: str, source_id: str, since: str, until: str
    ) -> dict:
        """Refresh stored reports from a configured source in an inclusive ISO date range. Returns actual source coverage, not a claim of real-time data."""
        scope = owner(product_id, "write")
        if sources is None:
            raise ValueError(
                "No data source configured on this connection; use aggregate imports or configure a provider connection first."
            )
        return sources.sync(scope, product_id, source_id, since, until)

    @mcp.tool(title="List Google Play report sources", annotations=read)
    def list_store_sources(product_id: str, limit: StrictInt = 100, offset: StrictInt = 0) -> dict:
        """List provisioned store sources and worker observations without credentials. Heartbeats do not prove report freshness. Empty means no source configured; no schema or network changes."""
        return store_sources.list_sources(owner(product_id), product_id, limit=limit, offset=offset)

    @mcp.tool(title="List Google Play report snapshots", annotations=read)
    def list_store_reports(product_id: str, source_id: str, limit: StrictInt = 100, offset: StrictInt = 0) -> dict:
        """List monthly report provenance and coverage. Country and traffic-source views overlap; never add them together."""
        return store_sources.list_reports(owner(product_id), product_id, source_id, limit=limit, offset=offset)

    @mcp.tool(title="Read a Google Play report", annotations=read)
    def get_store_report(
        product_id: str, source_id: str, month: str, breakdown: str,
        limit: StrictInt = 500, offset: StrictInt = 0, revision: StrictInt | None = None,
    ) -> dict:
        """Read one monthly country or traffic_source acquisition report. Pin revision for later pages; missing counts stay null, visit dates are not install timestamps."""
        return store_sources.get_report(owner(product_id), product_id, source_id, month, breakdown,
                                        limit=limit, offset=offset, revision=revision)

    @mcp.tool(title="List Google Play sync attempts", annotations=read)
    def list_store_sync_jobs(product_id: str, source_id: str, limit: StrictInt = 100, offset: StrictInt = 0) -> dict:
        """Read actual object attempts, errors and prior success. Queued/scheduled work is not proof of report freshness."""
        return store_sources.list_jobs(owner(product_id), product_id, source_id, limit=limit, offset=offset)

    @mcp.tool(title="Queue Google Play report synchronization", annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
    ))
    def request_store_sync(
        product_id: str, source_id: str, months: list[str],
        breakdowns: list[str] | None = None, force: StrictBool = False,
    ) -> dict:
        """Queue selected months for a provisioned source; a configured worker must execute them. Force retries terminal jobs and refreshes successes, never steals active leases."""
        return store_sources.request_sync(owner(product_id, "write"), product_id, source_id, months, breakdowns, force)

    @mcp.tool(title="Change Google Play source sync state", annotations=update)
    def set_store_source_enabled(product_id: str, source_id: str, enabled: StrictBool) -> dict:
        """Enable or disable an existing local source binding. Disabling blocks pending commits but retains reports; this does not revoke Google permissions."""
        return store_sources.set_enabled(owner(product_id, "write"), product_id, source_id, enabled)

    @mcp.tool(title="List App Store report sources", annotations=read)
    def list_app_store_sources(product_id: str, limit: StrictInt = 100, after: str | None = None) -> dict:
        """List Apple sources with privacy, variant/granularity and separate worker/discovery status. No keys, network requests or storage initialization. Empty is not zero downloads."""
        return apple_sources.list_sources(owner(product_id), product_id, limit=limit, after=after)

    @mcp.tool(title="Read App Store source status", annotations=read)
    def get_app_store_source(product_id: str, source_id: str) -> dict:
        """Read one Apple source and worker/discovery observations. Heartbeat or successful discovery does not prove fresh or complete download data."""
        return apple_sources.get_source(owner(product_id), product_id, source_id)

    @mcp.tool(title="List App Store report periods", annotations=read)
    def list_app_store_periods(product_id: str, source_id: str, limit: StrictInt = 100, before: str | None = None) -> dict:
        """List stored Apple period bounds, processing dates and revisions, newest first. Standard/detailed and daily/weekly/monthly sources overlap; never add their totals."""
        return apple_sources.list_periods(owner(product_id), product_id, source_id, limit=limit, before=before)

    @mcp.tool(title="Read App Store download-event period", annotations=read)
    def get_app_store_period(product_id: str, source_id: str, period_start: str, limit: StrictInt = 500, offset: StrictInt = 0, revision: StrictInt | None = None) -> dict:
        """Read Apple download-event rows for an ISO period start. Pin revision after page one. First-time downloads, redownloads, updates and restores remain distinct; null/absent/noised counts are not exact installs or first opens."""
        return apple_sources.get_period(owner(product_id), product_id, source_id, period_start, limit=limit, offset=offset, revision=revision)

    @mcp.tool(title="List App Store sync attempts", annotations=read)
    def list_app_store_sync_jobs(product_id: str, source_id: str, limit: StrictInt = 100, before_processing_date: str | None = None, before_instance_id: str | None = None) -> dict:
        """Read actual Apple instance attempts and safe errors; both returned cursor fields are required for later pages. A successful empty instance does not prove a report period or zero downloads. No retry or provider mutation."""
        return apple_sources.list_jobs(owner(product_id), product_id, source_id, limit=limit, before_processing_date=before_processing_date, before_instance_id=before_instance_id)

    @mcp.resource("fpmeasure://onboarding")
    def onboarding_guide() -> str:
        return GUIDE

    @mcp.prompt()
    def connect_product(product_name: str) -> str:
        """Guide an agent through configuring a new product and verifying evidence."""
        return f"Connect {product_name} to fpmeasure.\n{GUIDE}"

    @mcp.prompt()
    def setup(product_name: str = "this app", platforms: str = "auto") -> str:
        """Set up app measurement from its repository, keeping missing evidence visible."""
        if platforms not in {"auto", "ask", "ios", "android", "both"}:
            raise ValueError("Select auto, ios, android or both (ask is a legacy auto alias)")
        selection = (
            "Automatically detect the platform scope from verified repository store "
            "IDs and the matching registered app. Preserve explicit or previously "
            "selected scope; otherwise use both verified platforms or the single "
            "verified platform. Continue without a platform question when clear. "
            if platforms in {"auto", "ask"}
            else f"Selected platforms: {platforms}. Configure only this selected "
            "scope; preserve any other existing platform configuration. "
        )
        return (
            selection
            + f"Set up {product_name} in InstallTally using this repository. "
            "Read real store identifiers; list_products first and reuse the matching app. "
            "Use create_product only when absent. Configure iOS and Android together "
            "when they belong to the same app. A missing Apple provider token can "
            "be completed later with set_apple_provider_token. Never guess that tag. "
            "Read list_links and existing store sources first. Reuse matching links and "
            "working sources; ask only for missing inputs or permissions. Create "
            "only absent test links for ready destinations and known campaign tags. "
            "Complete the selected platforms through private report API setup and actual "
            "source/job/report checks. A pending first report remains explicitly "
            "partial; resume from that step on the next run. Finish with read-only "
            "doctor checks and list remaining provider permissions. "
            "Use the official local MCP companion for private provider credentials; "
            "do not ask for keys in chat or open a browser.\n"
            + GUIDE
        )

    @mcp.prompt()
    def doctor(product_id: str = "") -> str:
        """Read-only connection, app configuration and acquisition-evidence diagnostics."""
        return (
            f"Run a read-only InstallTally diagnosis for {product_id or 'the selected app'}. "
            "Use list_products to establish the selected workspace/app; do not guess "
            "between ambiguous matches. Read get_product, get_integration, list_links "
            "and get_report for an explicit UTC date range. Inspect available store "
            "source, period and job-status read tools when applicable. "
            "Do not authenticate, register, update, archive, import, sync, retry jobs, "
            "rotate keys or change ads/budgets. A health200 is not authenticated access. "
            "Distinguish app registration, campaign readiness, report permissions "
            "and actual data freshness. A missing Apple token blocks iOS campaign "
            "redirects, not app registration or aggregate imports. Unknown revenue "
            "and missing acquisitions stay unknown, never zero. Waiting/queued jobs "
            "do not prove provider access or report coverage. Return PASS, FAIL or "
            "NOT RUN for each check, with source/date evidence and a concrete next "
            "step. Never include credentials or claim an unverified installation."
        )

    return mcp
