---
title: Security and data
description: Where InstallTally stores your data, what it holds, who can read it, how keys are protected, and which certificates and documents do not exist yet.
section: docs
order: 8
---

This page covers the hosted service at installtally.com. Facts were checked on 17 December 2026.

| Question | Answer |
|---|---|
| Where is the data? | In California, United States. The database runs on Railway, in its US West region. |
| Who runs the service? | MYMOBI Roman Barzyczak, Kraków, Poland. [Full details](/privacy/) |
| Which companies does it rely on? | Railway for hosting and Google for sign-in. |
| Does your app send us data? | No, unless you turn on referral mode, described below. Otherwise there is no InstallTally code in your app. |
| Do you record individual clicks or installs? | No, unless you turn on referral mode. If you import ad spend, we store daily click totals per ad. |
| Do you hold SOC 2 or ISO 27001? | No. |
| Which terms apply? | The [Terms of Service](/terms/). |
| Is there a data processing agreement? | Not yet. Write to [hello@installtally.com](mailto:hello@installtally.com) if you need one before you start. |

## What we store

- **Your account:** the identifier and your email address, which Google gives us when you sign in, your workspaces and your role in each. We also keep your choice about news by email.
- **Your apps and links:** store IDs, campaign names and link settings.
- **Store reports:** totals from Google Play and the App Store, including App Store purchases and subscriptions. They contain counts, amounts, countries, traffic sources and campaign tags, with no list of people.
- **Google Play sales:** daily totals per currency, if you turn them on. We do not keep order numbers, countries or addresses.
- **First opens:** a count per campaign link and day, if you connect Google Analytics.
- **Ad spend:** spend and clicks per ad and day, if you connect Meta Ads or import costs.
- **Proceeds:** an amount per campaign link and day, if you connect RevenueCat.
- **Keys:** the store keys, the Google Analytics keys or tokens, the Meta tokens and the RevenueCat keys you save. They are encrypted before they reach the database.

An app owner can choose the optional referral mode, which records individual clicks and installs, each install with an ID created for it in the app. It is off unless you select it, and [the privacy page explains the difference](/privacy/).

## Who can read it

Every report, import and link setting needs a signed-in account, an authorized AI connection or an API key (see the end of this page). Workspaces have owner, editor and viewer roles. You can revoke each AI connection separately.

All customers share one database, and every request is checked against its workspace. MYMOBI, which runs the service, can open that database to operate and repair it.

Campaign links are public. Anyone who has one can open it, and it only redirects to your store page.

## How keys are protected

Saved keys use authenticated encryption (AES-GCM), and the encryption keys are kept outside the database. InstallTally never shows a saved key again, in the panel or through MCP.

- **[Google Play](/docs/google-play/)** needs a service account that can read reports. Google grants that access for your whole developer account, not for one app. InstallTally downloads only the acquisition reports of the app you connect. If you [turn on sales](/docs/google-play-sales/), it also reads the account's monthly sales file. That file lists the orders of all your apps, and we keep only daily totals for the app you connected.
- **[Google Analytics](/docs/google-analytics/)** is optional and needs the Viewer role on one property. InstallTally asks for a single report: new Android users per day for your campaign links. If you connect with **Continue with Google** instead of a service account, Google's permission is read-only and covers every Analytics property your Google account can open. InstallTally lists them so you can pick one, then reads only that one.
- **[App Store](/docs/app-store/)** needs a key that can read reports.
- **[Meta Ads](/docs/meta-ads/)** needs read access to ads. It cannot change them.
- **[RevenueCat](/docs/revenuecat/)** is optional and needs a secret key that can read charts. That access covers every chart of the project. InstallTally requests campaign proceeds for Google Play on Android and, with explicit owner permission, the App Store on iOS. The key cannot change anything.

Disconnecting a source removes its key from InstallTally. Revoke it at Google, Apple, Meta or RevenueCat as well, because older backups can still hold the encrypted copy.

## Backups and deletion

The service keeps a daily copy for seven days and a weekly copy for five weeks. These copies sit on the same disk as the database. They let us undo a mistake or a faulty release, but if the disk is lost, they are lost too. Keep your own copy of any file you import.

To delete your data, write to [hello@installtally.com](mailto:hello@installtally.com) and name the workspace. We check that you manage it first. Scheduled copies expire as described above. Copies made by hand before a release have no expiry date, so ask about them in the same email.

## Logs

InstallTally does not write visitor IP addresses to its database and keeps no access log of its own. Railway, which hosts the service, still handles each request and may log it under its own rules.

## API keys

A workspace owner can create keys for the [REST API](/docs/api/), read-only or with write access. A key covers every app in that workspace, so keep it in a secret store and out of apps, links, screenshots and repositories.

We store only a fingerprint (hash) of the key and its last four characters, so nobody can read it back. It stops working after one year, when you revoke it, or when the person who created it leaves the workspace.

If you created your key in the panel, this last part does not apply to you. Before that was possible, we sent some workspaces a key ourselves. Those keys have full access and do not expire. To replace yours, write to [hello@installtally.com](mailto:hello@installtally.com).
