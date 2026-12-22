---
title: "Google Play clicks are not acquisitions"
description: "Understand why Google Play install-button clicks and completed acquisitions are different, and how to avoid misleading app campaign reports."
section: guides
order: 21
---

A click on Google Play's install button is not proof of a completed installation. Keep the reporting metric attached to every imported count.

## Use the right report

Google's current store-listing performance reporting distinguishes install/open/pre-registration interactions from acquisition outcomes. Acquisition metrics are available through other reporting surfaces and exports. Check the report's current column definitions before mapping anything into an installs field.

See [Google Play's store performance documentation](https://support.google.com/googleplay/android-developer/answer/9859173?hl=en) and [downloadable report formats](https://support.google.com/googleplay/android-developer/answer/6135870).

## What to verify before importing

- The package name belongs to the product in this workspace.
- The column measures acquisitions rather than button clicks or visits.
- Dates and the provider's time zone match the comparison.
- Campaign dimensions are actually included and have adequate coverage.
- Missing, withheld and “other” values are handled explicitly.
- Different report breakdowns are not added as if they were disjoint populations.

## How InstallTally handles this today

Once you connect report access, InstallTally downloads Google Play's acquisition export every day. This has run for one live app since early November 2026. It reads the acquisition columns and never counts a click column as an install. [Set up Google Play](/docs/google-play/).

Google groups small campaigns under “Other”, and no InstallTally link has had its own row in an imported Play report yet. One larger campaign is more likely to be listed than several small ones.

You can also import counts yourself. InstallTally takes your `installs` number as it is and cannot tell whether the column meant installs or clicks, so check that first.

A campaign link only carries tags. It does not prove that an install happened.

[Review the import contract](/docs/api/) and [measurement definitions](/docs/measurement/).

