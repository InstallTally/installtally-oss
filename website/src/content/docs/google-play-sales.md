---
title: Show Google Play sales next to your installs
description: Optional import of what your Android app sold on Google Play. What the total covers, which permission it needs and what InstallTally keeps.
section: docs
order: 7
---

InstallTally can show what your app sold on Google Play: one total in US dollars for the dates you choose. The import is optional and off until a workspace owner turns it on.

**New:** no live app has used this import yet. We built it from Google's documentation and tested it with made-up files, so compare the first total with the **Estimated sales** report in Play Console.

## Turn it on

Connect your [Google Play reports](/docs/google-play/) first. Sales use the same service account, with one more permission.

1. Open your app in InstallTally. In the Google Play reports section, choose **Google Play sales**. The page shows the email of the service account.
2. In Play Console, open Users and permissions and choose that email.
3. Under Account permissions, select **View financial data, orders, and cancellation data survey responses** and save. Google gives this permission for every app in your developer account.
4. Go back to InstallTally and choose **Turn on sales**.

InstallTally checks the permission first. A new permission may not work right away, so try again later if Google refuses.

## What the total means

The total is not your payout. Google's fee is not taken off. Tax is left out and refunds are subtracted. Other currencies are converted to dollars at the latest rate that Poland's central bank (NBP) had published by the day of the order.

The total covers everyone who bought on these days, including people who installed the app long ago. Google's file does not say when a buyer installed the app, so the total cannot show whether your ads paid off. InstallTally does not divide it by ad spend.

A day appears about eight days later, because Google can take [up to seven days](https://support.google.com/googleplay/android-developer/answer/6135870?hl=en) to add an order. The first import reads this month and the two before it.

Some orders can be missing from the total: those in a currency without an exchange rate, and those with a status InstallTally does not know. The page then says so. A late refund can change a day you have already seen.

For AI assistants and developers: `get_report` returns the total in `store_results.google_play.sales`.

## What InstallTally keeps

The permission lets InstallTally read the financial data of every app in your developer account. InstallTally opens only the monthly sales file, which lists every order in the account. It saves daily totals for the connected app: the amount per currency and the number of orders and refunds. It does not save order numbers, countries, addresses or sales of other apps.

Everyone who can read the app's reports can see the total, including connected AI assistants and API keys.

## Turn it off

**Turn off and delete sales** stops the import and deletes the totals from the database. [Backups](/docs/security/) can hold a copy until they expire. To end access at Google, remove the permission in Play Console.
