/** @typedef {'google_play'|'app_store'|'meta_ads'|'google_analytics'|'revenuecat'} Provider */
/** @typedef {{provider:Provider, state:'ok'|'waiting'|'attention'|'paused'|'not_connected', through:string|null, reason:'access'|'key'|'stopped'|'import'|null}} Connection */

const NAMES = { google_play: 'Google Play', app_store: 'App Store', meta_ads: 'Meta Ads', google_analytics: 'Google Analytics', revenuecat: 'RevenueCat' };
/** Where the owner of an app manages a saved source. */
const PAGES = { google_play: '#store-reports', app_store: '/apple-reports', meta_ads: '/meta-ads', google_analytics: '/google-analytics', revenuecat: '/revenuecat' };
const COMPANIES = { google_play: 'Google', app_store: 'Apple', meta_ads: 'Meta', google_analytics: 'Google', revenuecat: 'RevenueCat' };

/** @param {string} day @param {string} today */
export function shortDay(day, today) {
  return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC',
    ...(day.slice(0, 4) === today.slice(0, 4) ? {} : { year: 'numeric' }) }).format(new Date(day + 'T00:00:00Z'));
}

/** True once any source was set up, even if it waits, is paused or has a problem. @param {Array<{state:string}>} connections */
export const isConnected = connections => connections.some(item => item.state !== 'not_connected');

/**
 * The sources in display order. Google Analytics belongs to Google Play, whose late numbers it stands in for; an app
 * lacks nothing without it, so the service lists only a saved one and the panel offers it to people who may connect it.
 * @param {Connection[]} connections @param {boolean} offered @returns {Connection[]}
 */
export function withAnalytics(connections, offered) {
  const others = connections.filter(item => item.provider !== 'google_analytics'), play = others.findIndex(item => item.provider === 'google_play');
  const analytics = connections.find(item => item.provider === 'google_analytics')
    ?? (offered && play >= 0 ? { provider: /** @type {const} */ ('google_analytics'), state: /** @type {const} */ ('not_connected'), through: null, reason: null } : null);
  return analytics ? [...others.slice(0, play + 1), analytics, ...others.slice(play + 1)] : others;
}

/**
 * What one data source says about itself, in words.
 * @param {Connection} connection
 * @param {{base:string, canConnect:boolean, today?:string}} place Product path, whether this person may connect sources, and today's date.
 */
export function connectionLine({ provider, state, through, reason }, { base, canConnect, today = new Date().toISOString().slice(0, 10) }) {
  const meta = provider === 'meta_ads', analytics = provider === 'google_analytics', revenue = provider === 'revenuecat';
  const counting = meta && through !== null && through >= today;
  const last = through ? `${meta ? 'Spend' : analytics ? 'First opens' : revenue ? 'Proceeds' : 'Data'} through ${counting ? 'today' : shortDay(through, today)}` : '';
  const kept = last ? last + '.' : 'No data yet.';
  const own = meta ? 'meta-ads' : analytics ? 'google-analytics' : revenue ? 'revenuecat' : null, setup = `${base}/${own ?? 'setup'}`, details = `${base}?setup=open#setup-details`;
  const manage = canConnect ? { label: 'Manage', href: base + PAGES[provider] } : null;
  const line = { name: NAMES[provider], tone: 'waiting', label: '', detail: '', action: /** @type {{label:string,href:string}|null} */ (null) };
  if (state === 'ok') return { ...line, action: manage, tone: 'ok', label: last, detail: 'Up to date.' + (provider === 'google_play' ? ' Google usually reports about a week late.' : counting ? ' Today is still counting.' : '') };
  if (state === 'waiting') return meta ? { ...line, action: manage, label: 'No spend for your links yet', detail: 'Spend appears when an ad leads to one of your campaign links.' }
    : analytics ? { ...line, action: manage, label: 'No first opens for your links yet', detail: 'They usually appear the day after someone opens the app from an ad.' }
    : revenue ? { ...line, action: manage, label: 'No proceeds for your links yet', detail: 'They appear after someone who installed from one of your links buys, if your app passes the campaign to RevenueCat.' }
    : { ...line, action: manage, label: 'Waiting for the first report', detail: 'It usually takes a few days.' };
  if (state === 'paused') return { ...line, label: 'Imports are turned off', detail: kept,
    action: canConnect ? { label: 'Review', href: details } : null };
  if (state === 'attention') {
    const label = reason === 'access' ? `${COMPANIES[provider]} refused access`
      : reason === 'key' ? (meta ? 'Meta needs a new sign-in' : analytics ? 'Google no longer accepts this connection' : revenue ? 'RevenueCat no longer accepts this key' : 'The saved key was rejected')
        : reason === 'stopped' ? 'Imports have stopped' : 'The last import failed';
    return { ...line, tone: 'attention', label, detail: kept,
      // Only people who may connect a source can open its own page.
      action: own && !canConnect ? null : { label: 'See what to fix', href: own ? setup : details } };
  }
  return { ...line, tone: 'none', label: 'Not connected', detail: analytics ? 'Optional. First opens usually show the next day.' : '', action: canConnect ? { label: 'Connect', href: setup } : null };
}

/** The Google Cloud project in a service-account email, or null when the email does not name one. @param {string|null} email */
export const cloudProject = email => /^[^@]+@([a-z][a-z0-9-]{4,28}[a-z0-9])\.iam\.gserviceaccount\.com$/.exec(email ?? '')?.[1] ?? null;
