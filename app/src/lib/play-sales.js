import { shortDay } from './connections.js';

/** @typedef {{connected:boolean, revision:number, reader_email:string|null, last_sync_at:number|null, last_status:string|null, from:string|null, through:string|null, unknown_orders:number}} PlaySales */

const PROBLEMS = /** @type {Record<string,string>} */ ({
  permission_denied: 'Google refused access. Check that the email below still has the permission to view financial data.',
  source_disabled: 'Google Play imports are turned off for this app. Turn them on to import sales again.',
  credential_configuration: 'The saved Google Play key cannot be used any more. Replace it.',
  invalid_report: 'InstallTally could not read Google’s sales file. Write to hello@installtally.com.'
});

/** What the last import brought, in words. @param {PlaySales} sales @param {string} today */
export function salesStatus({ last_sync_at, last_status, from, through }, today) {
  if (!last_status || !last_sync_at) return 'The first import has not finished yet.';
  const when = new Date(last_sync_at * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  if (last_status === 'ok') return from && through && from <= through
    ? `Sales from ${shortDay(from, today)} through ${shortDay(through, today)} are imported. Last import ${when}.`
    : `Google’s file has no finished days yet. Last import ${when}.`;
  if (last_status === 'report_not_ready' && !through) return `Google has no sales file for this developer account yet. Last check ${when}.`;
  const problem = last_status === 'report_not_ready' ? 'InstallTally could not find a sales file that was there before.' : PROBLEMS[last_status] ?? 'It is tried again within six hours.';
  return `The import of ${when} failed. ${problem}${through ? ` Sales through ${shortDay(through, today)} stay in your reports.` : ''}`;
}

const currencyName = new Intl.DisplayNames('en', { type: 'currency' });

/** Which orders are missing from a total, or null. @param {{unknown_orders:number, currencies_without_rate:string[]}} sales */
export function missingSales({ unknown_orders, currencies_without_rate: currencies }) {
  const missing = [];
  if (currencies.length) missing.push(`Sales in ${new Intl.ListFormat('en-GB').format(currencies.map(code => `${currencyName.of(code)} (${code})`))} are not included, because there is no exchange rate for them.`);
  if (unknown_orders) missing.push(unknown_orders === 1 ? '1 order is not included, because InstallTally does not know its status.'
    : `${new Intl.NumberFormat('en').format(unknown_orders)} orders are not included, because InstallTally does not know their status.`);
  return missing.length ? missing.join(' ') : null;
}
