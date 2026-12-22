---
title: "From a campaign link to a clearer report."
description: "Understand how InstallTally uses shared campaign links and aggregate provider reports to measure app acquisition without adding an attribution SDK."
section: product
order: 2
---

InstallTally connects two things: the campaign you ran and the acquisition evidence your providers make available. The default setup needs no attribution SDK and no app release.

## 1. Register the app

Add the real Google Play package name, App Store ID or website destination. Keep the app's reporting time zone and currency explicit. You can use [MCP](/docs/mcp/) or the [REST API](/docs/api/).

## 2. Create a shared campaign link

A link points visitors to a registered destination and carries campaign tags. Google Play uses shared UTM values. Apple campaign links use the appropriate campaign and provider tokens.

The campaign value is shared by everyone using that link. Aggregate mode does not create a unique token for each visitor, an individual click row or a device fingerprint.

Test the destination first. A successful redirect verifies the link, not an installation or provider attribution.

## 3. Import the provider's evidence

Normalize an authorized report and import acquisition outcomes and, where available, matching spend. Preserve the original reporting dates, source and currency. Once store report access is connected, InstallTally imports Google Play and App Store reports automatically every day.

A provider may have reporting delays, thresholds or incomplete campaign coverage. Those limitations belong alongside the numbers.

## 4. Read what the evidence supports

See which campaigns appear in a source report. Ask your agent to explain missing data and compare compatible periods. Do not add overlapping provider counts or treat product-wide revenue as campaign revenue.

The aggregate report deliberately leaves individual click/install totals unknown. Source-labelled acquisition rows carry the useful evidence.

[See a sample report](/demo/) or [follow the quickstart](/docs/quickstart/).

