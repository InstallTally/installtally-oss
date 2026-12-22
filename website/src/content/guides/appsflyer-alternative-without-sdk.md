---
title: "AppsFlyer alternative without an SDK, for small apps"
description: "A small app with a few campaigns can start from the App Store's and Google Play's own reports, with no SDK and no app update. What that shows, what it cannot do, prices with sources, and when AppsFlyer is the better choice."
section: guides
order: 25
---

If you have a small app and a few campaigns, you may not need AppsFlyer yet. The App Store and Google Play already count installs per campaign in their own reports. You only have to put a campaign tag on the store link. That needs no SDK, no app update and no server code.

This is a first step before a mobile measurement partner (MMP) such as AppsFlyer, not a replacement for AppsFlyer. It answers one question: how many installs did each campaign bring? If you need more than that, AppsFlyer is the better choice, and the section about it below says when.

## What you need in the app

| | AppsFlyer | Store reports with campaign links |
|---|---|---|
| **In the app** | The AppsFlyer SDK, in an app update | Nothing |
| **What you see** | Installs, in-app events and revenue per campaign, ad and network | Installs per campaign, in total. Sales per campaign on the App Store only |
| **App-install ads** | Yes, across many ad networks | No. The ad network builds that store link itself |
| **Links in posts, bios, newsletters and link or traffic ads** | Yes | Yes |
| **Single users** | Yes, on iPhones usually only when they allow tracking | No, never single users |

The store reports are slow: the App Store shows a campaign a day later at the earliest, Google Play 3 to 7 days later. The steps for both stores are in [how to track app installs without an SDK](/guides/measure-app-installs-without-sdk/).

## Prices

| Tool | Price | Source |
|---|---|---|
| AppsFlyer | Growth plan: 0.07 USD per conversion, with 12,000 free in the first year | [Airbridge's comparison of MMP prices](https://www.airbridge.io/tips/mobile-attribution-pricing-plans-contract-terms) |
| Adjust | Base plan: free up to 1,500 attributions a month, for up to 12 months | the same comparison |
| Singular | Free up to 15,000 paid conversions. Growth plan: 0.05 USD | the same comparison |
| Kochava | Free up to 10,000 a month, then from 500 USD a month | the same comparison |
| Airbridge | From 40 USD a month | the same comparison |
| Linkrunner | 25,000 installs free, then from 0.012 USD | [Linkrunner's prices](https://www.linkrunner.io/pricing) |
| InstallTally | Free | [our prices](/pricing/) |

We read these pages on 17 December 2026. Airbridge is an MMP itself and wrote that it checked the prices on 19 August 2026. Before you decide, open [AppsFlyer's own prices](https://www.appsflyer.com/pricing/), because they can change.

Several of these tools are free for a small app, so the price alone may not decide it. The difference is what goes into your app. The MMPs in this table measure with their own SDK in your app. Linkrunner also lists a server-to-server setup without an SDK, which still means code on your side. Reading the store reports needs neither.

## When AppsFlyer is the better choice

Choose AppsFlyer, or another MMP, if you need one of these:

- results from app-install ads on several ad networks, compared in one place
- events from your app sent back to the ad networks, so that they can optimise your campaigns
- the campaign that brought a particular customer
- a link that opens a certain screen in your app after the install

If that is you today, the store reports will not be enough, and this page cannot change that.

## What InstallTally does not do

We make InstallTally, so here is what it cannot do:

- It shows totals per link, never single users.
- It has no deep links. A link opens the store page, not a screen in your app.
- It sends no events to ad networks, so they cannot optimise your campaigns with it.
- Small campaigns can be missing. Apple hides campaigns with fewer than five first-time downloads, and Google puts small campaigns under "Other". A missing campaign may still have brought installs.
- Google Play results per link are not proven yet. We have read Google's report every day for one app since November 2026, and it has not listed one of our links by name yet.

## What InstallTally adds to the store reports

You can make the campaign links by hand and read the store reports yourself, as the [guide](/guides/measure-app-installs-without-sdk/) shows. InstallTally saves two steps:

- **One link for both phones.** It opens the App Store on an iPhone and Google Play on an Android phone, with the right campaign tag for each. That helps where only one link fits, such as a bio or a QR code.
- **The reports, every day.** If you give it read access to your store reports, it downloads them every day and shows the installs next to each link, in the panel or in [Claude Code](/docs/claude/).

If you later move to AppsFlyer, the store reports and your links keep working. Nothing has to be removed from the app.

[Create your first link](/docs/quickstart/) or [look at a sample report](/demo/).
