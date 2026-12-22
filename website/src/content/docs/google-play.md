---
title: Connect Google Play acquisition reports without an SDK
description: Set up a private Google Play report connection, understand account-wide permissions, and check acquisition data, worker status and credential revocation.
section: docs
order: 7
---

## Private setup through MCP

InstallTally plugin 0.1.9 uses the existing authorized owner MCP connection and a local private MCP companion. It never opens a browser, customer panel, provider console or login URL. The companion reads only an explicitly selected local reader file and transfers it directly over TLS; raw credentials and plaintext upload capabilities stay outside model context and MCP arguments/results. [Source and workflow](https://github.com/InstallTally/installtally-ai-plugins).

The hosted service supports private MCP setup. Verify your connection exposes `begin_provider_setup`, `prepare_provider_handoff` and `advance_provider_setup`. Missing tools or provider authority are explicit blockers, with no browser fallback. First-time identity/consent, Apple API-key creation, Google managed-reader provisioning and automatic discovery of every Play report bucket are not supplied by this workflow. Existing authorized credentials and a verified Google bucket are prerequisites. Report readers are stored encrypted on the server. With explicit durable owner consent, `set_provider_setup_background` continues pending report discovery and source binding after the client closes, including delayed Apple reports. The owner can read progress in the app or `get_provider_setup.background_setup`. Pending setup and existing source imports have separate pause/disconnect controls; ending an MCP session does not disconnect the store integration. A saved source does not prove an imported report.

The plugin checks its own version against the latest public stable release once per setup/doctor invocation. It offers an update only for a newer release. Offline/unknown checks continue without claiming current; doctor never updates. A one-time update and new session are required to gain the new workflow.



**Available:** Google Play connections, daily imports and report views run on the hosted service. For one live app, they have imported real reports daily since early November 2026. Connect your app's reports in the customer panel or through your AI assistant. Manual aggregate imports remain available as an alternative.

InstallTally uses aggregate store-listing acquisition reports. No app SDK or new app release is needed. InstallTally is [completely free](/pricing/).

## See an early count

A day's installs reach these reports [3 to 7 days later](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en). If your app already uses Google Analytics, an [optional connection](/docs/google-analytics/) shows first opens per campaign link sooner, usually the next day. Google Play's number replaces them when it arrives.

## Before connecting

You need a workspace owner role in InstallTally, a product with the correct Android package, and permission to grant report access in your Google Play developer account.

The current connector uses a dedicated Google service account. Google's bulk-report permission applies across the developer account, including its other apps. InstallTally restricts fetching to the selected package's supported acquisition reports; that restriction does not change Google's permission scope. Publishing permissions are unnecessary. Financial ones are needed only if you [show sales](/docs/google-play-sales/). [Google's permission definitions](https://support.google.com/googleplay/android-developer/answer/9844686?hl=en)

Google recommends alternatives to user-managed keys when suitable options exist. This connector currently requires an approved dedicated key; end-user Google OAuth is not implemented. If your organization prohibits keys, use an approved aggregate-import workflow. [Google's service-account key guidance](https://docs.cloud.google.com/iam/docs/best-practices-for-managing-service-account-keys)

## Connect your report source

1. Create a dedicated service account and obtain its JSON key using your approved Google Cloud process.
2. Invite its email in Play Console and grant account-wide read-only bulk-report access.
3. Find the report bucket in Play Console's monthly export area. Copy the bucket name, without the `gs://` prefix or an object path. [Google's report setup instructions](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en)
4. Open your Android product in InstallTally and choose **Connect Google Play**.
5. Give the source a stable identifier, enter the bucket, select the JSON file, and choose recent months and breakdowns. The window includes the current UTC month; country and traffic-source views remain separate.
6. Review the account-wide permission acknowledgment and save.

Upload the key only through the private form. Keep credentials out of AI chats, MCP calls, campaign links and app code. The service encrypts saved keys and keeps encryption keys separately from its report database. The running service can decrypt a key to fetch an authorized report.

## Confirm the first import

**Credentials saved** confirms local validation and storage. Google access is checked when a report is fetched. Saving a key does not prove permission, report availability or fresh data.

Open **View reports, attempts and worker status**. Check three separate observations:

- **Automatic worker:** its most recent heartbeat and next planned check. A new source may be waiting for its first worker observation.
- **Sync jobs:** the selected month/breakdown, attempts and any provider error. Permission failures require access repair and explicit retry.
- **Report:** the acquisition metric, visit dates, retrieval time, revision and reported rows. Missing data stays unknown; it does not become zero.

A running worker does not guarantee new Google data. A successful country report does not establish traffic-source coverage. [Read the metric definitions and limitations](/guides/google-play-install-clicks-vs-acquisitions/).

If the result is empty or stale, follow the [missing-acquisition checklist](/guides/why-app-install-data-is-missing/) to separate source access, worker state and actual report evidence.

## Replace or disconnect a key

From the source report page, choose **Manage Google Play credentials**. Replacement requires the latest connection version and a new file. It invalidates older import attempts and preserves the source's enabled or disabled setting. Verify the new key works before removing the old key in Google Cloud.

**Disconnect source** disables imports and removes the active encrypted credential. Existing reports and audit evidence remain. Retained backups may contain older encrypted versions. Disconnecting InstallTally does not revoke Google's permission: remove the service account's Play Console access and delete its Google Cloud key when no longer needed.

## Use reports with AI

Codex and Claude can discover sources, inspect worker/job state and read versioned reports through the [MCP tools](/docs/mcp/). Provider credentials are transferred through the local MCP companion. Existing manual owner controls are separate from the agent workflow. MCP access never authorizes Google account changes, campaign changes or ad-budget changes.

## Prepare missing reader files

If no reader is saved, the report skill automatically loads `prepare-store-access`. Its local MCP tools package an approved Apple Sales and Reports p8 into private JSON or create a key for an explicitly approved existing Google service account through an already-authorized local gcloud account. The model receives only a path and preparation status; prepared files stay outside version control. Existing approval for the same reader, scope and destination is reused. A new persistent Google key needs specific approval. These helpers do not create Apple keys, grant IAM/Play report permissions or discover an unknown report bucket. They have synthetic file/subprocess coverage; real provider provisioning remains unverified.

The local MCP tool `check_plugin_version` performs the version preflight without shell access. When no Google reader is selected, `list_google_reader_candidates` reads bounded service-account email/disabled metadata in the current or explicitly selected project. A Cloud project name does not identify the Play app; a differently named project can hold a suitable reader. Metadata alone does not prove report permissions or authorize key creation/transfer. No other projects or keys are searched.

Local discovery failures have actionable MCP states. `needs_google_authorization` means the selected local Google identity needs working authorization; reading a saved account/project does not prove live access. `needs_google_iam_permission`, `needs_google_iam_api` and `needs_google_project_selection` distinguish separate prerequisites. A blocker with `request_reader_paths=false` must not become a blanket request for supposedly previously approved files. No browser/login flow starts, no missing reader is invented, and import verification remains NOT RUN until it can actually run.

<!-- BEGIN CANONICAL STORE GUIDE -->

## Get your own report reader

The reader needs developer-account-wide nonfinancial report access. InstallTally fetches reports for the selected package; the provider permission is broader.

Guide revision: 2026-11-05.1. Official documentation reviewed 2026-11-05; an authenticated console walkthrough has not yet been verified.

These instructions are for actions you perform in your own provider console. The AI does not open it in the existing/guided workflow. Availability of private selection and saved guide progress depends on the installed plugin and server capabilities.

### Confirm your Play account

Open Play Console and choose the developer account containing your registered Android package.

**Expected output:** The intended developer account.

**If you get stuck:** A Google Cloud project name does not identify a Play account. Resolve account selection before granting access.

[Official instructions](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en).

### Choose or create your own reader

In the intended Google Cloud project, open IAM & Admin → Service Accounts. Reuse your chosen reader, or choose Create service account and name it InstallTally reports. No project Owner or Editor role is needed for this reader.

**Expected output:** The service-account email to invite in Play Console.

**If you get stuck:** If creation is unavailable, ask your Cloud administrator. A managed InstallTally reader is not yet available.

[Official instructions](https://docs.cloud.google.com/iam/docs/service-accounts-create).

### Download the JSON key

Select the service account → Keys → Add key → Create new key → JSON → Create. Keep the downloaded file private.

**Expected output:** A service-account JSON file for private selection.

**If you get stuck:** If organizational policy blocks keys, ask your administrator for an approved reader. Do not disable the policy.

[Official instructions](https://docs.cloud.google.com/iam/docs/keys-create-delete).

### Invite the report reader

In Play Console → Users and permissions → Invite new users, enter the exact service-account email. Grant account-wide View app information and download bulk reports (read-only) / View app information (non-financial). Send the invitation.

**Expected output:** Nonfinancial report access for that reader.

**If you get stuck:** If invitation controls are absent, ask the Play account owner. Do not grant publishing or financial permissions.

[Official instructions](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en).

### Copy the report location

Open Manage account → Play apps reports → Statistics. Use Copy Cloud Storage URI. Put the copied location in InstallTally’s report bucket field.

**Expected output:** The real pubsite_prod_rev report location for this account.

**If you get stuck:** Do not derive it from the developer ID or create a new bucket. Ask the account owner if the control is absent.

[Official instructions](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en).

### Select your reader file

Choose the downloaded JSON using the private file input. Confirm the intended reader and account-wide scope before transfer. Never paste file contents into chat.

**Expected output:** A private credential receipt, separate from report access.

**If you get stuck:** Wrong file or account: choose the intended reader. A saved key does not prove a successful import.

[Official instructions](https://docs.cloud.google.com/iam/docs/keys-create-delete).

### Verify acquisition reports

Resume setup using the verified bucket. Check actual store-listing acquisition rows and the next scheduled import. Preserve visit-date reporting separately from install totals.

**Expected output:** Evidence of access, imported periods and later scheduled imports.

**If you get stuck:** Missing, forbidden and empty reports have different meanings. Resolve permissions or wait for the provider; never invent installation counts.

[Official instructions](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en).

Marking a step done records your confirmation only. A saved reader, verified provider access, imported rows and a later scheduled import remain separate checks.

<!-- END CANONICAL STORE GUIDE -->
