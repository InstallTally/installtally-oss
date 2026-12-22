---
title: Your first measurement
description: Set up an app in InstallTally, create a shared campaign link and read aggregate reports without changing your app code.
section: docs
order: 1
---

## Private setup through MCP

InstallTally plugin 0.1.9 uses the existing authorized owner MCP connection and a local private MCP companion. It never opens a browser, customer panel, provider console or login URL. The companion reads only an explicitly selected local reader file and transfers it directly over TLS; raw credentials and plaintext upload capabilities stay outside model context and MCP arguments/results. [Source and workflow](https://github.com/InstallTally/installtally-ai-plugins).

The hosted service supports private MCP setup. Verify your connection exposes `begin_provider_setup`, `prepare_provider_handoff` and `advance_provider_setup`. Missing tools or provider authority are explicit blockers, with no browser fallback. First-time identity/consent, Apple API-key creation, Google managed-reader provisioning and automatic discovery of every Play report bucket are not supplied by this workflow. Existing authorized credentials and a verified Google bucket are prerequisites. Report readers are stored encrypted on the server. With explicit durable owner consent, `set_provider_setup_background` continues pending report discovery and source binding after the client closes, including delayed Apple reports. The owner can read progress in the app or `get_provider_setup.background_setup`. Pending setup and existing source imports have separate pause/disconnect controls; ending an MCP session does not disconnect the store integration. A saved source does not prove an imported report.

The plugin checks its own version against the latest public stable release once per setup/doctor invocation. It offers an update only for a newer release. Offline/unknown checks continue without claiming current; doctor never updates. A one-time update and new session are required to gain the new workflow.



Start with Google sign-in and the official InstallTally plugin, your app's real store identifiers and authorized aggregate acquisition data. The plugin supplies setup skills and MCP tools together. Creating a link alone does not produce installation counts.

## 1. Connect your workspace

MCP-only setup requires an existing account, workspace and authorized owner MCP connection. First-time identity/consent is a separate prerequisite; the agent does not open a login page. Existing operator-provisioned connections can still use a private workspace bearer. Keep legacy credentials in a client secret store; never paste them into chat, commit them or add them to campaign URLs.

The [customer panel](https://app.installtally.com/login) is live: sign in with Google, create a workspace, add apps and connect AI clients with revocable MCP OAuth. Not yet verified: an end-to-end test in Codex and Claude from a new InstallTally account (sign in, consent, revoke). Existing provisioned bearer connections remain available. You can also [explore a sample report](/demo/) and review the [API contract](/docs/api/).

## Let your agent do the setup

Install the official plugin using the [Codex](/docs/codex/) or [Claude](/docs/claude/) commands. Use version 0.1.9 or later and start a new session in the app repository. Reuse the existing authorized workspace connection at `@@MCP_URL@@`. The local companion handles selected private files outside model context. The panel's copyable prompt explicitly loads the skills:

> Load the setup skill from the official InstallTally plugin for this app. Preserve my explicit or previous platform selection; otherwise detect verified store IDs and start both available platforms or the single verified platform. Ask only for conflicting IDs, ambiguous app/workspace matches or missing reliable platform evidence. For selected iOS load setup-app-store-reports; for selected Android load setup-google-play-reports. If a required skill is unavailable, stop that workflow and guide me to install/update it. If a selected store has no saved reader, load prepare-store-access before asking for finished JSON files. Reuse existing configuration, owner authorization and exact reader-transfer approval. Use the official local MCP companion for private reader transfer; never open a browser, panel, provider console or login URL. Report missing authorization as a blocker. Keep aggregate measurement without an SDK, and verify actual report evidence. Do not change active ads or budgets or request private keys in chat.

Claude Code users can run `/installtally:setup`. A direct MCP connection does not install skills. Setup should report which skills were loaded, which actions ran and what is still waiting. The panel's Setup status distinguishes AI authorization, links and report access; a saved credential or queued job is not completed measurement.

The small manual-setup option in the panel lets you register iOS, Android or both yourself. Multiple apps share the same account. An app can be registered without its Apple provider token, then completed through `set_apple_provider_token` or its campaign-setup form. The existing app ID and links are retained; an existing provider token cannot be replaced by this operation.

## 2. Let your agent inspect your app

You can measure multiple apps in the same workspace. Register each app as a separate product with its own store identifiers, campaign links and report sources. Repeat this setup for each app; choose the correct product before importing or reading a report. An account can belong to multiple workspaces when different teams need separate access.

After connecting [Codex](/docs/codex/) or [Claude](/docs/claude/), use this prompt:

> Connect this app to InstallTally in aggregate mode. Inspect the repository for the real Android package and App Store ID. List existing products first and reuse the correct one. Do not add an SDK. Create a test link, verify its destination, then report which data sources and verification steps are still missing. Do not change active ads or budgets.

The agent should call `list_products`, then `create_product` only when the product is absent. `get_integration` explains the supported measurement path.

## 3. Check a test link

Create a link with `test_mode=true`. Check that Android opens the intended Google Play listing with shared campaign tags. For iOS, use the actual Apple provider token and campaign token. Test redirects separately from provider attribution.

No app update is required for default aggregate links. A store visit is not an installation.

## 4. Bring in an aggregate report

Use `import_outcomes` for supported acquisition aggregates and `import_spend` for matching spend. Supply source names and original dates/currencies. Do not upload customer records. The current generic importer expects normalized rows; it does not automatically parse every store CSV.

For provider-specific setup and limits, read the [Google Play](/docs/google-play/), [App Store](/docs/app-store/) or [Meta Ads](/docs/meta-ads/) guide. Their available connection paths differ; check the release status before looking for an automatic import.

## 5. Ask for the evidence

> Show this product's acquisition report for the last complete seven days. Keep sources and currencies separate. Explain missing data and reporting delays. Do not treat missing revenue as zero or allocate product revenue to campaigns.

`get_report` returns the evidence. No incoming data means no measured result; it is not proof of zero installs.

If your new app has no rows yet, use the [missing-acquisition checklist](/guides/why-app-install-data-is-missing/).

See the [guided example from an empty report to imported evidence](/demo/#walkthrough-title). Its [downloadable example JSON](/examples/first-report.json) contains invented inputs and expected API fields, verified against the service. It is not provider data or a live connected account.

The local MCP tool `check_plugin_version` performs the version preflight without shell access. When no Google reader is selected, `list_google_reader_candidates` reads bounded service-account email/disabled metadata in the current or explicitly selected project. A Cloud project name does not identify the Play app; a differently named project can hold a suitable reader. Metadata alone does not prove report permissions or authorize key creation/transfer. No other projects or keys are searched.

Local discovery failures have actionable MCP states. `needs_google_authorization` means the selected local Google identity needs working authorization; reading a saved account/project does not prove live access. `needs_google_iam_permission`, `needs_google_iam_api` and `needs_google_project_selection` distinguish separate prerequisites. A blocker with `request_reader_paths=false` must not become a blanket request for supposedly previously approved files. No browser/login flow starts, no missing reader is invented, and import verification remains NOT RUN until it can actually run.
