---
name: setup-apple-assisted
description: Help configure Apple report access in the customer's browser after they choose assisted InstallTally setup. Reuse existing access, prepare the minimum reader role, and hand off credentials privately. Pilot workflow; not certified unattended key provisioning.
---

# Assisted Apple report setup

## Availability and choice

This is a pilot procedure, not a released automatic provisioning capability. Do not mark the server's `assisted` method available or bypass its capability gate because this skill exists. An owner can explicitly request a supervised pilot; record that choice separately from server setup status. Existing and guided setup remain browser-free for the agent.

When access is missing, ask the customer which available method they want and wait for the answer. Explain all three paths: agent-assisted setup (with its actual availability), private selection of existing access, or step-by-step guidance. If the customer says they have no key, do not ask for a nonexistent path or auto-select guided mode. Reuse an explicit choice; do not ask on every resume. Do not offer an unavailable method as executable. A future customer must make their own choice; a previous customer's approval is not reusable authority.

## Before creating anything

1. Identify the selected InstallTally workspace/product and actual iOS App Store ID. Read existing sources, setup state, reader availability and report requests through the owner MCP. Do not duplicate a working source, report request or saved reader. Public `pt` is unrelated to reader access.
2. Verify the official local companion and remote owner tools are available for [private transfer](../setup/references/private-transfer.md). A configured connection is not a loaded tool. If missing, finish safe read-only discovery but stop before creating a key. Tell the customer exactly which tool is unavailable; do not extract client OAuth tokens or upload through a substitute script.
3. Verify the browser can download directly to an owner-private location outside the repository and the companion can accept that exact selected download without exposing its contents. Do not assume Downloads is private or that a missing download broker exists. If private custody is unavailable, report `private_download_unavailable` before key generation. Offer an explicitly selected private file handoff or guided mode, not a hidden fallback.

## Operate the selected Apple account

Use the environment's supported browser control, with fresh page observations before decisions. Start at https://appstoreconnect.apple.com/ rather than a remembered app URL. The customer handles sign-in, passwords and 2FA privately; do not collect them in chat or capture them. Continue after the customer confirms sign-in. Verify the selected team and exact app ID in the live UI; account display names alone are insufficient. A missing app may indicate the wrong team, not a reason to create another app.

Navigate **Users and Access → Integrations → App Store Connect API → Team Keys**. Verify current landmarks against [Apple's instructions](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/) and the actual page; labels may vary by locale. Do not use hard-coded coordinates or inferred hidden endpoints.

- API access absent: the Account Holder must request it. Present any actual terms at action time using the environment's confirmation requirements. Save a waiting state if Apple approval is pending.
- Existing suitable reader: reuse only when the owner has selected it and private custody is available. Apple permits a private key download only once; a previously downloaded key is not recoverable from the console.
- New reader: prepare a descriptive InstallTally key label and **Sales and Reports**, not Admin or Finance. Explain that team keys cover the team's apps. Before the final Generate action, show the actual Apple team, selected app, role and InstallTally destination; follow the browser's action-time access confirmation policy. General assisted-mode selection does not replace that required confirmation.
- Download the new p8 directly through the verified private path. Record only public team/issuer/key IDs, chosen role, consent and completion status. Do not open the p8, print it, copy it into chat, browser text fields or MCP arguments, or store it in the repository.
- A timeout after Generate or download is an unknown outcome. Read the key list and download state before any retry. Never create a second key or revoke another key merely to recover the workflow.

## Private custody and report bootstrap

Use `prepare_apple_reader` for the approved p8 and public IDs, or the supported native reader-selection tool. Role provenance comes from the observed console selection, not from inspecting the p8. Continue through recipient-encrypted `prepare_provider_handoff` and `complete_private_transfer`. Reuse exact transfer approval; do not ask again unless recipient, team, key or scope changes. The permanent reader is stored encrypted on the selected InstallTally server for background report access.

Check report discovery before requesting Admin authority. Apple requires Admin for the initial analytics report request; the permanent Sales and Reports reader cannot create it. Use the existing local `bootstrap_apple_reports` with `approve_create=false` to inspect with an owner-selected Admin credential. Creating one ONGOING request requires approval for the exact app. Never upload an Admin key as the permanent reader. If no local Admin credential exists, report that separate bootstrap prerequisite; do not quietly create a broad key or invent an equivalent console action. See [Apple's report roles](https://developer.apple.com/documentation/appstoreconnectapi/downloading-analytics-reports).

Return to [setup-app-store-reports](../setup-app-store-reports/SKILL.md) for background discovery, source binding and actual imports. Reader creation, saved credentials, provider access, available report definitions and imported rows are separate checkpoints. Report generation may be delayed; show the last attempt and real next action, not an installation count of zero. Verify a later scheduled import before claiming unattended measurement.

## Resume evidence

Retain nonsecret evidence in the authorized setup record or an operator-local verification note: selected method, workspace/product, verified Apple team/app, public key metadata, completed actions, current blocker and next action. Never record credentials, cookies or signed tokens. Distinguish a user-confirmed step from a verified API/UI result. Resuming must reuse completed work and approvals, not repeat key creation.

For pilot validation, report PASS/FAIL/NOT RUN separately for account selection, private download, private transfer, bootstrap, first import and later scheduled import. Until all required steps are exercised, describe this as an assisted setup pilot, not a verified automatic integration.
