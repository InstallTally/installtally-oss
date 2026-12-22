---
title: Connect App Store download reports without an SDK
description: Prepare read-only Apple report access, connect a private App Store key, and check download evidence, privacy limits and import status in InstallTally.
section: docs
order: 8
---

## Private setup through MCP

InstallTally plugin 0.1.9 uses the existing authorized owner MCP connection and a local private MCP companion. It never opens a browser, customer panel, provider console or login URL. The companion reads only an explicitly selected local reader file and transfers it directly over TLS; raw credentials and plaintext upload capabilities stay outside model context and MCP arguments/results. [Source and workflow](https://github.com/InstallTally/installtally-ai-plugins).

The hosted service supports private MCP setup. Verify your connection exposes `begin_provider_setup`, `prepare_provider_handoff` and `advance_provider_setup`. Missing tools or provider authority are explicit blockers, with no browser fallback. First-time identity/consent, Apple API-key creation, Google managed-reader provisioning and automatic discovery of every Play report bucket are not supplied by this workflow. Existing authorized credentials and a verified Google bucket are prerequisites. Report readers are stored encrypted on the server. With explicit durable owner consent, `set_provider_setup_background` continues pending report discovery and source binding after the client closes, including delayed Apple reports. The owner can read progress in the app or `get_provider_setup.background_setup`. Pending setup and existing source imports have separate pause/disconnect controls; ending an MCP session does not disconnect the store integration. A saved source does not prove an imported report.

The plugin checks its own version against the latest public stable release once per setup/doctor invocation. It offers an update only for a newer release. Offline/unknown checks continue without claiming current; doctor never updates. A one-time update and new session are required to gain the new workflow.



**Available:** App Store connections, daily imports and report views run on the hosted service. For one live app, imports started on 29 November 2026. Follow this guide to connect your app's reports in the customer panel or through your AI assistant. Manual aggregate imports remain available as an alternative.

InstallTally reads App Store Downloads reports without adding an attribution SDK or requiring an app release. The service is [completely free](/pricing/). Reviewed November 3, 2026.

## What access do I need?

You need a workspace owner role in InstallTally, a product registered with the correct numeric App Store ID, and approved access to the app's Analytics Reports. An App Store ID is different from an iOS bundle ID.

Have an App Store Connect administrator enable report generation for the intended app. An active `ONGOING` request supports recurring reports. Apple separates the Admin authority needed to request reports from the Sales and Reports role recommended for a third-party report reader. The local MCP companion can reuse or create the initial ONGOING request only with explicitly approved local Admin authority; the permanent report reader remains separate. [Apple's report workflow](https://developer.apple.com/documentation/appstoreconnectapi/downloading-analytics-reports), [roles for Analytics Reports](https://developer.apple.com/documentation/analytics-reports).

Use an approved team API key with Sales and Reports access. Its Apple permissions may cover other apps; selecting one app in InstallTally does not narrow Apple's underlying permission. Keep the issuer ID, key ID and downloaded `.p8` private key together. Keep keys out of AI chats, MCP arguments, campaign links and app code.

## Optional manual owner controls

The steps below describe the existing owner forms. MCP setup does not open these forms or fall back to them; it follows the private workflow above.

### Connect through the owner form

1. Open the intended iOS product and choose **Connect App Store**. Verify the App Store ID displayed above the form.
2. Choose a stable source name. Use separate names for different report variants or time granularities.
3. Enter the **Issuer ID** and **Key ID**, select the **Private key (.p8)** file and review the team-key permission acknowledgment.
4. Choose **Find report requests**. Select the existing active request for this app. A stopped request requires action by your Apple administrator.
5. Choose **Find download reports**. Select the supported App Store Downloads report, including its standard or detailed variant.
6. Select the time granularity and choose **Save connection**. Standard supports daily reporting; detailed supports daily, weekly or monthly reporting.

Discovery uses the supplied key for that read without saving it. The key is encrypted when the connection is saved; deployment encryption keys are held separately from the report database. The running service can decrypt the key to fetch authorized reports. The saved key is never displayed. Without the optional form enhancement, choose the file again after a discovery step because browsers do not retain file inputs across page loads.

The source keeps its original app, request, report, variant and granularity. To change that selection, create another source rather than relabeling existing history.

## Does a saved key mean reports are ready?

No. Saving confirms local key validation and storage, not Apple permission, a successful import or a complete reporting period. Check the connection state, worker observation, discovery result, instance attempts and actual report periods separately.

After an initial ongoing request, Apple says report generation can take approximately 24–48 hours. This is not a guarantee for a particular app, report or campaign. An empty list can mean reporting is still being prepared. [Apple's Analytics Reports overview](https://developer.apple.com/help/app-store-connect-analytics/overview/analytics-reports-api).

Open **Apple download reports** from the product page. Choose the source and period; inspect the event period, processing date, retrieval time and revision. A later processing date can correct an earlier period. Missing periods remain unknown, not zero. [Troubleshoot missing acquisition data](/guides/why-app-install-data-is-missing/).

## What do the download counts mean?

First-time downloads, redownloads, manual/automatic updates and restores are separate event types. These are Apple's download events, not verified first opens. The detailed variant adds campaign dimensions, with privacy thresholds and statistical noise. Keep null and negative reported counts intact. [Apple's Downloads definition](https://developer.apple.com/documentation/analytics-reports/app-download), [privacy protections](https://developer.apple.com/documentation/analytics-reports/privacy).

The totals on your app's page in InstallTally come from Apple's Standard report, which covers the whole app. If you connected the Detailed daily report, InstallTally imports Standard too, with no extra setup. If a day has only Detailed data, the total says "at least", because that report leaves out small groups. Campaign results always come from Detailed, since Standard lists no campaigns.

Apple leaves small campaigns out of the download reports, sometimes for weeks. InstallTally therefore also imports App Store Discovery and Engagement Detailed, which can name a campaign earlier. Until downloads are listed, the campaign shows how many times its App Store page was opened, as a minimum. A page view is not a download, so no cost per install is calculated from it. If Apple names no page views either, the number stays unknown.

A bigger campaign needs no extra step: Apple can name it in the daily report, and its downloads then appear the next day or a little later. Apple sets its limit per row, not per campaign: a row needs at least five users, for example on one iOS version in one country. Smaller rows are left out, and Apple changes the others slightly to protect privacy. Read the count as an approximate minimum and the cost per install as an approximate maximum. [Privacy in Analytics Reports](https://developer.apple.com/documentation/analytics-reports/privacy).

### Add the downloads that Apple leaves out

The Campaigns page in App Store Connect shows each campaign with at least five first-time downloads, including those missing from the reports. You can add that table to InstallTally yourself:

1. In App Store Connect, open your app, then **Analytics**, **Acquisition** and **Campaigns**.
2. Choose dates that start before your first ad. Remove all filters, including **App Download Date**.
3. Download the table as a CSV file.
4. In InstallTally, choose **Add downloads from App Store Connect** below your campaign results and add the file. Workspace viewers cannot add files.

InstallTally divides the ad spend inside the file's dates by Apple's total downloads for the same dates. That total includes redownloads. Each campaign keeps its own number, also when several run in one country. A campaign that shows a dash in App Store Connect stays unknown. To refresh the numbers, add a newer file. Files are never added together. Apple has no API for this table, so this step stays manual.

Standard/detailed reports and daily/weekly/monthly periods overlap. Do not add them together, infer suppressed users, or derive revenue and exact ROAS from download counts. [Read the campaign measurement guide](/guides/app-store-campaign-measurement/).

Use the native report views for these rows. The generic `installs` importer requires nonnegative integers and cannot represent every detailed-report state. Do not coerce a missing, noised or negative download count into a fabricated installation value.

## How do I turn off, replace or disconnect access?

Use **Turn off imports** to stop imports and keep the saved key and reports. **Turn on imports** requires a usable saved key. Neither action changes Apple's permissions.

**Replace key** keeps the existing source selection. A connection that is turned off stays off. Reload if another owner changed the connection version. Verify the replacement against Apple before revoking an old key that is still needed elsewhere.

**Disconnect source** disables imports and removes the active encrypted key from InstallTally. Historical reports remain available. It does not revoke the Apple key or erase retained backups. Revoke an unneeded key separately in App Store Connect. A reconnected source stays turned off until you turn imports on.

## Can Codex or Claude read these reports?

On a supporting deployment, [MCP tools](/docs/mcp/) list sources and periods, read versioned rows and inspect instance attempts. For example, use `list_app_store_sources`, `list_app_store_periods` and `get_app_store_period`. Agents use the private local MCP transfer and receive evidence without key material. Manual owner controls are separate from this workflow. Reading reports grants no permission to change Apple settings, active ads or budgets.

## Find the public campaign token later

Register your app with its App Store ID first. The provider token is optional until you need iOS campaign links. Connect the report API during initial setup even if `pt` is missing: the two tasks are independent.

1. Open **App Store Connect → Apps → your app → Analytics → Acquisition → Campaigns**.
2. Click **+**, enter a campaign name and copy the generated campaign link.
3. Copy the digits after `pt=`. For example, `?pt=123456&ct=example&mt=8` has provider token `123456`; this is an illustration, not your token.

`pt` identifies your developer account and stays the same across its campaigns; `ct` identifies a particular campaign. Apple's documented public API has no provider-token lookup, so obtain it once from a generated link. If Campaigns or **+** is missing, Apple needs analytics data first; complete app registration and report setup, then return to this step. The app’s campaign-setup form links to [Apple’s current instructions](https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links). You can also ask your agent to call `set_apple_provider_token`. This public tag is separate from the private report API key.

## Prepare missing reader files

If no reader is saved, the report skill automatically loads `prepare-store-access`. Its local MCP tools package an approved Apple Sales and Reports p8 into private JSON or create a key for an explicitly approved existing Google service account through an already-authorized local gcloud account. The model receives only a path and preparation status; prepared files stay outside version control. Existing approval for the same reader, scope and destination is reused. A new persistent Google key needs specific approval. These helpers do not create Apple keys, grant IAM/Play report permissions or discover an unknown report bucket. They have synthetic file/subprocess coverage; real provider provisioning remains unverified.

<!-- BEGIN CANONICAL STORE GUIDE -->

## Get your own report reader

The permanent Sales and Reports reader can access team-wide reports. A separate local Admin key may be needed once to request reports.

Guide revision: 2026-11-05.1. Official documentation reviewed 2026-11-05; an authenticated console walkthrough has not yet been verified.

These instructions are for actions you perform in your own provider console. The AI does not open it in the existing/guided workflow. Availability of private selection and saved guide progress depends on the installed plugin and server capabilities.

### Confirm your Apple team

Open App Store Connect. Select the intended team and confirm that Apps contains your registered App Store ID.

**Expected output:** The team containing this app.

**If you get stuck:** If the app is absent, switch teams or ask its Account Holder for access.

[Official instructions](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/).

### Enable API access

Open Users and Access → Integrations → App Store Connect API. If access is unavailable, the Account Holder requests it.

**Expected output:** API access enabled for the intended team.

**If you get stuck:** Only the owner accepts terms. Save progress while Apple reviews access.

[Official instructions](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/).

### Create a report reader

Under Team Keys, use Generate API Key or the + control. Name it InstallTally reports and choose Sales and Reports.

**Expected output:** A report key with public Issuer ID and Key ID.

**If you get stuck:** If you cannot generate keys, ask the Account Holder or Admin. Do not use Admin for the permanent reader.

[Official instructions](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/).

### Select your downloaded key

Download the .p8 once. Select it using InstallTally’s private file input; enter its public Issuer ID and Key ID in the corresponding fields. Never paste key contents into chat.

**Expected output:** A private credential receipt; this alone does not verify reports.

**If you get stuck:** An already-downloaded lost private key cannot be downloaded again. Ask the account administrator for a replacement; keep existing keys intact.

[Official instructions](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/).

### Enable report generation if needed

Let InstallTally check for an existing ONGOING analytics report request. If absent, use the official local bootstrap helper with separately approved Admin authority. The Admin key stays local.

**Expected output:** An existing or newly authorized analytics request.

**If you get stuck:** Without Admin authority, ask your administrator to enable reports for this app. Keep the valid Sales and Reports reader.

[Official instructions](https://developer.apple.com/documentation/appstoreconnectapi/downloading-analytics-reports).

### Check actual reports

Resume setup to discover and bind App Store Downloads, Detailed / DAILY when available. Check source status and actual imported rows, then a later scheduled import. The public campaign pt tag is separate.

**Expected output:** Distinct evidence for access, available data and scheduled imports.

**If you get stuck:** Initial report generation may take 1–2 days. Waiting or privacy-limited rows are not measured zero installs.

[Official instructions](https://developer.apple.com/documentation/appstoreconnectapi/downloading-analytics-reports).

Marking a step done records your confirmation only. A saved reader, verified provider access, imported rows and a later scheduled import remain separate checks.

<!-- END CANONICAL STORE GUIDE -->
