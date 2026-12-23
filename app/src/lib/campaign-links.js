import { shortDay } from './connections.js';
import { missingReason } from './missing-reason.js';

/** @typedef {{term:string, text:string, action?:string, page?:'app-store-campaigns'|'google-analytics'}} Note */
/** @typedef {{id:string, title:string, place:string, created:string}} Item */
/** @typedef {Item & {key:string, archived:boolean, platform:string, ads:string|null, expected:string|null, detail:string|null, spend:string|null, installs:string|null, cpi:string|null, roas:string|null}} Row */

const CHANNELS = /** @type {Record<string,string>} */ ({ meta: 'Meta', facebook: 'Facebook', instagram: 'Instagram', google: 'Google', tiktok: 'TikTok', apple: 'Apple', x: 'X', linkedin: 'LinkedIn', reddit: 'Reddit', youtube: 'YouTube' });
const PLATFORMS = /** @type {const} */ ([['android', 'Android', 'google_play'], ['ios', 'iOS', 'app_store']]);
const WAITING = ['report_not_there_yet', 'report_before_spend'];
const DAY = 86_400_000;

const number = (/** @type {number} */ value) => new Intl.NumberFormat('en').format(value);
export const money = (/** @type {number} */ value, /** @type {string} */ currency) => `${new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value)} ${currency}`;
export const percent = (/** @type {number} */ ratio) => new Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 0 }).format(ratio);
const daysBetween = (/** @type {string} */ from, /** @type {string} */ to) => Math.round((Date.parse(to) - Date.parse(from)) / DAY);
const addDays = (/** @type {string} */ day, /** @type {number} */ days) => new Date(Date.parse(day) + days * DAY).toISOString().slice(0, 10);

/** Where the link is used, in words: "Meta, Poland". @param {{channel:string, country:string}} link */
export function linkPlace({ channel, country }) {
  let region = country;
  try { region = new Intl.DisplayNames('en', { type: 'region' }).of(country) ?? country; } catch { /* Keep the code as typed. */ }
  return `${CHANNELS[channel.toLowerCase()] ?? channel}, ${region.startsWith('Unknown') ? country : region}`;
}

/** The days with ad spend. @param {string[]} days @param {string} today @param {boolean} filtered */
export function adDays(days, today, filtered) {
  if (!days.length) return null;
  const sorted = [...days].sort(), first = sorted[0], last = sorted[sorted.length - 1];
  if (!filtered && daysBetween(last, today) <= 1) return `since ${shortDay(first, today)}`;
  return first === last ? `on ${shortDay(first, today)}` : `${shortDay(first, today)} to ${shortDay(last, today)}`;
}

/** How late Google Play runs today; null when it is too late to be the usual delay. @param {any} store @param {string} today */
function playDelay(store, today) {
  const days = store.report_through ? daysBetween(store.report_through, today) : 0;
  return days > 0 && days <= 14 ? days : null;
}
/** When the first installs should show up. Only Google Play is regular enough to say. @param {any} store @param {string} provider @param {string} today */
function expectedDay(store, provider, today) {
  if (provider !== 'google_play' || !WAITING.includes(store.missing?.reason) || !store.missing.first_spend) return null;
  const delay = playDelay(store, today);
  return delay ? `around ${shortDay(addDays(store.missing.first_spend, delay), today)}` : null;
}

const plural = (/** @type {number} */ count, /** @type {string} */ one, /** @type {string} */ many) => `${number(count)} ${count === 1 ? one : many}`;
/** Visits to the App Store page that Apple ties to this link: an early sign of life, never an install. @param {any} store @returns {number|null} */
const pageViews = store => store?.store_views?.page_views ?? null;
/** Downloads that a person added from App Store Connect, because Apple's reports left them out. @param {any} economics */
export const fromFile = economics => economics?.installs_source === 'campaigns_file';
/** Android first opens that stand in until Google Play lists the link. @param {any} economics */
const fromAnalytics = economics => economics?.installs_source === 'google_analytics';
/** The link has a count from the store or from a source that stands in for it. @param {any} economics @param {any} store */
export const hasCount = (economics, store) => store?.status === 'reported' || fromFile(economics) || fromAnalytics(economics);

