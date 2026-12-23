import assert from 'node:assert/strict';
import { test } from 'node:test';
import { campaignTable, dailySpend, explain, linkPlace } from '../src/lib/campaign-links.js';

const link = (id, extra = {}) => ({ id, name: id, channel: 'meta', country: 'PL', ad: id, campaign_token: 'fp_' + id, created_at: '2026-12-12T09:00:00+00:00', test_mode: 0, archived: 0, ...extra });
const unknown = { status: 'not_in_report', report_through: '2026-12-09', missing: { reason: 'report_not_there_yet', link_created: '2026-12-12', first_spend: '2026-12-12', report_days: 0 } };
const unnamed = { status: 'not_in_report', report_through: '2026-12-14', missing: { reason: 'not_named', link_created: '2026-12-12', first_spend: '2026-12-12', report_days: 3 } };
const none = { cpi_status: 'no_platform_spend', roas_status: 'no_platform_spend', installs: null };
const spent = (spend, extra = {}) => ({ spend, currency: 'PLN', installs: null, cpi_status: 'installs_unknown', roas_status: 'revenue_unknown', ...extra });
const result = (id, { android = none, ios = none, play = unknown, apple = unnamed, unassigned = [] } = {}) => ({ link_id: id, google_play: play, app_store: apple, economics: { android, ios, unassigned_spend: unassigned } });
const day = (id, date, platform, spend) => ({ campaign: 'fp_' + id, day: date, platform, spend, currency: 'PLN', clicks: 3 });
const table = input => campaignTable({ labels: {}, spendRows: [], today: '2026-12-16', filtered: false, ...input });

test('links with ad spend become one short row each, the newest ads first', () => {
  const { rows, idle } = table({
    links: [link('old'), link('android'), link('ios')],
    labels: { ios: 'Three best ads' },
    results: [result('old'), result('android', { android: spent(91.03) }), result('ios', { ios: spent(134.74) })],
    spendRows: [day('android', '2026-12-12', 'android', 60), day('android', '2026-12-14', 'android', 31.03), day('ios', '2026-12-15', 'ios', 100), day('ios', '2026-12-16', 'ios', 34.74)]
  });
  assert.deepEqual(rows.map(row => [row.title, row.platform, row.ads, row.spend, row.installs, row.cpi, row.roas]), [
    ['Three best ads', 'iOS', 'since 15 Dec', '134.74 PLN', 'Not listed', null, null],
    ['android', 'Android', '12 Dec to 14 Dec', '91.03 PLN', 'Waiting', null, null]
  ]);
  assert.equal(rows[0].place, 'Meta, Poland');
  // Each row carries its own expected day: 12 Dec plus the week Google Play runs late.
  assert.deepEqual(rows.map(row => row.expected), [null, 'around 19 Dec']);
  assert.deepEqual(idle.map(item => item.title), ['old']);
});

test('reported numbers show their limits in the cell', () => {
  const reported = { status: 'reported', report_through: '2026-12-20' };
  const { rows, notes } = table({
    links: [link('a'), link('b'), link('c')],
    results: [
      result('a', { play: reported, android: spent(46, { installs: 10, cpi: 4.6, cpi_status: 'ok', roas: 0.5, roas_status: 'ok' }) }),
      result('b', { apple: reported, ios: spent(30, { installs: 12, installs_lower_bound: true, cpi: 2.5, cpi_status: 'at_most', roas: 0.123, roas_status: 'at_least' }) }),
      result('c', { play: reported, android: { ...none, installs: 1400 } })
    ],
    spendRows: [day('a', '2026-12-13', 'android', 46), day('b', '2026-12-12', 'ios', 30)]
  });
  assert.deepEqual(rows.map(row => [row.title, row.spend, row.installs, row.cpi, row.roas]), [
    ['a', '46.00 PLN', '10', '4.60 PLN', '50%'],
    ['b', '30.00 PLN', 'at least 12', 'at most 2.50 PLN', 'at least 12%'],
    ['c', null, '1,400', null, null]
  ]);
  assert.deepEqual(notes, []);
});

