---
title: Use Meta Ads reports from Facebook and Instagram
description: Connect a Meta ad account with a read-only token so InstallTally imports daily spend for your campaign links, or import aggregate costs yourself.
section: docs
order: 9
---

InstallTally can import Facebook and Instagram spend in two ways. Connect the ad account once and spend arrives every six hours, or import aggregate rows yourself. Neither needs an SDK, Meta Pixel or conversion events in your app. InstallTally is [completely free](/pricing/). Reviewed December 15, 2026.

## How do I connect a Meta ad account?

A workspace owner opens the app in the customer panel, chooses **Meta Ads spend** next to Campaign links, and saves two things: the ad account ID and an access token.

1. In Meta Business settings, open Users → System users and add a system user for InstallTally.
2. Assign your ad account to it with the “View performance” permission only.
3. Generate a token for that system user with the `ads_read` permission and no others. Meta asks which app the token belongs to, and only a business app can issue one. If your app is greyed out, [create an app in Meta for Developers](https://developers.facebook.com/apps/creation/) with the use case “Measure ad performance data with Marketing API” and connect it to the same business portfolio. Reading your own ad account [needs only standard access](https://developers.facebook.com/documentation/ads-commerce/marketing-api/get-started/authorization), so no app review.
4. Paste the token and the ad account ID into the private form. Never paste the token into an AI chat.

InstallTally checks the token with Meta when you save it, encrypts it and never shows it again. It then reads the last seven days of spend and link clicks per ad, each ad's destination link, and the ad set's Android or iOS targeting. With `ads_read` it cannot change ads or budgets, and it sends nothing back to Meta.

**Which ads are imported.** Only ads whose destination is one of the app's InstallTally links. If several apps share an ad account, save the same ID and token on each app; each app gets only its own ads.

**What you get.** Spend is matched to the link, so the report can show cost per install and, where campaign revenue is known, return on ad spend. Target each ad set at Android or iOS only. Spend from an ad set that covers both stays without a platform, and InstallTally does not split it.

If Meta rejects the token later, the connection page says so and imports stop until you replace it. Disconnecting removes the stored token and keeps imported spend. Revoke the token itself in Meta.

The rest of this page covers importing rows yourself.

## What can I measure from a Meta report?

Use Meta for advertising spend and the selected click definition. Obtain app acquisition evidence from the relevant store/provider report. Clicks are not installs, and importing advertising costs does not give Meta new installation signals.

Meta's Insights fields distinguish spend, all clicks, link clicks, actions, currency and attribution settings. Choose the intended metric before importing; the existence of an action count does not make it a store-verified acquisition. [Meta's official Insights field definitions](https://github.com/meta/facebook-python-business-sdk/blob/main/facebook_business/adobjects/adsinsights.py).

Meta-attributed app installs, if present in your source, have their own reporting and attribution definition. This guide does not map them automatically into InstallTally's generic `installs` field. Do not add them to Google Play or App Store downloads as though they were additional people.

## How do I prepare the aggregate report?

1. Select the correct ad account and campaigns in your approved Ads Manager reporting/export workflow or existing authorized read-only reporting tool. Connecting InstallTally MCP does not grant access to Meta.
2. Request daily rows for one reporting level, such as ad level. Keep the account currency, time zone, selected date range and retrieval date with your source records. Do not combine campaign totals with their ad-level children.
3. Obtain actual spend and the intended link-click count. All clicks and link clicks are different fields. Preserve stable campaign/ad identifiers or an explicit stable mapping to your shared campaign labels; names can change.
4. Keep attribution settings with any reported conversion results. The current normalized spend payload has no attribution-window or source-time-zone field; retain those details in your approved source records rather than implying the importer stores them.
5. Normalize only aggregate rows you are authorized to use. Keep tokens, customer lists, emails, phone numbers, device IDs and individual click identifiers out of the upload and conversation.

The InstallTally spend importer requires a known nonnegative spend, a currency and a known nonnegative integer click count. If a required value is missing, do not fabricate zero: resolve it or leave that row unimported. Converting a multi-day total into invented daily rows would also misstate the evidence.

## How do I import spend into InstallTally?

Choose the correct registered app. Use `import_spend` through [MCP](/docs/mcp/), the enabled private panel's aggregate import form, or the authenticated [REST API](/docs/api/). REST clients POST the body below to the selected product's `/imports/spend` route. This is a **synthetic example**, not production data:

```json
{
  "source": "synthetic-meta-spend",
  "rows": [{
    "day": "2026-11-01",
    "channel": "meta",
    "campaign": "synthetic-meta-launch",
    "ad": "synthetic-ad-1",
    "country": "",
    "currency": "USD",
    "spend": 12.50,
    "clicks": 25
  }]
}
```

For MCP, provide the actual `product_id` alongside `source` and `rows`. Keep workspace credentials in the client secret store; do not paste them into chat. Add `"platform": "android"` or `"platform": "ios"`, and set `campaign` to the link's campaign token or name, to get cost per install for that link.

Use a stable source name and dimension mapping. Reimporting the same product/source/date/dimension key replaces its values. Renaming the source or campaign creates a different series and can lead to double counting. This does not replace an entire export or remove old rows absent from a newer file; reconcile changed dimensions before importing corrections.

## How do I check the result?

Read `get_report` for the matching app and dates. Check `spend_rows`, its source, campaign, currency and clicks against the original aggregate report. A successful import confirms stored rows, not provider access or automatic refresh. In aggregate mode, top-level click/install totals remain null; the spend-only example creates no acquisition or revenue evidence.

Then inspect the separately sourced [Google Play](/docs/google-play/) or [App Store](/docs/app-store/) acquisition report. A shared channel label alone does not justify dividing Meta spend by every store download. Campaign scope, dates, time zones, attribution windows and currencies must be compatible before any efficiency calculation. [Understand measurement limits](/docs/measurement/).

## Does InstallTally send installs back through Conversions API?

No. InstallTally does not send conversion events to Meta, configure Pixel, upload offline conversions or change campaigns/budgets. Aggregate report import is a different data flow from event export.

Meta's server-side SDK defines customer identifiers for targeted attribution, including contact, browser/click and device-related fields, and normalizes/hashes selected values. Because those identifiers are intended for matching, a hashed identifier is not anonymous aggregate data. Server-to-server transport alone does not establish that a payload has no identifying information. [Meta's official customer-data model](https://github.com/meta/facebook-python-business-sdk/blob/main/facebook_business/adobjects/serverside/user_data.py).

A future event-export integration would require its own measurement definition, permitted data and authorization. It is not enabled by following this guide. No individual tracking or ad-account write permission is needed for the aggregate import described here.

## Why is acquisition data still missing?

Advertising spend is not an installation source. Check the app's actual store reports, eligible periods and privacy limits using [the missing-data checklist](/guides/why-app-install-data-is-missing/). A new app with clicks and costs can still have no reportable acquisition evidence.
