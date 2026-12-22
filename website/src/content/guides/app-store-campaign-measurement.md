---
title: "Measure App Store campaigns without an SDK"
description: "Understand Apple campaign links, first-time download reporting, privacy thresholds and the limits of aggregate iOS acquisition measurement."
section: guides
order: 22
---

App Store campaign links can help you understand acquisition through aggregate Apple analytics. They do not provide a person-level journey, and a working link does not guarantee a visible campaign report.

## Apple's campaign model

Apple describes campaign measurement for first-time downloads occurring within 24 hours of a campaign-link interaction. Campaign reporting has a minimum of five first-time downloads and a reporting delay. Eligibility and data availability matter, especially for a new app.

Use [Apple's campaign-link documentation](https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links) as the authority for current definitions and requirements. Verify the actual report rather than treating a threshold as a promise of when data will appear.

## Prepare the right link

Register the real App Store ID and provider token in InstallTally. A campaign link uses a shared campaign token. Test that it opens the correct listing and carries the intended values.

This test establishes link behavior. It does not establish campaign attribution or download coverage.

## Keep sources separate

App Store campaign analytics, Apple Ads attribution and your app's own events answer different questions. A local Apple Ads snapshot is not a substitute for App Store campaign reporting.

Do not combine first-time downloads with redownloads without a stated metric definition. Do not reconstruct suppressed cells or spread total product revenue across campaigns.

## Can campaign reports be fetched through Apple's API?

Yes. The [App Store Downloads report](https://developer.apple.com/documentation/analytics-reports/app-download) exposes campaign tokens in its detailed variant. It distinguishes first-time downloads, redownloads, updates and restores. Its first-time download metric is recorded at the store's acquisition action; it does not verify that the app was installed or opened.

Detailed data includes privacy thresholds and statistical noise. Missing campaign rows are not zero, and reported counts should not be presented as exact person-level measurement. Standard and detailed reports overlap; do not add them together. [Apple's privacy rules](https://developer.apple.com/documentation/analytics-reports/privacy).

An administrator must enable report generation. A dedicated Sales and Reports API key can then read the reports. Every segment of an instance is needed, and newer processing dates replace earlier data for the same event period. [Apple's API workflow](https://developer.apple.com/documentation/appstoreconnectapi/downloading-analytics-reports), [correction rules](https://developer.apple.com/documentation/analytics-reports/data-completeness-corrections).

## Current InstallTally support

Once you connect an App Store key with access to your reports, it imports the Downloads report every day and shows it in the panel, through [REST](/docs/api/) and through [MCP](/docs/mcp/). This has run for one live app since 29 November 2026. First-time downloads, redownloads, updates and restores are counted separately.

Campaign numbers are less certain. Apple leaves small campaigns out of the daily report. InstallTally also imports weekly and monthly reports, which can list campaigns the daily one hides. No InstallTally link has appeared in an imported report yet. When a link is missing, the panel gives [the reason](/docs/measurement/). You can also import your own aggregate rows.

[Set up the private App Store connection](/docs/app-store/), [check missing data](/guides/why-app-install-data-is-missing/) or review [source availability](/docs/data-sources/) and [the aggregate measurement model](/docs/measurement/).