test('the reasons appear once below the table, with the expected day for Google Play', () => {
  const { notes } = table({
    links: [link('a'), link('b'), link('c')],
    results: [result('a', { android: spent(10) }), result('b', { android: spent(20) }), result('c', { ios: spent(30) })],
    spendRows: [day('a', '2026-12-12', 'android', 10), day('b', '2026-12-15', 'android', 20), day('c', '2026-12-15', 'ios', 30)]
  });
  assert.deepEqual(notes.map(note => note.term), ['Google Play', 'App Store', 'ROAS']);
  assert.match(notes[0].text, /about 7 days late/);
  assert.match(notes[0].text, /small campaigns/, 'An expected day always comes with the size limit');
  assert.match(notes[1].action, /App Store Connect/);
});

test('a stale or missing report never promises a day', () => {
  const stale = { ...unknown, report_through: '2026-11-20' };
  const input = play => ({ links: [link('a')], results: [result('a', { play, android: spent(10) })], spendRows: [day('a', '2026-12-12', 'android', 10)] });
  assert.equal(table(input(stale)).rows[0].expected, null);
  assert.doesNotMatch(table(input(stale)).notes[0].text, /late/);
  const { rows, notes } = table(input({ status: 'no_report', report_through: null }));
  assert.equal(rows[0].installs, 'No report');
  assert.doesNotMatch(notes[0].text, /around|late/);
});

test('a report that cannot name campaigns or misses the dates says so instead of blaming size', () => {
  const apple = { status: 'not_in_report', report_through: '2026-12-14', missing: { reason: 'no_campaign_report', link_created: '2026-12-12', first_spend: '2026-12-12', report_days: 0 } };
  const { rows, notes } = table({ links: [link('a')], results: [result('a', { apple, ios: spent(10) })], spendRows: [day('a', '2026-12-12', 'ios', 10)] });
  assert.equal(rows[0].installs, 'No report');
  assert.match(notes[0].text, /Connect the detailed Downloads report/);
  assert.equal(notes.filter(note => note.term === 'App Store').length, 1);
});

test('spend without a platform, mixed currencies, test links and archived links stay visible', () => {
  const { rows, idle, test: tests, archived } = table({
    links: [link('a'), link('b'), link('t', { test_mode: 1 }), link('gone', { archived: 1 }), link('kept', { archived: 1 })],
    results: [
      result('a', { unassigned: [{ currency: 'USD', spend: 4 }] }),
      result('b', { android: { ...spent(null), currency: null, cpi_status: 'mixed_currencies', roas_status: 'mixed_currencies' } }),
      result('gone'), result('kept', { ios: spent(8) })
    ],
    spendRows: [day('a', '2026-12-13', '', 4), day('b', '2026-12-12', 'android', 1), day('kept', '2026-12-01', 'ios', 8)]
  });
  assert.deepEqual(rows.map(row => [row.title, row.platform, row.spend, row.archived]), [
    ['a', 'Not set', '4.00 USD', false], ['b', 'Android', 'Several currencies', false], ['kept', 'iOS', '8.00 PLN', true]
  ]);
  assert.deepEqual(idle, []);
  assert.deepEqual([tests.map(i => i.id), archived.map(i => i.id)], [['t'], ['gone']]);
});

test('place names are readable and unknown values stay as typed', () => {
  assert.equal(linkPlace({ channel: 'tiktok', country: 'US' }), 'TikTok, United States');
  assert.equal(linkPlace({ channel: 'newsletter', country: 'ZZ' }), 'newsletter, ZZ');
});

test('the link page explains a result once and does not repeat the ad spend', () => {
  const waiting = explain(spent(12.5), unknown, 'google_play', '2026-12-16');
  assert.deepEqual(waiting.map(line => line.term), ['Waiting for Google Play', 'ROAS']);
  assert.match(waiting[1].text, /Google Play does not report revenue per campaign/);
  assert.match(explain(spent(12.5), unnamed, 'app_store', '2026-12-16')[1].text, /Apple reports campaign revenue only for larger campaigns/);
  assert.deepEqual(explain(none, unknown, 'google_play', '2026-12-16').map(line => line.term), ['Waiting for Google Play']);
  assert.equal(explain(spent(5), { status: 'no_report' }, 'google_play', '2026-12-16')[0].term, 'No Google Play report yet');
});