/** Cost and result of one link on one platform, as short cell texts; null means unknown. @param {any} economics @param {any} store */
export function platformCells(economics, store) {
  const reason = store?.missing?.reason;
  return {
    spend: economics.cpi_status === 'mixed_currencies' ? 'Several currencies' : economics.spend == null ? null : money(economics.spend, economics.currency),
    installs: hasCount(economics, store) && economics.installs != null ? `${economics.installs_lower_bound ? 'at least ' : ''}${number(economics.installs)}`
      : !store || store.status === 'no_report' || !reason ? 'No report'
        : WAITING.includes(reason) ? 'Waiting' : reason === 'not_named' ? 'Not listed' : 'No report',
    cpi: economics.cpi == null ? null : `${economics.cpi_status === 'at_most' ? 'at most ' : economics.cpi_status === 'early' ? 'about ' : ''}${money(economics.cpi, economics.currency)}`,
    roas: economics.roas == null ? null : `${economics.roas_status === 'at_least' ? 'at least ' : ''}${percent(economics.roas)}`
  };
}

/** Full sentences behind the numbers of one link on one platform. @param {any} e @param {any} store @param {'google_play'|'app_store'} provider @param {string} today @returns {Note[]} */
export function explain(e, store, provider, today) {
  const lines = /** @type {Note[]} */ ([]), apple = provider === 'app_store', name = apple ? 'App Store' : 'Google Play', views = pageViews(store);
  if (views != null) lines.push({ term: 'App Store page views', text: `At least ${number(views)} through ${shortDay(store.store_views.report_through, today)}. A page view is not an install.` });
  if (fromFile(e)) lines.push({ term: 'Installs', text: `Total downloads${e.cpi_through ? ` through ${shortDay(e.cpi_through, today)}` : ''} from your App Store Connect file. They include redownloads.` });
  else if (fromAnalytics(e)) lines.push({ term: 'Installs', text: `First opens counted by Google Analytics through ${shortDay(e.first_opens_through, today)}. ${WAITING.includes(store?.missing?.reason) || store?.status === 'no_report' ? 'Google Play’s installs replace them if its report lists the campaign.' : 'Google Play does not list this campaign for these dates.'}` });
  else if (store?.status === 'reported') {
    const sources = (store.granularities ?? []).map((/** @type {string} */ value) => value.toLowerCase());
    lines.push({ term: 'Installs', text: apple
      ? `First-time downloads${sources.length ? ` from ${sources.join(' and ')} App Store reports` : ''}.${store.lower_bound ? ' Apple hides some small counts, so the real number can be higher.' : ''}`
      : `Store-listing acquisitions from ${shortDay(store.first_day, today)} to ${shortDay(store.last_day, today)}.` });
  } else if (store?.missing) { const why = missingReason(store, provider, today); lines.push({ term: why.title, text: why.detail }); }
  else lines.push({ term: `No ${name} report yet`, text: 'Installs are unknown until a report is imported.' });
  if (e?.first_opens != null && !fromAnalytics(e)) lines.push({ term: 'Google Analytics', text: `${plural(e.first_opens, 'first open', 'first opens')} through ${shortDay(e.first_opens_through, today)}. They are not added to the installs.` });
  if (!e || e.cpi_status === 'no_platform_spend') return lines;
  const part = e.cpi_spend == null ? '' : `${money(e.cpi_spend, e.currency)} spent through ${shortDay(e.cpi_through, today)}`;
  const cpi = /** @type {Record<string,string>} */ ({
    ok: `${part}, divided by the installs reported for those days.`,
    at_most: `${part}, divided by the installs reported for those days. The real cost may be lower.`,
    early: `${part}, divided by those first opens.`,
    no_installs: `${part}, and the store reports no installs.`,
    no_spend_in_reported_days: 'The store report ends before this spend starts.',
    mixed_currencies: 'Spend for this link is in more than one currency, so there is no single cost.'
  })[e.cpi_status];
  if (cpi) lines.push({ term: 'CPI', text: cpi });
  const revenue = e.revenue == null ? '' : money(e.revenue, e.currency), earned = e.roas_through ? shortDay(e.roas_through, today) : '';
  const converted = e.exchange_rate ? `, converted from ${money(e.revenue_usd, 'USD')}` : '';
  const roas = /** @type {Record<string,string>} */ ({
    ok: e.revenue_source === 'campaigns_file' ? `${revenue} of App Store proceeds through ${earned}${converted}, from your App Store Connect file.` : `${revenue} of revenue through ${earned}, from ${e.revenue_source}.`,
    at_least: e.revenue_source === 'revenuecat_connection'
      ? `${revenue} of ${name} proceeds through ${earned}, from RevenueCat. Purchases without the campaign in RevenueCat are missing, so the real figure may be higher.`
      : `${revenue} of App Store proceeds through ${earned}${converted}. The real figure may be higher.`,
    exchange_rate_unknown: e.revenue_usd == null ? '' : `${money(e.revenue_usd, 'USD')} of App Store proceeds, but no exchange rate to ${e.currency} for ${earned}.`,
    revenue_unknown: apple ? 'Apple reports campaign revenue only for larger campaigns.' : 'Google Play does not report revenue per campaign. You can import it yourself under Import data.',
    overlapping_revenue_sources: 'Revenue comes from more than one source. They may count the same purchases, so no return is shown.',
    currency_mismatch: 'Revenue and spend are in different currencies.',
    no_spend_in_revenue_days: 'Revenue days and spend days do not overlap.'
  })[e.roas_status];
  if (roas) lines.push({ term: 'ROAS', text: roas });
  if (e.trial_starts != null) lines.push({ term: 'Trials', text: `${plural(e.trial_starts, 'trial start', 'trial starts')} and ${plural(e.paid_starts ?? 0, 'paid start', 'paid starts')} reported by Apple.` });
  return lines;
}

