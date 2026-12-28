---
title: "How to track app installs without an SDK"
description: "Put a campaign tag on your store link and read installs per campaign in the App Store's and Google Play's own reports. The steps, the limits and when you need an SDK."
section: guides
order: 20
---

You can measure campaign installs without an SDK when the stores report them. A campaign tag on a store link identifies the source, but the link alone does not prove an install. Apple reports first-time downloads; Google Play reports store-listing acquisitions. If a campaign row is missing or suppressed, its result is unknown, not zero.

This works for posts, newsletters, creators and ads that open a web link. It does not work for app-install ads that open the store directly, because the ad network makes that link itself.

You get a total per campaign. You do not see who installed, and small campaigns can be missing.

## App Store

If your app is new, you may not see the Campaigns page yet. Apple needs some analytics data for the app first.

1. In App Store Connect, open your app and go to Analytics, then Campaigns under Acquisition.
2. Click the plus button and enter a name for the campaign, up to 30 characters.
3. Copy the link. It looks like this:

```text
https://apps.apple.com/app/apple-store/id123456789?pt=123456&ct=spring-newsletter&mt=8
```

`pt` is the number of your developer account and stays the same. `ct` is the name of the campaign. For the next campaign, change only `ct`.

To see the result, open Metrics in Analytics, click Add Filter, then Campaign, and pick your campaign. The installs are under First-Time Downloads. Apple hides numbers below five in the dates you selected, so choose a longer period if you see nothing. More in [Apple's guide to campaign links](https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links/).

## Google Play

Copy this link and change three things:

```text
https://play.google.com/store/apps/details?id=com.example.app&utm_source=newsletter&utm_campaign=spring-newsletter
```

- `id` is the package name of your app.
- `utm_source` is the place where people see the link, such as `newsletter`.
- `utm_campaign` is your name for this campaign.

The installs are in a file that Google keeps for you in Cloud Storage, one file per month:

1. In Play Console, open Manage account, then Play apps reports, then Statistics.
2. Click Copy Cloud Storage URI and paste it somewhere. From it, copy the part that starts with `pubsite_prod`, up to the next slash.
3. Add it to the end of `https://console.cloud.google.com/storage/browser/` and open that address with your Play Console account. The account needs the “View app information” permission for all apps.
4. Open the folder `stats/store_performance` and download the file for your app and month that ends with `traffic_source.csv`.
5. Find the rows with your campaign in the column “UTM campaign”. Each day has its own rows, so add up the numbers in “Store listing acquisitions”.

Google describes the files in [its guide to monthly reports](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en). The store listing report in Play Console also shows your campaigns, but since mid-2026 its main number counts [people who click Install, Open or Pre-register](https://support.google.com/googleplay/android-developer/answer/9859173?hl=en), even if they never finish the install.

Google puts small campaigns together under “Other” and does not say how many installs a campaign needs, so start with one larger campaign. Our own tool has read this file every day for one app since November 2026, and the file has not listed one of our links by name yet.

## What each store counts

| | App Store | Google Play |
|---|---|---|
| **An install is** | A first-time download within 24 hours of using the link | Someone who visited your store page and installed the app, and did not have it on another device |
| **You see it** | 24 hours after the campaign starts, at the earliest | 3 to 7 days later |
| **Small campaigns** | Hidden until five people have downloaded the app from that campaign | Grouped under “Other” |
| **Sales per campaign** | Yes | No |

If a campaign is missing, it may still have brought installs.

## When you need an SDK

Choose a measurement SDK if you need one of these:

- results from app-install ads, compared across ad networks
- events from your app sent back to the ad networks, so that they can optimise your campaigns
- the campaign that brought a particular customer (on an iPhone, usually only if they allow tracking)
- a link that opens a certain screen after the install

## Before you spend money

1. Put the links where you will use them, for example in your Instagram bio. Tap the App Store link on an iPhone and the Google Play link on an Android phone. Your store page should open.
2. Start with one campaign. Five small campaigns can all stay hidden while one large one shows up.
3. Give Google Play a week before you judge the result.

## One link for both phones

A QR code holds only one link, and with two store links in a post or a bio people can tap the wrong one. We make InstallTally, a free tool that gives you one link per campaign. It opens the App Store on an iPhone and Google Play on an Android phone, with the right tags for each.

If you give it read access to your store reports, it downloads them every day and shows the installs next to each link, in the panel or in [Claude Code](/docs/claude/). Google gives this access for your whole developer account, and an Apple key can cover your other apps too. Unless you turn on Google Play sales, InstallTally downloads only reports about the app you connect. From Apple, these include store page views, sales and subscriptions.

It can show only the campaigns that are in those files. Apple leaves more small campaigns out of its files than out of App Store Connect.

[Create your first link](/docs/quickstart/) or [look at a sample report](/demo/).
