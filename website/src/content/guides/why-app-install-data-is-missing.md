---
title: Why does my new app have no acquisition data yet?
description: Diagnose missing app acquisition evidence by checking app identity, provider availability, reporting periods, permissions, worker state and actual imported reports.
section: guides
order: 23
---

A working link or a saved key does not mean that a store has reported an install. A new app may have no store report yet. Treat missing data as unknown, not zero, and check the source before changing campaigns, adding tracking code or increasing spend.

Reviewed December 15, 2026. This checklist covers automatic store imports and rows you import yourself. [See which sources are available](/docs/data-sources/).

**Looking at one campaign link?** The report gives a reason when a store does not list it. See “Why a campaign has no number” in [What the numbers mean](/docs/measurement/).

## 1. Am I looking at the right app and source?

Select the correct workspace and product. An account can have multiple apps; verify the Android package or numeric App Store ID, selected source, dates and platform. A successful report from another app is not evidence for this one.

Check the report's meaning too. Google Play store-listing acquisitions, Apple first-time downloads, Apple Ads tap-through new downloads and Meta-attributed results are different sources. A redirect test proves the destination works, not that the provider attributed an acquisition. [Compare the metrics](/docs/measurement/).

## 2. Has any acquisition evidence actually been imported?

Data comes from a connected store or from rows you import yourself. Creating a product or campaign link does not connect a store.

[Meta spend imports](/docs/meta-ads/) add advertising costs and reported clicks, not acquisitions. A successful Meta import does not mean that a store report has arrived. Keep the original of any file you import, with the date you downloaded it.

Reading through an AI assistant or the API? In `get_report`, store numbers are under `store_results` and `link_results`. `aggregate_outcomes` holds only rows imported by hand, so it can be empty while store results exist. The full report rows have their own [MCP read tools](/docs/mcp/).

## 3. Is the requested period available from the provider?

Check provider dates and reporting delays before querying again. Google's current store-listing performance reports emphasize install/open/pre-register clicks, not confirmed acquisitions. InstallTally reads a separate acquisition export; verify the actual CSV columns and definitions if you import the file yourself. Preserve the dates from that specific source, and do not substitute a store-listing click count or infer an exact installation timestamp. [Google's current reporting definitions](https://support.google.com/googleplay/android-developer/answer/9859173?hl=en), [monthly export schema](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en).

Apple's initial ongoing Analytics Reports request can take approximately 24–48 hours to produce reports. Report generation is separate from when a particular campaign has eligible data. [Apple's report overview](https://developer.apple.com/help/app-store-connect-analytics/overview/analytics-reports-api).

Apple detailed reports apply thresholds and statistical noise. A missing campaign row does not establish zero downloads; do not reconstruct it from overlapping reports. [Apple's privacy protections](https://developer.apple.com/documentation/analytics-reports/privacy).

## 4. Does the saved connection have usable permission?

Saved credentials confirm local validation/storage, not provider access. For a `permission` or credential failure, the owner should check the selected account/app, required provider role, key revocation and report availability. Keep keys out of chat and error screenshots.

For [Google Play](/docs/google-play/), verify the dedicated service account's bulk-report access and the configured bucket/package. For [Apple](/docs/app-store/), verify the approved team key can read the selected existing request and report; report creation requires separate administrator action.

Repair access before explicitly retrying a failed job. Repeated forced retries cannot grant permission or create unavailable provider data. If this is a manual import, recheck normalization and the original report instead of searching for a nonexistent automatic worker.

## 5. What do worker and job states actually establish?

Read these observations separately:

| Observation | Meaning and next step |
|---|---|
| Worker `not_configured` | No observed automatic assignment. Ask the deployment operator to check that provider runtime; a saved source alone is insufficient. |
| Worker `stale` | Its observed heartbeat expired. The operator checks the running process and ownership before claiming unattended sync is active. |
| Worker `waiting` | A future check is planned. It does not certify provider permission or report freshness. |
| Job queued/running | Work is waiting or in progress. No successful report is established yet. |
| Job failed | Inspect its safe error code and repair the cause; preserve any earlier report evidence. |
| Successful job | Inspect the actual report periods, coverage and retrieval time. Job success is not a promise of new rows. |

Apple also shows discovery separately from import attempts. Finding no new instance and importing an instance are different results. Do not use a worker heartbeat, discovery success or queue state as a substitute for report content.

## 6. Can an import succeed with no new rows?

Yes. A successful-but-empty Apple instance can produce no represented periods and no new report snapshot. A Google monthly report may lack rows for the selected activity. Keep the provider's actual result and coverage; do not generate a synthetic zero row or invent missing dates.

For a nonempty report, inspect its event/visit period, processing date where supplied, retrieval time, revision and rows. A newer retrieval timestamp does not mean the events themselves are recent. A corrected period can replace older evidence; reload the first page if its revision changes.

## What should I ask Codex or Claude?

> Inspect this app's acquisition evidence using read-only calls. Verify its workspace, store ID, source and requested dates. Separate imported rows from native store reports, worker status, discovery and job outcomes. Explain the next useful step for missing or stale evidence. Do not treat unknown as zero, add an SDK, expose keys, change ads or change budgets.

The useful outcome may be a clear explanation of what is missing. [Connect your assistant](/docs/mcp/) or return to [your first measurement](/docs/quickstart/). InstallTally is completely free; eligible source data and permissions are still required.
