---
title: "Move paid campaign links off Branch and keep Branch for deep links"
description: "Measure paid campaigns from the stores' own reports with one link per campaign, while Branch keeps handling invites, referrals and deep links. What changes, what you lose and how to check it."
section: guides
order: 24
---

If you use Branch links in link or traffic ads (not app-install ads) only to learn which campaign brought installs, the stores can answer that question themselves, in aggregate. Google Play and the App Store count installs per campaign when the store link carries their campaign tag. You can move those links to InstallTally, which builds the store links and imports the store reports, and keep Branch for invites, referrals and deep links.

HiMommy, a pregnancy app from the same founder, is moving its paid campaign links this way. Meta restricts the app events health apps can send, so Meta's reports could not show which HiMommy campaigns brought installs. Its first ad with an InstallTally link ran in November 2026, and Branch stays in the app for invites, referrals and deep links.

## What changes

- **Paid campaign links.** Each campaign or ad gets its own InstallTally link. On a phone, the link sends Android visitors to Google Play with UTM parameters and iPhone visitors to the App Store with a campaign token. On a computer, it shows a page to choose the store.
- **Where results come from.** Google Play's store-listing acquisition report and App Store Connect's App Downloads analytics report list installs per campaign. InstallTally imports both every day and shows the results next to each link.
- **What stays the same.** Nothing new goes into the app; the Branch SDK stays.

## What you give up for paid traffic

- **Per-person attribution.** Store reports are aggregate. You see how many installs a campaign brought, not who installed.
- **Deep links from paid ads.** A visitor from an InstallTally link opens the store page, not a specific screen in your app.
- **Campaign revenue from Google Play.** Play's acquisition report counts installs, not later purchases, so Play revenue cannot be split across campaigns.
- **Fast numbers.** Google Play reports arrive several days late. Apple publishes daily and hides small counts, so some numbers are lower bounds.

## Where the link works

Use the link anywhere a web link fits: link and traffic ads, posts, newsletters, creator bios. App-install ads that open the store directly cannot carry it, because the ad platform builds the store link itself. Keep measuring those as you do now.

## How to switch

1. Create one InstallTally link per campaign you want to tell apart. Name it after the ad, so the report reads like your ad account.
2. Connect read-only report access for Google Play and the App Store, so their reports import daily.
3. Put the new links into new ads, so live ads keep their history. Leave Branch links in invites, referrals and deep links.
4. After a few days, check each link's store results. A link that a store has not reported yet shows as unknown, not zero, so a slow report does not look like a dead campaign.

## Check it before you rely on it

Open each link from inside the app the ad runs in (for example Instagram) on an Android phone and an iPhone, and confirm it lands on the right store page. Compare the first week's numbers with the same campaigns in Play Console and App Store Connect. If a campaign is missing, the store may have folded small values into "Other" or not reported that day yet.

[Set up your first links](/docs/quickstart/), or read how [Google Play counts store-listing acquisitions](/guides/google-play-install-clicks-vs-acquisitions/) and [what App Store campaign data includes](/guides/app-store-campaign-measurement/).
