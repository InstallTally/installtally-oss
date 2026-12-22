---
title: Documentation
description: Connect InstallTally to your app, bring in aggregate acquisition reports, and use the same evidence through MCP and the API.
section: docs
order: 0
---

InstallTally measures app acquisition using shared campaign links and aggregate provider reports. The default setup does not add an attribution SDK to your app.

## Start here

1. [Get started](/docs/quickstart/): sign in with Google and create a free workspace.
2. [Connect an AI agent](/docs/mcp/) using the supported authentication method.
3. Register your real app destinations and create a test campaign link.
4. [Import available reports](/docs/data-sources/) and inspect their coverage.
5. [Understand your results](/docs/measurement/) before making a campaign decision.

## Choose your interface

- [Codex](/docs/codex/): configure a workspace connection and work from your app repository.
- [Claude Code](/docs/claude/): use the same MCP tools and evidence.
- [Paperclip](/docs/paperclip/) shows where to find the product UUID and create a workspace API key.
- [REST API](/docs/api/): register products, create links, import aggregates and retrieve reports.
- [Google Play setup](/docs/google-play/): connect report access in the owner panel and understand permissions and credentials.
- [Google Play sales](/docs/google-play-sales/): optional. See what your app sold, next to its installs.
- [Google Analytics](/docs/google-analytics/): optional, for Android apps that already use it. See first opens per link before Google Play reports them.
- [RevenueCat](/docs/revenuecat/): optional, for Android apps that use it. See a return on ad spend for each campaign link.
- [App Store setup](/docs/app-store/): prepare report-reading authority and connect App Store download reports.
- [Meta Ads spend](/docs/meta-ads/): connect an ad account with a read-only token, or import Facebook and Instagram costs yourself. No conversion export.
- [Missing acquisition data](/guides/why-app-install-data-is-missing/): check source identity, dates, access and actual evidence.

## What is available today?

Product and campaign-link management, aggregate imports, source-labelled reports, authenticated HTTP MCP and a local stdio bridge are implemented. Google sign-in accounts, revocable OAuth access and connections to your own Google Play and App Store download reports run on the hosted service. For one live app, Google Play imports have run daily since early November 2026 and App Store imports since 29 November 2026, with no MCP client open. Not yet verified: an end-to-end test in Codex and Claude from a new InstallTally account (sign in, consent, revoke). Existing bearer connections and normalized imports remain available. [Check the preview status](/docs/quickstart/). [Compare source availability and metric coverage](/docs/data-sources/).

The service is completely free. Your AI assistant, hosting or store-provider accounts may have their own costs.

Read [how privacy works](/privacy/) and the [security model](/docs/security/) before sharing access.