test('the link page says what each ratio was divided by', () => {
  const store = { status: 'reported', report_through: '2026-12-20', lower_bound: true, granularities: ['WEEKLY', 'MONTHLY'] };
  const lines = explain(spent(40, { installs: 12, cpi: 2.5, cpi_spend: 30, cpi_through: '2026-12-13', cpi_status: 'at_most', revenue: 3.69, revenue_usd: 1, exchange_rate: 3.69, roas: .12, roas_through: '2026-12-13', roas_status: 'at_least', trial_starts: 1, paid_starts: 2 }), store, 'app_store', '2026-12-16');
  assert.deepEqual(lines.map(line => `${line.term}: ${line.text}`), [
    'Installs: First-time downloads from weekly and monthly App Store reports. Apple hides some small counts, so the real number can be higher.',
    'CPI: 30.00 PLN spent through 13 Dec, divided by the installs reported for those days. The real cost may be lower.',
    'ROAS: 3.69 PLN of App Store proceeds through 13 Dec, converted from 1.00 USD. The real figure may be higher.',
    'Trials: 1 trial start and 2 paid starts reported by Apple.'
  ]);
});

test('a return from RevenueCat names its source and says it can be too low', () => {
  const store = { status: 'reported', report_through: '2026-12-12', first_day: '2026-12-12', last_day: '2026-12-12' };
  const lines = explain(spent(40, { revenue: 32.5, revenue_source: 'revenuecat_connection', roas: .8125, roas_through: '2026-12-15', roas_status: 'at_least' }), store, 'google_play', '2026-12-16');
  assert.equal(lines.at(-1).text, '32.50 PLN of Google Play proceeds through 15 Dec, from RevenueCat. Purchases without the campaign in RevenueCat are missing, so the real figure may be higher.');
});

test('several ads of one campaign make one spend row a day, under its readable name', () => {
  const rows = dailySpend([day('a', '2026-12-15', 'ios', 37.01), day('a', '2026-12-15', 'ios', 38.32), day('a', '2026-12-16', 'ios', 8), { ...day('x', '2026-12-16', '', 1), campaign: 'typed by hand', clicks: null, source: 'sheet' }].map(row => ({ source: 'meta_ads', ...row })), [link('a')], { a: 'Best ads' });
  assert.deepEqual(rows.map(row => [row.day, row.campaign, row.platform, Number(row.spend.toFixed(2)), row.clicks, row.source]), [
    ['2026-12-16', 'Best ads', 'iOS', 8, 3, 'Meta Ads'], ['2026-12-16', 'typed by hand', 'Not set', 1, null, 'sheet'], ['2026-12-15', 'Best ads', 'iOS', 75.33, 6, 'Meta Ads']
  ]);
});

test('a campaign that Apple does not list yet still shows its App Store page views', () => {
  const views = { page_views: 1079, impressions: 6, first_period: '2026-12-12', report_through: '2026-12-14', lower_bound: true };
  const listed = { status: 'reported', report_through: '2026-12-20', store_views: views };
  const input = {
    links: [link('a'), link('b'), link('c'), link('d'), link('e')],
    results: [
      result('a', { apple: { ...unnamed, store_views: views }, ios: spent(79) }),
      result('b', { apple: { ...unnamed, store_views: null }, ios: spent(60) }),
      result('c', { apple: listed, ios: spent(40, { installs: 12, installs_lower_bound: true }) }),
      result('d', { apple: { ...unnamed, store_views: { ...views, page_views: 1 } } }),
      result('e', { apple: { ...unnamed, store_views: { ...views, page_views: null } } })
    ]
  };
  const { rows, idle } = table(input);
  assert.deepEqual(rows.map(row => [row.title, row.installs, row.detail]), [
    ['a', 'Not listed', 'at least 1,079 page views'], ['b', 'Not listed', null], ['c', 'at least 12', null], ['d', 'Not listed', 'at least 1 page view']]);
  assert.deepEqual(idle.map(item => item.title), ['e'], 'a link people used is not idle, and impressions alone prove nothing');

  const line = { term: 'App Store page views', text: 'At least 1,079 through 14 Dec. A page view is not an install.' };
  assert.deepEqual(explain(input.results[0].economics.ios, input.results[0].app_store, 'app_store', '2026-12-16')[0], line);
  assert.deepEqual(explain(input.results[2].economics.ios, listed, 'app_store', '2026-12-16').filter(item => item.term === line.term), [line]);
  assert.ok(!explain(input.results[1].economics.ios, input.results[1].app_store, 'app_store', '2026-12-16').some(item => item.term === line.term));
});

