---
title: Return on ad spend for Android with RevenueCat
description: Optional connection for Android apps that use RevenueCat. Import Google Play proceeds per campaign link and see a return on ad spend for each one.
section: docs
order: 7
---

Google Play reports how many people installed from a campaign, but not what they paid later. If your Android app uses RevenueCat, RevenueCat can split its proceeds by campaign, and InstallTally can read them for each campaign link. Each Android link then shows a return on ad spend.

The connection is optional and Android only. You need the owner role in InstallTally.

## Your app has to tell RevenueCat the campaign

RevenueCat knows the campaign of a purchase only if your app sets it. This is a small change in your app's code, so you may need your developer:

1. When the app opens for the first time, read the [Google Play install referrer](https://developer.android.com/google/play/installreferrer).
2. Take its `utm_campaign` value. For InstallTally links, it starts with `fp_`.
3. Pass that value to RevenueCat as the [`$campaign` attribute](https://www.revenuecat.com/docs/customers/customer-attributes).

Set it only when the value starts with `fp_`. RevenueCat keeps the first campaign of a customer and cannot replace it later, so a placeholder such as “organic” would stay.

To check, open a recent Android customer in RevenueCat and look for `$campaign` among their attributes.

You can connect before your app does this. Until it does, imports find no proceeds for your links.

## Connect the project

1. In RevenueCat, open Project settings → API keys and choose **+ New secret API key**.
2. Choose API version **V2**. Set **Charts & Metrics** to read only and every other permission to no access. Generate the key and copy it. It starts with `sk_`.
3. Copy the project ID from Project settings → General. It starts with `proj`.
4. Open your app in InstallTally. In the Google Play reports section, choose **Connect RevenueCat**. Enter the project ID and the key, then choose **Save connection**.

InstallTally checks the key with RevenueCat before it saves anything. The first import starts right after you save and reads every day since your oldest campaign link, up to 400 days back. It then repeats every six hours. If you later save a key for another RevenueCat project, InstallTally deletes the proceeds it imported from the old one.

## What the number means

InstallTally reads RevenueCat's **Proceeds**: Google Play sales after Google's fee, taxes and refunds, per day in UTC. RevenueCat converts them to the currency of your ad spend. If RevenueCat does not offer that currency, the proceeds come in US dollars and the return stays empty, because the two currencies cannot be compared. If your Android ads are paid in more than one currency, InstallTally uses the one of the latest Android spend, and links paid in another currency show no return.

The return of a link divides its proceeds by its Android ad spend through the last imported day. Renewals count too, so the return grows as subscriptions renew. Days count as zero only from the first day RevenueCat ties a purchase to one of your links; before that, the return stays empty.

The figure can be too low, never too high. Purchases by customers without `$campaign` in RevenueCat are missing, for example people who still use a version of your app from before the change. The page says “at least”. In `get_report`, such a link has `revenue_source: "revenuecat_connection"` and `roas_status: "at_least"`.

Each import reads the last 30 days again, so refunds and late store notices can still change them.

## What InstallTally reads

The key can read every chart of your RevenueCat project. InstallTally asks for one: Google Play proceeds per day and campaign. It stores the day, the campaign and the amount only for this app's campaign links and ignores other campaigns. It does not read customers, single purchases or iOS data. The key cannot change anything in RevenueCat. It is encrypted and never shown again.

## If no proceeds appear

| In the panel | What to do |
|---|---|
| RevenueCat did not accept this key | Create a V2 secret key with Charts & Metrics set to read only, and save it again. |
| RevenueCat has no project with this ID for this key | Copy the project ID from the project where you created the key. |
| No proceeds for your links yet | Check that your app sets `$campaign`, as described at the top of this page, and that someone who came from an ad has bought something. |

A missing number means unknown, not zero.

## Disconnect

Open the same page and choose **Disconnect RevenueCat**. Imports stop and InstallTally deletes the key. Proceeds that were already imported stay in your reports. To end access at RevenueCat as well, delete the key under Project settings → API keys.

## Why not iPhone?

The App Store does not tell the app which campaign link someone used, so the app cannot pass it to RevenueCat. Apple reports campaign proceeds itself; see [App Store reports](/docs/app-store/).
