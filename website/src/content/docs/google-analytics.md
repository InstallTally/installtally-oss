---
title: See Android first opens sooner with Google Analytics
description: Optional connection for Android apps that already use Google Analytics. See first opens per campaign link while the Google Play report is still on its way.
section: docs
order: 7
---

A day's installs reach your Google Play reports [3 to 7 days later](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en). If your Android app already sends data to Google Analytics (Firebase), InstallTally can read first opens for your campaign links from there, usually the next day.

The connection is optional and Android only. It adds no code to your app. Google Play stays the source for installs.

## When Google Play is behind

For each link, `economics.android.first_opens_after_play` counts only the GA4 first opens after the last day covered by Play campaign data in the requested period. This count is part of `first_opens`. A null value means the comparison is unavailable. Keep first opens separate from Play acquisitions when reading CPI.

The MCP tool `get_report` also returns `source_summary` for live reports. Check the campaign and store dates separately. Archived links have their own GA4 total.

## Check that Google Analytics sees your links

1. In Google Analytics, open Reports → Acquisition → User acquisition.
2. Change the first column of the table to **First user campaign**.
3. Look for names that start with `fp_`. Each one is an InstallTally link. To match it, open the link in InstallTally and look under **Link details**.

If your Android ads have run for two days and no such name appears, do not connect yet. There would be nothing to import. Write to [hello@installtally.com](mailto:hello@installtally.com) and tell us what you see.

## Connect the property

You need the owner role in InstallTally and an account that can add users to the property in Google Analytics.

1. Open your app in InstallTally. In the Google Play reports section, choose **Connect Google Analytics**. The page shows the steps for your app.
2. In Google Analytics, open Admin → [Property access management](https://support.google.com/analytics/answer/9305587). Add a Google service account as a Viewer. If Google Play is already connected, use the email shown in InstallTally. You need no new key. If it is not, [create a service account and download its JSON key](/docs/google-play/) first.
3. In Admin, open Property details and copy the property ID. It has digits only. A code that starts with `G-` is something else.
4. In Google Cloud, turn on the [Google Analytics Data API](https://console.cloud.google.com/apis/library/analyticsdata.googleapis.com) in the project of the service account. Its email names the project between `@` and `.iam`. Your app may use a different project. If InstallTally does not show this step, skip it.
5. Enter the property ID in InstallTally and choose **Connect**.

InstallTally asks Google for access before it saves anything, so a wrong ID or a missing permission shows up right away. The first import starts after you save. It then repeats every six hours.

## What a first open tells you

| | First open (Google Analytics) | Acquisition (Google Play) |
|---|---|---|
| Counted when | Someone opens the app for the first time after [installing or reinstalling](https://support.google.com/firebase/answer/9234069) it. | Someone installs the app from your store listing, by Google's definition. |
| Ready | Usually the next day. | 3 to 7 days later. |
| Can miss | People who never open the app, people who turn analytics off, and [small counts that Google withholds](https://support.google.com/analytics/answer/9383630). | Small campaigns, which Google puts together under “Other”. |

Expect the two numbers to differ. They are never added together.

**Before Google Play lists a link,** its first opens appear under Installs with the label “first opens”. Cost per install divides the ad spend through the same day by them and says “about”.

**After Google Play lists it,** Google Play's number takes over. The first opens stay in the details of the link for comparison. If Google Play never lists the link, the first opens stay under Installs. A very small campaign may get no number from either source. Google sets the limit in Analytics, and you cannot change it.

Counts end with yesterday in the time zone of your property. Google can [change them for 24 to 48 hours](https://support.google.com/analytics/answer/11198161), so InstallTally reads the last days again at each import. Cost per install can fall as more first opens come in.

If your app started to use Google Analytics after the ads began, select dates from that day on. Otherwise the cost includes spend from days that Google Analytics did not count.

In `get_report`, a link with an early count has `installs_source: "google_analytics"` and `cpi_status: "early"`.

## What InstallTally reads

One report: new users on Android per day, only for the campaign names of this app's links. We store the day, the campaign and the count. We do not ask for events, user IDs, other campaigns or iOS data.

Google's Viewer role covers the whole property, so Google would let this service account read more than we ask for. A key you upload is encrypted and never shown again.

## If no first opens appear

| In the panel | What to do |
|---|---|
| Google Analytics did not let this service account in | Check the property ID, and that the email is a Viewer of that property and not of another one. |
| Turn on the Google Analytics Data API | Do step 4 in the project of the service account, not in the project of your app. |
| No first opens from your campaign links yet | Wait until Android ads have run for two days. Then repeat the check at the top of this page. |

A missing number means unknown, not zero.

## Disconnect

Open the same page and choose **Disconnect Google Analytics**. Imports stop and InstallTally deletes the key if you uploaded one. First opens that were already imported stay in your reports. To end access at Google as well, remove the email in Property access management.

## Why not iPhone?

The App Store does not tell the app which campaign link someone used, so the app cannot pass it to Google Analytics. For iOS, see [App Store reports](/docs/app-store/).
