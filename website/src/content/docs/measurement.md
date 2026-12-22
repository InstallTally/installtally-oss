---
title: What the numbers mean
description: Understand the difference between campaign clicks, completed acquisitions, first opens and revenue in InstallTally reports.
section: docs
order: 6
---

An installation metric is useful only when you know what produced it. InstallTally keeps provider outcomes separate and reports missing evidence explicitly.

## Different events, different meanings

| Metric | What it establishes |
|---|---|
| Redirect or store-button click | Someone or something opened a link or expressed intent to install. It does not prove installation. |
| Store-reported acquisition/download | The provider reports an acquisition under its own definition, attribution window and coverage rules. |
| First open in Google Analytics | Someone opened the Android app for the first time after installing or reinstalling it. An early count from an [optional connection](/docs/google-analytics/), never added to store numbers. |
| App-reported first open | The app reported an event. Optional referral mode can attribute a valid referral; this is not independent store verification. |
| Product revenue | Revenue for the product; it is not automatically campaign revenue. |

## Aggregate mode

Campaign values are shared across the people using a link. InstallTally does not create a per-click token or individual click record. Individual install-event submissions are rejected for aggregate products.

In service reports, `totals.clicks` and `totals.installs` are `null` for aggregate products. Read source-labelled `aggregate_outcomes` for imported results. Those null totals are not zero activity.

## Missing, zero and suppressed

- **Missing:** no suitable result has been received. Do not replace it with zero.
- **Zero:** a provider actually reported zero for a defined metric and period.
- **Suppressed:** the provider withheld a small group. Do not estimate its members or reconstruct the count from related totals.

The current generic import contract does not carry every provider suppression state. An unsupported or withheld cell must not be uploaded as a fabricated zero. The offline CLI's small-cell rules must not be assumed to exist identically in every hosted report field.

Apple's detailed Analytics reports also add statistical noise. A reported number can therefore differ from the underlying count. Keep that qualification attached to campaign results; do not try to remove the noise or infer withheld groups. [App Store reporting guide](/guides/app-store-campaign-measurement/).

## Why a campaign has no number

A store report can exist and still not list your link. The panel then shows a reason in place of the number. In `get_report`, the same reason is a code in the `missing` field of `google_play` or `app_store`.

| In the panel | What it means | What to do |
|---|---|---|
| Waiting for the store | The store's report ends before you created the link, or before the dates you selected. On iOS it can also mean that nothing has been imported yet from the detailed Downloads report you connected. Code: `report_not_there_yet`. | Wait. Google Play reports arrive 3 to 7 days late. An [optional connection to Google Analytics](/docs/google-analytics/) shows an early count. |
| Not listed yet | The report ends before the first spend imported for this link, so it may not cover your ads. Code: `report_before_spend`. | Wait for a newer report. |
| Not listed by the store | The report covers days since you created the link but does not list it. The campaign may be too small to show, or it had no installs. Code: `not_named`; `report_days` counts the selected days it covers. | Treat the number as unknown, not zero. Put more traffic behind one link instead of splitting it. |
| No report for these dates | No report data fits the dates you selected. A weekly or monthly App Store report must fit inside them entirely. Code: `no_report_days`. | Choose a wider range and check the import status. |
| This report has no campaigns | The connected App Store report is the standard one, which never lists campaigns. Code: `no_campaign_report`. | [Connect the detailed Downloads report](/docs/app-store/). |
| Link is newer than these dates | The dates you selected end before you created the link. Code: `outside_date_range`. | Choose later dates. |

**How big does a campaign need to be?** Apple lists a campaign only after first-time downloads from [at least five people](https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links/), and can still leave small groups out. Weekly and monthly reports can list a campaign that the daily one hides. Google groups campaigns with little traffic under “Other” and [gives no number](https://support.google.com/googleplay/android-developer/answer/6263332?hl=en).

InstallTally does not know when your ads started. It gives the two dates it has: `link_created` and `first_spend`, the first spend imported for the link since then.

## Revenue and efficiency

Keep currencies, time zones, sources and attribution windows visible. Calculate cost per acquisition only when numerator and denominator describe the same campaign/source/window. Do not add overlapping provider outcomes together.

Unknown revenue remains null. Product-wide revenue cannot be allocated to campaigns merely because their installation counts are known. A campaign link is not enough to prove exact ROAS.

The report shows cost per install and return on ad spend per link and platform when you import spend that names the link and its platform. Cost per install divides that spend by the installs the store reported for the link, using only the days the store has reported. On Android, with Google Analytics connected, first opens stand in until Google Play lists the link, and the cost says “about”. Return on ad spend needs campaign revenue for the same link and platform. For iOS it can come from Apple's Purchases report: proceeds after Apple's commission, converted from USD to the spend currency with a published exchange rate (currently PLN only). Apple withholds small rows, so that figure is a minimum. For Android it can come from [RevenueCat](/docs/revenuecat/), if your app passes the campaign to it: Google Play proceeds after Google's fee and taxes, in the spend currency. Purchases without the campaign are missing, so that figure is a minimum too. If an input is missing, the ratio stays unknown.

### Cost and return without campaign results

A store can take days to list a campaign, or never list it. So the app's page also compares ad spend with everything the store reports. This works without campaign results, but the spend must name Android or iOS.

- **Days.** Only days with ads that the store has completely reported. Apple needs two days to complete a day. Spend on other days is left out, and the page says how much. Someone who sees an ad and downloads the app on a later day without ads is not counted.
- **Cost per download from an ad.** Ad spend divided by all first-time downloads on those days (Google Play: all acquisitions). The store does not say which of them came from an ad, so the page says "at least". If ads brought half of them, each cost twice as much.
- **Return on ad spend.** What people who downloaded the app on those days brought you, after Apple's commission and tax, divided by the ad spend. Payments by older customers are left out. Payments count for 30 days after the download, because Apple does not name the download day after that. The page says "at most", because some of these people came without an ad. Under 100%, the ads have not paid for themselves yet, even if every download came from an ad. A higher number does not prove that they did.
- **The days before.** The page also shows the average for up to 14 days before the ads. A difference does not show how many downloads the ads brought. InstallTally does not know about every ad you run, and a holiday, a store feature or a press mention can change downloads too.

The return for Android stays unknown here, because Google Play does not say when a buyer installed the app. For a return per campaign link, [connect RevenueCat](/docs/revenuecat/). The page can show [all Google Play sales](/docs/google-play-sales/) instead, apart from ad spend.
