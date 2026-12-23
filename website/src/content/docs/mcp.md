---
title: MCP for app measurement
description: Use InstallTally with AI agents to register apps, create campaign links, import aggregate reports and inspect acquisition evidence.
section: docs
order: 2
---

## Private setup through MCP

InstallTally plugin 0.1.9 uses the existing authorized owner MCP connection and a local private MCP companion. It never opens a browser, customer panel, provider console or login URL. The companion reads only an explicitly selected local reader file and transfers it directly over TLS; raw credentials and plaintext upload capabilities stay outside model context and MCP arguments/results. [Source and workflow](https://github.com/InstallTally/installtally-ai-plugins).

The hosted service supports private MCP setup. Verify your connection exposes `begin_provider_setup`, `prepare_provider_handoff` and `advance_provider_setup`. Missing tools or provider authority are explicit blockers, with no browser fallback. First-time identity/consent, Apple API-key creation, Google managed-reader provisioning and automatic discovery of every Play report bucket are not supplied by this workflow. Existing authorized credentials and a verified Google bucket are prerequisites. Report readers are stored encrypted on the server. With explicit durable owner consent, `set_provider_setup_background` continues pending report discovery and source binding after the client closes, including delayed Apple reports. The owner can read progress in the app or `get_provider_setup.background_setup`. Pending setup and existing source imports have separate pause/disconnect controls; ending an MCP session does not disconnect the store integration. A saved source does not prove an imported report.

The plugin checks its own version against the latest public stable release once per setup/doctor invocation. It offers an update only for a newer release. Offline/unknown checks continue without claiming current; doctor never updates. A one-time update and new session are required to gain the new workflow.



InstallTally exposes a Model Context Protocol server over Streamable HTTP at `@@MCP_URL@@`, plus a local stdio bridge. Both use the same product operations and workspace boundary as the REST API.

## Owner-only private setup tools

Remote setup operations require an existing account-backed OAuth workspace owner with write scope. A legacy workspace bearer is insufficient. The service exposes 37 tools. The local companion provides nine additional tools.

| Remote tool | Purpose |
| --- | --- |
| `begin_provider_setup` | Create or resume the selected app/provider setup. |
| `get_provider_setup` | Read safe setup state without keys. |
| `prepare_provider_handoff` | Encrypt one short-lived upload capability to the companion's ephemeral public recipient. |
| `advance_provider_setup` | Discover and bind an Apple Detailed/DAILY source or a Google source for the verified report bucket. |
| `cancel_provider_setup` | Cancel pending setup and delete staged credentials, retaining existing report connections. |

The local companion exposes `prepare_private_transfer`, `complete_private_transfer`, `cancel_private_transfer` and `bootstrap_apple_reports`. It never returns a raw key or plaintext capability. Follow the official provider skills and their [shared private-transfer reference](https://github.com/InstallTally/installtally-ai-plugins/blob/main/skills/setup/references/private-transfer.md). Source binding is not proof of report imports; verify periods, jobs and actual rows.

## Start with your AI assistant

For guided store setup, install the [official InstallTally plugin](https://github.com/InstallTally/installtally-ai-plugins) version 0.1.9 or later. It includes `setup`, `doctor`, `prepare-store-access`, `setup-app-store-reports` and `setup-google-play-reports`. Setup preserves an explicit or previous platform selection; otherwise it detects verified store IDs and starts both available platforms or the single verified platform. It immediately loads the matching provider skills before store actions, asking only for ambiguous app/workspace matches, conflicting IDs or missing reliable evidence. The [customer panel](https://app.installtally.com/login) supplies installation commands, a skill-specific prompt and current setup status. A direct MCP connection provides tools; it does not install skills. If a required skill is unavailable, update/install it rather than silently using generic instructions.

Connect your workspace, then ask your assistant to inspect the evidence before changing anything. No attribution SDK or app update is needed for the default aggregate setup.

| Your assistant | Connection guide |
|---|---|
| Codex | [Connect Codex](/docs/codex/) with the HTTPS MCP endpoint and a private workspace credential. |
| Claude Code | [Connect Claude](/docs/claude/) with the same endpoint and a private workspace credential. |

Once connected, start with this read-only request:

> List my products and their integration status. For the selected app, explain which installation metrics are supported, which reports are missing and how fresh the data is. Use read-only calls, keep aggregate mode and do not add an SDK. Do not change links, ads or budgets.

Expect the assistant to discover your actual products, check `get_integration` and explain the available evidence. An empty workspace or missing report is a valid result; the assistant must not invent installation counts. Keep provider keys out of the conversation. The current workspace credential has management authority even when your request asks only for reads; [review access boundaries](/docs/security/) before connecting.

Ready to register an app or import a real report? Follow the [first-measurement walkthrough](/docs/quickstart/). You can manage multiple apps in a workspace; select the intended product before reading or importing data.

## Several workspaces in one connection

One connection can cover several workspaces. Select them when you connect, or change them later in [AI connections](https://app.installtally.com/connections). Your assistant then sees the apps from all of them, each with the name of its workspace.

Your role counts in each workspace separately. Where you are a viewer, the assistant can only read. If a new app could go to more than one workspace, the assistant has to ask you which one.

### Workspaces from another Google account

If you use InstallTally with more than one Google account, one connection can cover the workspaces of all of them. You can add an account at two moments:

- **While you connect your assistant.** In the InstallTally window that your assistant opens, press **Add another Google account** and pick the account. Its workspaces appear in the same list, and nothing is shared until you press **Allow connection**. The account you are signed in to becomes an owner of the added workspaces you select.
- **Later.** In [AI connections](https://app.installtally.com/connections), press **Add another Google account** and pick the account. You can start from either account. Select the workspaces to share and the AI clients that can use them, then press **Share workspaces**. Both accounts become owners of the workspaces you select.

An account can share only workspaces it owns, and an account that already has a role in a workspace keeps it.

To undo this, open **Access** in each shared workspace and remove the added account. Your own account is marked **You** there.

## Authentication and availability

OAuth discovery is enabled at the canonical API origin. Google sign-in accounts, workspace roles and separate revocation for each MCP client run on the hosted service. Not yet verified: an end-to-end test in Codex and Claude from a new InstallTally account (sign in, consent, revoke). Start with the [preview status in the quickstart](/docs/quickstart/); directory approval and universal client compatibility are not claimed.

Existing provisioned workspace bearers continue to work for MCP and REST. A legacy bearer has workspace management authority; it is separate from an OAuth grant with explicit read/write consent. Account and OAuth operations use the canonical API origin. The older Railway hostname retains legacy bearer access and redirects, but does not accept account or OAuth operations. [Review the security model](/docs/security/).

The local bridge is a developer tool on your computer, not an app attribution SDK. Using it does not add code to your mobile application.

### Private Paperclip connections

The [Paperclip catalog entry](https://github.com/paperclipai/paperclip/pull/26613) is in review. Check the [issuer metadata](@@API_ORIGIN@@/.well-known/oauth-authorization-server) for `registration_endpoint` before using dynamic registration. This option requires `browser.oauth.paperclip_dcr` on the InstallTally server. It is off by default. Paperclip can use public client metadata when its client document is reachable.

For private instances, the browser returns to the exact registered `/api/tools/oauth/callback` address. Use HTTPS except for local loopback HTTP. InstallTally does not fetch this callback. Registration alone gives no workspace access. Confirm the displayed host, workspace and permissions before approving.

Where workspace API keys are enabled for MCP, a [dedicated key](/docs/paperclip/) can list its workspace, products and links and read product details, integration status and reports. A write key also enables `create_link`. The same key has separate [REST permissions](/docs/api/) across all apps in that workspace. Keep it in Paperclip's credential field.

## Available tools

[Download the generated MCP catalog](/contracts/mcp.json) for every tool's exact arguments, defaults, input/output schemas and annotations, plus resource and prompt metadata. It is checked against the service's HTTP `tools/list` response; it contains no workspace credentials.

Each tool has a readable display title. Read tools are marked read-only. Archiving, replacing imported data, changing source state and requesting synchronization that can reset attempts are marked as potentially destructive changes. These hints help your client present actions; your workspace role and granted scope still determine permission. Creating an app or shared link does not authorize changing an ad account or its budget.

| Tool | Purpose |
|---|---|
| `list_workspaces` | List the workspaces this connection can use and where it can change data. |
| `list_products` | Discover products in every connected workspace. |
| `set_apple_provider_token` | Complete a missing iOS provider token later; retains the app and links and cannot replace an existing token. |
| `get_product` | Read one product's configuration. |
| `create_product` | Register store destinations and reporting settings. Aggregate mode is the default. |
| `archive_product` | Stop a product and its links while retaining history. |
| `get_integration` | Read actual capabilities and outstanding verification. |
| `create_link` | Create a shared campaign/ad link; use test mode first. |
| `list_links` | List a product's registered campaign links. |
| `archive_link` | Stop a link without deleting its history. |
| `list_data_sources` | Discover sources configured for this product and connection. |
| `sync_data_source` | Import from a configured source; availability depends on the connection. |
| `import_spend` | Upsert normalized aggregate advertising costs. |
| `import_outcomes` | Upsert normalized aggregate acquisition outcomes. |
| `get_report` | Read evidence, source coverage, currencies and limitations. |
| `get_ios_quality_kit` | Optional Swift source for Apple aggregate measurement. Choose events explicitly. Requires an app release. |
| `get_flutter_sdk` | Optional referral mode only; rejected for aggregate products. |

Creation is idempotent for identical settings. Conflicting names/settings produce errors. Editing destinations and restoring archived objects are not supported by these tools.

## Store-report tools

The hosted service exposes these six report tools for authorized store sources. Confirm their presence with `tools/list`; available tools and source binding do not prove provider access or fresh reports. Raw credentials never belong in a tool call. A verified nonsecret Google report bucket can be passed to `advance_provider_setup`; only the local companion accepts an explicitly selected credential file path.

| Tool | Purpose |
|---|---|
| `list_store_sources` | Discover a product's Google Play report sources, enabled state and automatic-worker observation. |
| `list_store_reports` | List separate monthly country or traffic-source snapshots, their coverage and retrieval times. |
| `get_store_report` | Read one snapshot; keep its revision when requesting subsequent row pages. |
| `list_store_sync_jobs` | Inspect queued work, attempts, errors and prior successful syncs. |
| `request_store_sync` | Queue up to 24 selected months. A configured worker must execute the request. |
| `set_store_source_enabled` | Allow or stop local imports while retaining existing reports. Google permissions are unchanged. |

The last two tools need write access. OAuth deployments additionally check current workspace roles and grant scopes. Read-only grants and viewers cannot trigger either action. The legacy workspace bearer remains a management credential.

Use one `country` or `traffic_source` breakdown at a time. Country and traffic-source views overlap, so adding them doubles the evidence. `store_listing_acquisitions` are associated with the store-listing visit date, not a known installation timestamp. Unknown counts stay null. These snapshots remain separate from generic `get_report` install imports; no spend or revenue is allocated to them.

Indexes accept `limit` and `offset`; row reads additionally accept `revision`, required after the first page. If a correction changes the revision, reload page one. Missing snapshots are unknown, not zero. A sync request returns per-object states: `queued` does not prove that a worker is running, and `unchanged` means no selected job was newly queued. `force=true` explicitly retries terminal jobs or refreshes completed reports; it cannot steal active attempts or reset their retry delay. Repair access errors before forcing a retry.

Check the source's `worker.state` and `last_heartbeat_at` before describing automatic sync as active. `not_configured` means no observed automatic-worker assignment; `stale` means the heartbeat lease expired. `waiting` includes the next planned check in `next_run_at`, but does not prove Google access or fresh reports. Keep these observations separate from individual job outcomes and report retrieval times. The [API reference](/docs/api/) defines every state and safe error code.

Provider credentials never belong in MCP arguments or AI conversations. Use the private local companion and owner-authorized handoff. A newly saved source can wait for its first worker observation; saving a key does not prove Google access. Existing manual owner connection controls remain separate; unsupported lifecycle operations are explicit blockers for the MCP-only workflow.

## Apple report tools

The hosted service exposes these five read-only tools for stored App Store Downloads evidence. Confirm their presence with `tools/list`; tool discovery does not verify a real Apple account or an imported report.

| Tool | Purpose |
|---|---|
| `list_app_store_sources` | List Apple sources, report variant, granularity, privacy and separate worker/discovery observations. |
| `get_app_store_source` | Inspect one source and its scheduling status without credentials. |
| `list_app_store_periods` | List available event periods, processing dates, retrieval times and revisions. |
| `get_app_store_period` | Read one period; preserve its revision for subsequent row pages. |
| `list_app_store_sync_jobs` | Inspect instance attempts, safe error codes and import summaries. |

Use the returned `next_after` for source pagination and `next_before` for period pagination. Job pagination returns a `next_before` object: supply both `before_processing_date` and `before_instance_id` on the next call. All lists default to 100 items, rows to 500, with a maximum of 1,000. Row reads require `revision` when `offset` is nonzero. Reload the first page after a correction.

First-time downloads, redownloads, updates and restores remain separate event types. They are not verified first opens or individually attributed installations. Detailed reports apply privacy noise and thresholds; negative counts remain negative, null counts remain null, and absent rows are unknown. Standard/detailed and daily/weekly/monthly sources overlap. Never sum them or infer revenue, CPI or ROAS from these rows.

Worker heartbeat, discovery success, job success and actual report retrieval are separate evidence. A successfully fetched empty instance may create no new report period. A missing queue is explicitly `not_configured`; it is not a successful synchronization. These tools do not contact Apple, request retries or change credentials. Use the private local MCP companion for reader setup. Existing manual owner controls are separate; never open them as an agent fallback. Never paste an issuer ID, key ID or `.p8` key into an AI conversation or tool call.

## Resources and prompts

The `fpmeasure://onboarding` resource describes the measurement contract. The `connect_product` prompt guides product onboarding. Ask your agent to read the resource before making changes.

## Actions and boundaries

Creating or archiving products/links and importing reports change workspace data. Reading a report does not authorize changing advertising budgets. No InstallTally tool sends individual conversion events to Meta or Google, changes active ads, or grants access to unrelated provider accounts.

Connect using the [Codex guide](/docs/codex/) or [Claude guide](/docs/claude/). Use the [REST reference](/docs/api/) for service operations and payloads.

## Setup and doctor workflows

InstallTally exposes three MCP prompts: `setup`, read-only `doctor`, and the earlier `connect_product` guide. For a new app, `setup` first asks iOS, Android or both, then follows the selected platforms through report API setup. Run it again to resume: reuse the app, matching links and working sources, and supply only missing inputs or permissions. Pending first reports remain pending, not verified measurements. The MCP prompt also accepts an optional `platforms` argument: `ask` (default), `ios`, `android` or `both`. Use `setup` from your app repository to connect measurement, register or reuse an app, and identify missing provider access. Use `doctor` to inspect permissions, platform readiness, report dates and missing data. It does not import reports, trigger synchronization or change settings.

The [open-source InstallTally AI plugin](https://github.com/InstallTally/installtally-ai-plugins) packages the same workflows for Codex and Claude Code. Its Apache-2.0 license covers the plugin and packaging tools. It contains instructions and a public MCP URL; accounts and data stay in the hosted service. The service backend is not included in this repository. You can also [download the plugin ZIP](/downloads/installtally-ai-plugin.zip) for local use. [Privacy approach](/privacy/).

### Install in Codex

```sh
codex plugin marketplace add InstallTally/installtally-ai-plugins
codex plugin add installtally@installtally
```

Start a new task and ask: “Set up InstallTally for this app” or “Run InstallTally doctor.” If your installed Codex does not have the `plugin` command, use the [direct MCP connection](/docs/codex/).

### Install in Claude Code

```sh
claude plugin marketplace add InstallTally/installtally-ai-plugins
claude plugin install installtally@installtally
```

Start a new session and use `/installtally:setup` or `/installtally:doctor`. For the MCP-only workflow, reuse an existing owner authorization; do not start browser OAuth. Review the selected workspace and permissions. Existing manual owner revocation controls remain separate from the MCP-only setup workflow; unsupported lifecycle actions are reported explicitly.

This is InstallTally's own public plugin marketplace. Publication on GitHub does not imply approval or endorsement in the official OpenAI or Anthropic directories. Provider report access and complete hosted client consent/revocation acceptance remain separate checks.
