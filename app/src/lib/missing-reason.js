import { shortDay } from './connections.js';

const STORES = { google_play: 'Google Play', app_store: 'the App Store' };

/**
 * Explain why a store report has no row for a campaign link.
 * The count stays unknown in every case.
 * @param {any} result One store's part of a link result with status not_in_report.
 * @param {'google_play' | 'app_store'} store
 * @param {string} [today]
 * @returns {{ title: string, detail: string }}
 */
export function missingReason(result, store, today = new Date().toISOString().slice(0, 10)) {
  const name = STORES[store];
  const through = result.report_through, until = through && shortDay(through, today);
  const missing = result.missing;
  switch (missing?.reason) {
    case 'report_not_there_yet':
      return {
        title: `Waiting for ${name}`,
        detail: !through
          ? 'The detailed Downloads report is connected, but nothing has been imported from it yet.'
          : missing.link_created > through
            ? `The report ends on ${until}. This link was created on ${shortDay(missing.link_created, today)}.`
            : `The report ends on ${until}, before the dates you selected.`
      };
    case 'report_before_spend':
      return {
        title: `Not listed by ${name} yet`,
        detail: `The report ends on ${until}, before the first imported ad spend on ${shortDay(missing.first_spend, today)}.`
      };
    case 'not_named':
      return {
        title: `Not listed by ${name}`,
        detail: store === 'app_store'
          ? 'The campaign is too small for Apple’s report, or it brought no installs. With more downloads it appears here by itself.'
          : 'The campaign may be too small to show, or it brought no installs.'
      };
    case 'no_report_days':
      return {
        title: 'No report for these dates',
        detail: store === 'app_store'
          ? 'No report fits entirely within the dates you selected. Choose a wider range.'
          : 'The report has no rows for the dates you selected.'
      };
    case 'no_campaign_report':
      return {
        title: 'This report has no campaigns',
        detail: 'The connected App Store report does not list campaigns. Connect the detailed Downloads report.'
      };
    case 'outside_date_range':
      return { title: 'Link is newer than these dates', detail: `This link was created on ${shortDay(missing.link_created, today)}. Choose later dates.` };
    default:
      return { title: 'Not listed yet', detail: `The report ends on ${until}.` };
  }
}