test('downloads added from App Store Connect give a cost and say that they include redownloads', () => {
  const file = spent(79, { installs: 19, installs_source: 'campaigns_file', cpi: 3.5511, cpi_spend: 67.47, cpi_through: '2026-12-14', cpi_status: 'ok', revenue: 7.2, revenue_usd: 2, exchange_rate: 3.6, revenue_source: 'campaigns_file', roas: .1067, roas_through: '2026-12-14', roas_status: 'ok' });
  const views = { page_views: 101, impressions: 6, first_period: '2026-12-12', report_through: '2026-12-14', lower_bound: true };
  const apple = { ...unnamed, store_views: views };
  const { rows, notes } = table({ links: [link('a'), link('b')], results: [result('a', { ios: file, apple }), result('b', { ios: { ...none, installs: 5, installs_source: 'campaigns_file' } })] });
  assert.deepEqual(rows.map(row => [row.title, row.installs, row.detail, row.cpi, row.roas]), [['a', '19', 'through 14 Dec', '3.55 PLN', '11%'], ['b', '5', null, null, null]]);
  assert.deepEqual(notes, [{ term: 'App Store', text: 'Installs from your App Store Connect file include redownloads.', action: 'Add a newer file', page: 'app-store-campaigns' }]);
  assert.deepEqual(explain(file, apple, 'app_store', '2026-12-16').slice(1).map(line => `${line.term}: ${line.text}`), [
    'Installs: Total downloads through 14 Dec from your App Store Connect file. They include redownloads.',
    'CPI: 67.47 PLN spent through 14 Dec, divided by the installs reported for those days.',
    'ROAS: 7.20 PLN of App Store proceeds through 14 Dec, converted from 2.00 USD, from your App Store Connect file.'
  ]);
});

test('the App Store note offers to add the downloads that Apple leaves out of its reports', () => {
  const { notes } = table({ links: [link('a'), link('b')], results: [result('a', { ios: spent(30) }), result('b', { ios: spent(9, { installs: 7, installs_source: 'campaigns_file' }) })] });
  const apple = notes.filter(note => note.term === 'App Store');
  assert.equal(apple.length, 1, 'one note per store, with one thing to do');
  assert.equal(apple[0].text, 'Apple leaves out campaigns with only a few downloads a day. A bigger campaign appears here by itself, sometimes the next day. Installs you added from a file include redownloads.');
  const [unlisted] = explain(spent(30), unnamed, 'app_store', '2026-12-16');
  assert.deepEqual([unlisted.term, unlisted.text], ['Not listed by the App Store', 'The campaign is too small for Apple’s report, or it brought no installs. With more downloads it appears here by itself.']);
  assert.doesNotMatch(explain(spent(30), { ...unnamed }, 'google_play', '2026-12-16')[0].text, /Apple|by itself/);
  assert.equal(apple[0].action, 'Add downloads from App Store Connect');
});

