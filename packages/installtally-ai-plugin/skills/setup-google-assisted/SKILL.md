---
name: setup-google-assisted
description: Configure Google Play report access in the customer's browser after they choose assisted InstallTally setup. Invite a verified managed reader, obtain the report bucket, and verify imports. Pilot based on a real operator-assisted integration, not self-service reader provisioning.
---

# Assisted Google Play report setup

## Customer choice and availability

Ask which supported method the customer wants when no method is selected, then wait: agent-assisted setup, existing private credentials, or step-by-step guidance. Explain actual availability. Reuse that customer's explicit assisted choice; do not interpret "I have no key" as choosing guided setup or ask for a nonexistent file. Approval from a previous customer is not reusable authority.

This pilot captures a real operator-assisted managed-reader connection. It does not enable the server's unavailable `assisted` method or create a self-service provisioning API. An owner can explicitly request the supervised pilot; record that choice without bypassing server capability gates. Existing-reader and guided methods remain browser-free for the agent.

## Reuse and establish identity

1. Through the authorized owner MCP, inspect the selected workspace/product, registered Android package, existing sources, jobs, reports and setup state. Reuse a matching source and preserve paused/disconnected choices. Matching package names alone do not establish workspace ownership.
2. Obtain the exact managed reader email from the authenticated service's product-bound configuration or an explicitly authorized operator handoff. Do not invent a tool, derive an email from the app name, or reuse another customer's reader. A public email is not proof that InstallTally can impersonate it.
3. Confirm that the operator has provisioned server authority and a binding path for this workspace/product/source. If unavailable, report `managed_reader_not_provisioned` before inviting the reader. The customer should not create a Cloud project or export a key for the managed path. Operator IAM/bootstrap work is separate; never give a customer agent the operator key or Railway access.
4. For customer-owned credentials explicitly selected instead, use [prepare-store-access](../prepare-store-access/SKILL.md) and [private transfer](../setup/references/private-transfer.md). Missing companion/owner tools block transfer; browser assistance is not permission to paste keys into chat or MCP.

## Verify the actual Play account

Use supported browser controls with fresh observations. Start at https://play.google.com/console/ and let the customer handle sign-in and 2FA privately. Verify the selected developer account and app's exact Android package. A Chrome profile name, Google email or Cloud project name alone does not prove the correct Play account. Several accounts can contain similarly named apps.

If the wrong profile is active, use the browser's supported profile/account controls; do not extract cookies or tokens. A Cloud project with a different name can host the intended reader, but requires explicit identity and authority evidence. Do not change global gcloud defaults or enumerate unrelated projects.

## Grant the minimum report access

Open **Users and permissions**, find the exact reader email, and inspect existing membership first. Reuse a correct active grant. If missing, prepare **Invite new users** for that reader and select account-wide **View app information and download bulk reports (read-only)**. Google may automatically include read-only app-quality access. Labels may be localized; confirm the meaning in the live UI.

Explain that bulk access covers the developer account's apps, while InstallTally fetches only the registered package's supported exports. Publishing, financial, Admin and user-management privileges are not needed. Before submitting an invitation or expanding access, show the actual developer account, reader email, scope and expiration and follow the environment's action-time confirmation policy. Assisted-method selection does not replace that required confirmation.

After submission, verify the exact reader is Active and the account-level permission is saved. Neither the invitation nor a successful OAuth token proves access to reports. If the outcome is unknown, inspect membership before submitting again. Do not revoke/reinvite or broaden permissions merely to diagnose a 403.

## Obtain the report location

In the verified developer account, open **Manage account → Play apps reports → Statistics**, select the intended app as required, and locate the **Store Performance** export section. Use **Copy Cloud Storage URI**. Follow current visible navigation and [Google's report documentation](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en), not remembered coordinates or another customer's URL.

Record the observed bucket and report prefix separately. A URI typically looks like `gs://pubsite_prod_rev_<identifier>/stats/store_performance/`; this is illustrative, never a value to submit. Do not derive the bucket from the developer account ID. Provide only the verified bucket identifier to the supported connection operation; preserve the observed prefix as evidence.

Use the advertised managed-source operation if actually available. Otherwise the authorized operator must bind the exact workspace/product/source/bucket/reader using the verified server configuration path. Do not impersonate an owner through an ad hoc token, claim a managed source was created through a nonexistent MCP tool, or substitute personal Google credentials as the permanent reader.

## Verify access and handle delays

Attempt the exact registered-package export using the configured server reader. Reuse existing jobs; request a bounded retry through `request_store_sync` for the same source/month/breakdown with `force=true` when a terminal permission failure needs retrying. This requires existing write authorization. Respect active leases and backoff; do not poll in a tight loop.

- `permission_denied` / HTTP 403: newly granted permissions may take time to become effective, but delay is not a confirmed diagnosis. Verify reader identity, intended developer account, account-wide bulk permission, copied bucket and the `devstorage.read_only` scope. Keep the status failed/needs attention until a read succeeds. Explain the last attempt and next action; do not promise a fixed wait or automatic permission retries. Do not immediately recommend a new key, Admin access or support escalation.
- A human read succeeding while the reader fails proves the object exists and the human has access; it does not prove reader access. Do not import under personal credentials as an unnoticed workaround.
- `report_not_ready` / missing object: distinct from denied access. Observe actual job retry scheduling; never report missing data as zero.
- Valid empty export: successful access, no reported rows, not proof of zero acquisitions.
- Successful import: read the stored snapshot and rows; verify package, period, coverage and provider-reported values. For operator acceptance, reconcile the imported snapshot with a fresh download without exposing raw report files or credentials.

Country and traffic-source breakdowns overlap. Never sum them. These are store-listing acquisitions by visit date, not total installs or SDK first opens. Keep missing values unknown. No SDK, customer-record upload, campaign-link replacement, advertising or budget changes belong to setup.

## Resume and evidence

Retain nonsecret method choice, workspace/product, package, verified developer account, reader email, report bucket, completed grants, source ID, attempt status and next action in the authorized setup record or operator-local verification note. No secrets, tokens or cookies. On resume, read current source/job state and reuse completed work rather than creating keys, sources or invitations again.

Report PASS/FAIL/NOT RUN separately for identity, saved grant, server reader access, source binding, first import and later scheduled import. A healthy worker or scheduled retry is not a successful later import. Return to [setup-google-play-reports](../setup-google-play-reports/SKILL.md) for the existing report/doctor workflow; its private-key instructions apply only to the customer-owned-key branch.

### Evidence behind this pilot

The operator-assisted reference integration successfully imported two October acquisition breakdowns after the same reader initially received 403 responses. Access became effective without changing credentials or permissions; delayed propagation is inferred, not independently confirmed. Provider files and imported rows reconciled. A later background cycle retried unavailable reports, but a second successful scheduled import was not established. This supports the runbook, not a claim that every customer's automated provisioning is verified. Customer-specific IDs and credentials are deliberately absent from this public skill.
