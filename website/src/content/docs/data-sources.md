---
title: Data sources and coverage
description: Compare manual aggregate imports with automatic Google Play and App Store Downloads connections, including metric coverage and limits.
section: docs
order: 7
---

Current hosted reports use normalized aggregate imports. The hosted service syncs Google Play and App Store Downloads reports automatically, and only a workspace owner can connect a store. For one live app, Google Play sync has imported real reports daily since early November 2026, and the first App Store report was imported on 29 November 2026. A configured local Apple Ads snapshot remains a separate stdio-bridge source.

## Choose a source and check its availability

| Source | Aggregate import path | Hosted service | Metric boundary |
|---|---|---|---|
| Google Play acquisition exports | Normalized aggregate imports | [Owner connection](/docs/google-play/), encrypted keys, recurring worker and report views | Store-listing acquisitions are separate from visitors and install-button clicks. |
| Google Play sales, whole app | No import needed | Optional, with a connected Google Play source and [one more permission](/docs/google-play-sales/). New: no live app has used it yet | Total in USD after refunds, without tax and before Google's fee. Not a campaign result or a return on ad spend. |
| Google Analytics, Android only | No import needed | Optional [owner connection](/docs/google-analytics/), read every six hours | First opens per campaign link, an early count until Google Play lists the link. Never added to acquisitions. |
| App Store Downloads | Normalized aggregate imports | [Owner connection](/docs/app-store/), encrypted keys, report discovery, recurring worker and [five read-only MCP tools](/docs/mcp/) | Separate first-time downloads, redownloads, updates and restores. App totals come from the Standard report, campaign results from the Detailed one. No verified first opens or revenue. |
| App Store revenue, whole app | No import needed | Apple's Standard Purchases report, imported with a connected detailed App Store source | Proceeds in USD after Apple's commission and taxes. Not a campaign result. |
| App Store campaign revenue | Separately sourced aggregate imports | Apple's Purchases and Subscription Event reports, imported with a connected detailed App Store source | Proceeds, trial starts and paid starts per campaign. Apple withholds small rows, so these are lower bounds and often missing. |
| Apple Ads | Normalized aggregate imports; remote HTTP cannot read a local file | Existing explicitly configured SQLite snapshot through the stdio bridge | Tap-through new downloads are separate from App Store Downloads and campaign analytics. |
| Meta Ads: Facebook and Instagram | [Normalized aggregate spend imports](/docs/meta-ads/) | [Owner connection](/docs/meta-ads/) with a read-only token, encrypted, imported every six hours | Spend and link clicks for ads that lead to your campaign links. Clicks stay separate from store acquisitions. No conversion-event export. |
| Other ad providers | Normalized aggregate spend imports | Same import path; no generic provider account linking | Preserve costs, currencies and dates. Connecting MCP grants no ad-account access. |
| RevenueCat, Android campaign proceeds | Normalized aggregate imports | Optional [owner connection](/docs/revenuecat/) with a read-only secret key, encrypted, imported every six hours | Google Play proceeds per campaign link, only from customers who have the campaign in RevenueCat, so a lower bound. No customer records. |

“Hosted service” means InstallTally runs the connection for you. Owners connect read-only report access in the private panel or through MCP; agents read reports and status without receiving keys. A connected source does not prove that every campaign appears in a report. Confirm the available tools with `tools/list`.

Google Play country and traffic-source breakdowns overlap. Apple standard/detailed reports and daily/weekly/monthly periods also overlap; detailed reports can contain privacy noise, negative counts and withheld values. Do not add overlapping views, convert unknowns to zero or turn download rows into exact CPI/ROAS. See the [measurement definitions](/docs/measurement/) and [MCP report contracts](/docs/mcp/).

## Source identity comes first

A source must be bound to the correct workspace and product. Some provider accounts contain multiple apps. Verify the app/package ID and original reporting definition before importing.

## Import behavior

`import_spend` and `import_outcomes` upsert rows using product/source-specific keys. Repeating a row with the same key replaces its values. Use a stable source name and stable provider campaign identifiers; renaming a source can create a separate series.

Spend reports retain currency and provider dates. Outcome reports retain platform, source and optional revenue. Test-mode reports exclude normal provider imports.

## Freshness

Reading a local snapshot does not refresh the provider. Check both the latest data date and when it was imported. Missing reports, revoked permissions and late provider data must remain visible.

[Diagnose missing or stale acquisition data](/guides/why-app-install-data-is-missing/) before treating an empty report as zero activity.

## Connection rollout

Once report access is connected, the hosted service retrieves Google Play acquisition exports and App Store Downloads reports automatically, with encrypted source credentials, daily workers and private report views. A saved connection, a worker heartbeat and a successful report import are separate observations; none alone proves complete or current campaign coverage.