test('first opens from Google Analytics stand in for Google Play and say so', () => {
  const opened = spent(150, { installs: 20, installs_source: 'google_analytics', cpi: 5, cpi_spend: 100, cpi_through: '2026-12-15', cpi_status: 'early', first_opens: 20, first_opens_through: '2026-12-15' });
  const { rows, notes, idle } = table({
    links: [link('a'), link('b'), link('c')],
    results: [result('a', { android: opened }), result('b', { android: spent(20) }), result('c', { android: { ...none, installs: 3, installs_source: 'google_analytics', cpi_through: null } })],
    spendRows: [day('a', '2026-12-14', 'android', 150), day('b', '2026-12-15', 'android', 20)]
  });
  assert.deepEqual(rows.map(row => [row.title, row.installs, row.expected, row.detail, row.cpi]), [
    ['b', 'Waiting', 'around 19 Dec', null, null], ['a', '20', null, 'first opens through 15 Dec', 'about 5.00 PLN'], ['c', '3', null, 'first opens', null]]);
  assert.deepEqual(idle, []);
  assert.deepEqual(notes.filter(note => note.term === 'Google Analytics'), [{ term: 'Google Analytics', text: 'First opens are an early count. Google Play’s installs replace them if its report lists the campaign.' }]);
  assert.deepEqual(explain(opened, unknown, 'google_play', '2026-12-16').map(item => `${item.term}: ${item.text}`).slice(0, 2), [
    'Installs: First opens counted by Google Analytics through 15 Dec. Google Play’s installs replace them if its report lists the campaign.',
    'CPI: 100.00 PLN spent through 15 Dec, divided by those first opens.']);
  assert.equal(explain(opened, unnamed, 'google_play', '2026-12-16')[0].text, 'First opens counted by Google Analytics through 15 Dec. Google Play does not list this campaign for these dates.');
});

test('once Google Play reports a link, its number leads and the first opens stay beside it', () => {
  const store = { status: 'reported', report_through: '2026-12-12', first_day: '2026-12-12', last_day: '2026-12-12' };
  const item = spent(90, { installs: 10, installs_source: 'store_report', cpi: 3, cpi_spend: 30, cpi_through: '2026-12-12', cpi_status: 'ok', first_opens: 21, first_opens_through: '2026-12-15' });
  const { rows, notes } = table({ links: [link('a')], results: [result('a', { play: store, android: item })] });
  assert.deepEqual([rows[0].installs, rows[0].detail, rows[0].cpi], ['10', null, '3.00 PLN']);
  assert.ok(!notes.some(note => note.term === 'Google Analytics'));
  assert.deepEqual(explain(item, store, 'google_play', '2026-12-16')[1], { term: 'Google Analytics', text: '21 first opens through 15 Dec. They are not added to the installs.' });
});

test('a later GA4 count does not inflate Play installs', () => {
  const play = { status: 'reported', report_through: '2026-12-11' };
  const android = spent(63, { installs: 7, installs_source: 'store_report', first_opens: 16, first_opens_after_play: 8, first_opens_through: '2026-12-15' });
  const { rows } = table({ links: [link('a')], results: [result('a', { play, android })], today: '2026-12-16' });
  assert.equal(rows[0].installs, '7');
  assert.equal(rows[0].detail, 'Play through 11 Dec. GA4 recorded 8 first opens after that through 15 Dec.');
});

test('a late Google Play report offers Google Analytics only to someone who can connect it', () => {
  const input = { links: [link('a'), link('b')], results: [result('a', { android: spent(10) }), result('b', { ios: spent(9) })], spendRows: [day('a', '2026-12-12', 'android', 10)] };
  const play = (extra = {}) => table({ ...input, ...extra }).notes.find(note => note.term === 'Google Play');
  assert.deepEqual([play().action, play().page], [undefined, undefined]);
  assert.deepEqual([play({ offerAnalytics: true }).action, play({ offerAnalytics: true }).page], ['See an early count with Google Analytics', 'google-analytics']);
  assert.equal(table(input).notes.find(note => note.term === 'App Store').page, 'app-store-campaigns');
});

test('RevenueCat attributes an explicitly matched iOS purchase to the App Store', () => {
  const values = { revenue: 10, currency: 'USD', roas_status: 'at_least', roas_through: '2026-12-17', revenue_source: 'revenuecat_connection' };
  const notes = explain(values, null, 'app_store', '2026-12-18');
  assert.match(notes.find(n => n.term === 'ROAS').text, /App Store proceeds.*RevenueCat/);
});