/** Ad spend per day, campaign and platform: several ads of one campaign become one row, newest first. @param {any[]} spendRows @param {any[]} links @param {Record<string,string>} labels */
export function dailySpend(spendRows, links, labels) {
  const titles = new Map(links.flatMap(link => [link.name, link.campaign_token].map(key => [key, labels[link.id] ?? link.name])));
  const days = /** @type {Map<string,{day:string,campaign:string,platform:string,currency:string,source:string,spend:number,clicks:number|null}>} */ (new Map());
  for (const row of spendRows) {
    const platform = row.platform === 'android' ? 'Android' : row.platform === 'ios' ? 'iOS' : 'Not set';
    const key = JSON.stringify([row.day, row.campaign, platform, row.currency, row.source]), known = days.get(key);
    if (known) { known.spend += row.spend; known.clicks = known.clicks == null || row.clicks == null ? null : known.clicks + row.clicks; }
    else days.set(key, { day: row.day, campaign: titles.get(row.campaign) ?? row.campaign, platform, currency: row.currency, source: row.source === 'meta_ads' ? 'Meta Ads' : row.source, spend: row.spend, clicks: row.clicks ?? null });
  }
  return [...days.values()].sort((a, b) => b.day.localeCompare(a.day) || a.campaign.localeCompare(b.campaign) || a.platform.localeCompare(b.platform));
}

/**
 * Split campaign links into rows worth reading, with ad spend or a store result, and the rest.
 * Reasons for missing numbers are collected once per store instead of repeated in every row.
 * @param {{links:any[], results:any[], spendRows:any[], labels:Record<string,string>, today:string, filtered:boolean, offerAnalytics?:boolean}} input
 */
export function campaignTable({ links, results, spendRows, labels, today, filtered, offerAnalytics = false }) {
  const byLink = new Map(results.map(result => [result.link_id, result]));
  /** @type {Array<Row & {last:string, amount:number}>} */ const rows = [];
  const idle = /** @type {Item[]} */ ([]), tests = /** @type {Item[]} */ ([]), archived = /** @type {Item[]} */ ([]);
  const waiting = { google_play: /** @type {any[]} */ ([]), app_store: /** @type {any[]} */ ([]) };
  let files = false, early = false;
  for (const link of links) {
    const item = { id: link.id, title: labels[link.id] ?? link.name, place: linkPlace(link), created: shortDay(link.created_at.slice(0, 10), today) };
    if (link.test_mode) { tests.push(item); continue; }
    const result = byLink.get(link.id), before = rows.length;
    const spent = spendRows.filter(row => row.campaign === link.campaign_token || row.campaign === link.name);
    const add = (/** @type {string} */ platform, /** @type {string} */ name, /** @type {any} */ cells, /** @type {number} */ amount) => {
      const days = spent.filter(row => (row.platform || '') === platform).map(row => row.day);
      rows.push({ ...item, key: `${link.id}-${name}-${rows.length}`, archived: Boolean(link.archived), platform: name, ads: adDays(days, today, filtered), ...cells, last: days.sort().at(-1) ?? '', amount });
    };
    for (const [platform, name, store] of PLATFORMS) {
      const economics = result?.economics?.[platform];
      const added = fromFile(economics), opened = fromAnalytics(economics), listed = hasCount(economics, result?.[store]), views = pageViews(result?.[store]);
      if (!economics || (economics.cpi_status === 'no_platform_spend' && !listed && views == null)) continue;
      add(platform, name, { ...platformCells(economics, result[store]), expected: listed ? null : expectedDay(result[store], store, today),
        // A file ends before today's spend, so its last day explains the CPI next to it.
        detail: opened ? `first opens${economics.cpi_through ? ` through ${shortDay(economics.cpi_through, today)}` : ''}`
          : economics.first_opens_after_play ? `Play through ${shortDay(result[store].report_through, today)}. GA4 recorded ${plural(economics.first_opens_after_play, 'first open', 'first opens')} after that through ${shortDay(economics.first_opens_through, today)}.`
          : added ? (economics.cpi_through ? `through ${shortDay(economics.cpi_through, today)}` : null) : listed || views == null ? null : `at least ${plural(views, 'page view', 'page views')}` }, economics.spend ?? 0);
      if (!listed) waiting[store].push(result[store]);
      if (added) files = true;
      if (opened) early = true;
    }
    for (const unassigned of result?.economics?.unassigned_spend ?? [])
      add('', 'Not set', { spend: money(unassigned.spend, unassigned.currency), installs: null, cpi: null, roas: null, expected: null, detail: null }, unassigned.spend);
    if (rows.length === before) (link.archived ? archived : idle).push(item);
  }
  rows.sort((a, b) => b.last.localeCompare(a.last) || b.amount - a.amount);
  return { rows: /** @type {Row[]} */ (rows), idle, test: tests, archived, notes: notes(rows, waiting, { files, early, offerAnalytics }, today) };
}

