---
name: installtally-report
description: Use for InstallTally reports, ad performance, Meta Ads attribution, GA4 freshness, store installs, revenue, CPI and ROAS.
---

# Read an InstallTally report

Check the current company, project, product ID and production mode before interpreting data. Use the existing authorized InstallTally connection. Stop on a mismatch. Do not change connections, campaigns, budgets or schedules.

1. Call get_report for the requested inclusive since and until dates with test_mode false. Omit link_id for the first call so Paperclip includes store_results. Verify product_id and product_name. Read source_summary when available in MCP. The Paperclip REST tool exposes the underlying fields below.
2. Show separate rows for Google Play acquisitions, GA4 Android campaign first opens, App Store downloads, App Store proceeds and Google Play sales. Include each metric's own date range, units and completeness. Use the user's language. Mark missing values unknown. Never infer an outage or a zero from a missing row.
3. Use store_results.google_play and store_results.app_store for whole-app downloads. Check report_through, days[].incomplete for Play and days[].complete for Apple. Mark partial days and lower_bound counts. A campaign export can end on a different day.

## When Play is late

For each link_results entry read google_play.report_through and economics.android.first_opens, first_opens_through and first_opens_after_play, even when installs_source is store_report. Keep archived links separate from active links. GA4 covers tracked Android campaigns only. Never add first opens to Play installs or extrapolate them to iOS.

If first_opens_after_play is absent on an older server and GA4 extends beyond the campaign cutoff, call get_report again for the same product. Start at the later of the requested start and the day after the Play campaign cutoff. End at the earlier of the requested end and first_opens_through. Skip empty ranges. Match by link_id and use only economics.android.first_opens from this second response. If Play has no cutoff, report available GA4 coverage separately without claiming a gap count. If the new field is present but null, leave it unknown.

For example, with Play through May 10, GA4 through May 12 and 21 first opens for May 1–12, a May 11–12 query returning 12 means 12 provisional opens after Play. Keep Play installs and CPI unchanged. Never add 12 to 21.

## Revenue and decisions

Check store_results.app_store.revenue.proceeds_usd (after Apple fees) and store_results.google_play.sales.sales_usd (before Google fees) independently. Use each block's first_day, report_through and incomplete. The top-level revenue_status covers imported outcomes only. An unavailable status can coexist with store proceeds. Keep the two store amounts separate.

Use link_results[].economics.android or ios for campaign revenue, revenue_source, currency, roas_through, roas_status and roas. Report only matched ratios with their status and dates. Never infer campaign revenue from whole-app proceeds, overall_economics, first opens or trial starts. Check cpi_status and cpi_through. Flag unmatched platform spend separately. Withhold budget recommendations for incomplete, stale or mismatched periods.

## Production source and Apple attribution

Match the exact production product ID from the project against the report and the approved connection. A matching name or store ID alone is insufficient. Never substitute a local QA workspace or test link for a missing production connection. On a mismatch stop analysis, identify the affected source and report the access gap. Never use a missing legacy SDK as evidence of zero installs.

If get_report includes ios_postbacks, show visible groups separately by received_day (product-local receipt date), framework, network, source_identifier, conversion_type and window_index. These delayed Apple copies can repeat across windows. Keep downloads, redownloads and re-engagement separate. Groups below five are suppressed. An empty list means no visible groups. An absent field means coverage is unknown. Neither condition proves zero installs.

Never add postbacks to store downloads or use them as a denominator for CPI or quality installs. Never infer user identity, campaign revenue or ROAS from unsigned_values. Preserve existing store and campaign reporting when Apple copies are unavailable.
