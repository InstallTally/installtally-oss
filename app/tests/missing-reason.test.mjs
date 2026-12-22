import assert from 'node:assert/strict';
import { test } from 'node:test';
import { missingReason as reasonFor } from '../src/lib/missing-reason.js';
const missingReason = (result, store) => reasonFor(result, store, '2026-12-16');

const missing = (reason, extra = {}) => ({
  report_through: '2026-12-08',
  missing: { reason, link_created: '2026-12-12', first_spend: null, report_days: 0, ...extra }
});

test('a report that has not reached the link reads as waiting', () => {
  const { title, detail } = missingReason(missing('report_not_there_yet'), 'google_play');
  assert.equal(title, 'Waiting for Google Play');
  assert.equal(detail, 'The report ends on 8 Dec. This link was created on 12 Dec.');
  assert.equal(missingReason(missing('report_not_there_yet'), 'app_store').title, 'Waiting for the App Store');
});

test('waiting for later dates does not claim the link is new', () => {
  const { detail } = missingReason(missing('report_not_there_yet', { link_created: '2026-12-01' }), 'google_play');
  assert.equal(detail, 'The report ends on 8 Dec, before the dates you selected.');
});

test('a connected report with nothing imported yet has no end date to show', () => {
  const { title, detail } = missingReason({ ...missing('report_not_there_yet'), report_through: null }, 'app_store');
  assert.equal(title, 'Waiting for the App Store');
  assert.equal(detail, 'The detailed Downloads report is connected, but nothing has been imported from it yet.');
});

test('spend after the report ends is a possible cause, not a certain one', () => {
  const { title, detail } = missingReason(missing('report_before_spend', { link_created: '2026-12-01', first_spend: '2026-12-15', report_days: 8 }), 'google_play');
  assert.equal(title, 'Not listed by Google Play yet');
  assert.equal(detail, 'The report ends on 8 Dec, before the first imported ad spend on 15 Dec.');
});

test('a link the store does not list stays unknown and says why', () => {
  const play = missingReason(missing('not_named', { report_days: 5 }), 'google_play');
  assert.equal(play.title, 'Not listed by Google Play');
  assert.equal(play.detail, 'The campaign may be too small to show, or it brought no installs.');
  const apple = missingReason(missing('not_named', { report_days: 1 }), 'app_store');
  assert.equal(apple.title, 'Not listed by the App Store');
  // The counted days may already come from weekly or monthly reports.
  assert.doesNotMatch(apple.detail, /weekly|monthly/i);
});

test('date range problems are not blamed on the store', () => {
  assert.equal(missingReason(missing('outside_date_range'), 'google_play').detail, 'This link was created on 12 Dec. Choose later dates.');
  assert.equal(missingReason(missing('no_report_days'), 'google_play').detail, 'The report has no rows for the dates you selected.');
  assert.equal(missingReason(missing('no_report_days'), 'app_store').detail, 'No report fits entirely within the dates you selected. Choose a wider range.');
});

test('a report type without campaigns says what to connect instead', () => {
  const { title, detail } = missingReason(missing('no_campaign_report'), 'app_store');
  assert.equal(title, 'This report has no campaigns');
  assert.equal(detail, 'The connected App Store report does not list campaigns. Connect the detailed Downloads report.');
});

test('an older API answer without a reason keeps the previous wording', () => {
  assert.deepEqual(missingReason({ report_through: '2026-12-08' }, 'google_play'), {
    title: 'Not listed yet', detail: 'The report ends on 8 Dec.'
  });
});