/** A note with an action leads to the page that fills the gap. @param {Row[]} rows @param {{google_play:any[], app_store:any[]}} waiting @param {{files:boolean, early:boolean, offerAnalytics:boolean}} sources @param {string} today */
function notes(rows, waiting, { files, early, offerAnalytics }, today) {
  const found = /** @type {Note[]} */ ([]);
  const late = waiting.google_play.filter(store => WAITING.includes(store.missing?.reason));
  if (early) found.push({ term: 'Google Analytics', text: 'First opens are an early count. Google Play’s installs replace them if its report lists the campaign.' });
  if (late.length) {
    const delay = playDelay(late[0], today), through = late[0].report_through;
    found.push({ term: 'Google Play', text: delay ? `Reports arrive about ${delay} days late. Very small campaigns may not be listed.`
      : `The report does not cover these ads yet${through ? `. It ends on ${shortDay(through, today)}` : ''}.`,
      ...(offerAnalytics ? { action: 'See an early count with Google Analytics', page: /** @type {const} */ ('google-analytics') } : {}) });
  }
  if (!late.length && waiting.google_play.some(store => store.missing?.reason === 'not_named'))
    found.push({ term: 'Google Play', text: 'Google counts very small campaigns together as “Other”.' });
  if (waiting.google_play.some(store => store.status === 'no_report')) found.push({ term: 'Google Play', text: 'No report has been imported, so installs are unknown.' });
  const add = 'Add downloads from App Store Connect', page = /** @type {const} */ ('app-store-campaigns'), both = files ? ' Installs you added from a file include redownloads.' : '';
  if (waiting.app_store.some(store => store.status === 'no_report')) found.push({ term: 'App Store', text: `No report has been imported, so installs are unknown.${both}`, action: add, page });
  else if (waiting.app_store.some(store => [...WAITING, 'not_named'].includes(store.missing?.reason)))
    found.push({ term: 'App Store', text: `Apple leaves out campaigns with only a few downloads a day. A bigger campaign appears here by itself, sometimes the next day.${both}`, action: add, page });
  else if (files) found.push({ term: 'App Store', text: 'Installs from your App Store Connect file include redownloads.', action: 'Add a newer file', page });
  for (const [, , provider] of PLATFORMS) {
    const other = waiting[provider].find(store => store.missing && ![...WAITING, 'not_named'].includes(store.missing.reason));
    if (other) found.push({ term: provider === 'app_store' ? 'App Store' : 'Google Play', text: missingReason(other, provider, today).detail });
  }
  if (rows.some(row => row.spend) && rows.every(row => row.roas == null))
    found.push({ term: 'ROAS', text: 'Apple reports revenue only for larger campaigns. Google Play does not report it per campaign.' });
  return found;
}

/** What a campaigns file from App Store Connect added. @param {{end_day:string,matched:number,without_downloads:number,not_matched:number}} added @param {string} today */
export function addedCampaigns({ end_day, matched, without_downloads, not_matched }, today) {
  const shown = matched - without_downloads;
  if (!shown) return 'Apple shows no downloads yet for your campaigns in this file.';
  return [`Downloads added for ${plural(shown, 'campaign', 'campaigns')}, through ${shortDay(end_day, today)}.`,
    without_downloads ? `${number(without_downloads)} more ${without_downloads === 1 ? 'is' : 'are'} still too small for Apple to show.` : '',
    not_matched ? `${plural(not_matched, 'campaign in the file does', 'campaigns in the file do')} not use InstallTally links, so ${not_matched === 1 ? 'it was' : 'they were'} left out.` : ''
  ].filter(Boolean).join(' ');
}
