import assert from 'node:assert/strict';
import { test } from 'node:test';
import { cloudProject, connectionLine, isConnected, withAnalytics } from '../src/lib/connections.js';

const place = { base: '/workspaces/w/products/p', canConnect: true, today: '2026-12-16' };
const line = (provider, state, extra = {}, where = place) => connectionLine({ provider, state, through: null, reason: null, ...extra }, where);

test('a working source says how fresh it is and where to manage it', () => {
  assert.deepEqual(line('google_play', 'ok', { through: '2026-12-09' }),
    { name: 'Google Play', tone: 'ok', label: 'Data through 9 Dec', detail: 'Up to date. Google usually reports about a week late.',
      action: { label: 'Manage', href: '/workspaces/w/products/p#store-reports' } });
  assert.equal(line('app_store', 'ok', { through: '2026-12-14' }).label, 'Data through 14 Dec');
  assert.equal(line('app_store', 'ok', { through: '2026-12-14' }).detail, 'Up to date.');
  assert.equal(line('meta_ads', 'ok', { through: '2026-12-15' }).label, 'Spend through 15 Dec');
  const today = line('meta_ads', 'ok', { through: '2026-12-16' });
  assert.deepEqual([today.label, today.detail], ['Spend through today', 'Up to date. Today is still counting.']);
  assert.equal(line('app_store', 'ok', { through: '2025-12-31' }).label, 'Data through 31 Dec 2025');
});

test('a problem names the cause, keeps the last day and leads to the fix', () => {
  const refused = line('app_store', 'attention', { reason: 'access', through: '2026-12-14' });
  assert.deepEqual(refused, { name: 'App Store', tone: 'attention', label: 'Apple refused access', detail: 'Data through 14 Dec.',
    action: { label: 'See what to fix', href: '/workspaces/w/products/p?setup=open#setup-details' } });
  assert.equal(line('google_play', 'attention', { reason: 'key' }).label, 'The saved key was rejected');
  assert.equal(line('google_analytics', 'attention', { reason: 'key' }).label, 'Google no longer accepts this connection', 'it may be a key or a sign-in');
  assert.equal(line('google_play', 'attention', { reason: 'key' }).detail, 'No data yet.');
  assert.equal(line('google_play', 'attention', { reason: 'stopped' }).label, 'Imports have stopped');
  assert.equal(line('google_play', 'attention', { reason: 'import' }).label, 'The last import failed');
  const meta = line('meta_ads', 'attention', { reason: 'key', through: '2026-12-15' });
  assert.deepEqual([meta.label, meta.detail, meta.action.href], ['Meta needs a new sign-in', 'Spend through 15 Dec.', '/workspaces/w/products/p/meta-ads']);
});

test('Google Analytics speaks about first opens and leads to its own page', () => {
  const ok = line('google_analytics', 'ok', { through: '2026-12-15' });
  assert.deepEqual(ok, { name: 'Google Analytics', tone: 'ok', label: 'First opens through 15 Dec', detail: 'Up to date.',
    action: { label: 'Manage', href: '/workspaces/w/products/p/google-analytics' } });
  const waiting = line('google_analytics', 'waiting');
  assert.deepEqual([waiting.label, waiting.detail], ['No first opens for your links yet', 'They usually appear the day after someone opens the app from an ad.']);
  const refused = line('google_analytics', 'attention', { reason: 'access', through: '2026-12-14' });
  assert.deepEqual([refused.label, refused.detail, refused.action.href], ['Google refused access', 'First opens through 14 Dec.', '/workspaces/w/products/p/google-analytics']);
});

test('RevenueCat speaks about proceeds and leads to its own page', () => {
  const ok = line('revenuecat', 'ok', { through: '2026-12-15' });
  assert.deepEqual(ok, { name: 'RevenueCat', tone: 'ok', label: 'Proceeds through 15 Dec', detail: 'Up to date.',
    action: { label: 'Manage', href: '/workspaces/w/products/p/revenuecat' } });
  const waiting = line('revenuecat', 'waiting');
  assert.deepEqual([waiting.label, waiting.detail], ['No proceeds for your links yet', 'They appear after someone who installed from one of your links buys, if your app passes the campaign to RevenueCat.']);
  const refused = line('revenuecat', 'attention', { reason: 'key', through: '2026-12-14' });
  assert.deepEqual([refused.label, refused.detail, refused.action.href], ['RevenueCat no longer accepts this key', 'Proceeds through 14 Dec.', '/workspaces/w/products/p/revenuecat']);
});

test('an owner can open every saved source, also when nothing is wrong', () => {
  const pages = { google_play: '#store-reports', google_analytics: '/google-analytics', app_store: '/apple-reports', meta_ads: '/meta-ads', revenuecat: '/revenuecat' };
  for (const [provider, page] of Object.entries(pages)) for (const state of ['ok', 'waiting']) {
    assert.deepEqual(line(provider, state, { through: '2026-12-15' }).action, { label: 'Manage', href: place.base + page }, `${provider} ${state}`);
    assert.equal(line(provider, state, { through: '2026-12-15' }, { ...place, canConnect: false }).action, null, `${provider} ${state} for a viewer`);
  }
});

test('an Android app offers Google Analytics next to Google Play, marked as optional', () => {
  const play = { provider: 'google_play', state: 'ok' }, apple = { provider: 'app_store', state: 'not_connected' }, meta = { provider: 'meta_ads', state: 'ok' };
  const saved = { provider: 'google_analytics', state: 'ok' };
  const names = (connections, offered) => withAnalytics(connections, offered).map(item => item.provider);
  assert.deepEqual(names([play, apple, meta], true), ['google_play', 'google_analytics', 'app_store', 'meta_ads']);
  assert.deepEqual(names([play, meta], false), ['google_play', 'meta_ads'], 'someone who cannot connect it is not told about it');
  assert.deepEqual(names([apple, meta], true), ['app_store', 'meta_ads'], 'it counts Android first opens only');
  assert.deepEqual(withAnalytics([play, meta, saved], false), [play, saved, meta], 'a saved connection is always listed');
  const offer = line('google_analytics', 'not_connected');
  assert.deepEqual([offer.label, offer.detail, offer.action], ['Not connected', 'Optional. First opens usually show the next day.', { label: 'Connect', href: place.base + '/google-analytics' }]);
  assert.equal(line('meta_ads', 'not_connected').detail, '');
});

test('only an owner gets a link to connect a source', () => {
  assert.equal(line('google_play', 'not_connected').action.href, '/workspaces/w/products/p/setup');
  assert.equal(line('meta_ads', 'not_connected').action.href, '/workspaces/w/products/p/meta-ads');
  assert.equal(line('meta_ads', 'not_connected').action.label, 'Connect');
  assert.equal(line('google_play', 'not_connected', {}, { ...place, canConnect: false }).action, null);
});

test('waiting and paused are not shown as problems', () => {
  assert.deepEqual([line('app_store', 'waiting').tone, line('app_store', 'waiting').label], ['waiting', 'Waiting for the first report']);
  assert.deepEqual([line('meta_ads', 'waiting').label, line('meta_ads', 'waiting').detail], ['No spend for your links yet', 'Spend appears when an ad leads to one of your campaign links.']);
  const paused = line('google_play', 'paused', { through: '2026-11-30' });
  assert.deepEqual([paused.tone, paused.label, paused.detail], ['waiting', 'Imports are turned off', 'Data through 30 Nov.']);
  assert.deepEqual(paused.action, { label: 'Review', href: '/workspaces/w/products/p?setup=open#setup-details' });
  assert.equal(line('google_play', 'paused', {}, { ...place, canConnect: false }).action, null);
});

test('an app counts as connected once any source was set up', () => {
  assert.equal(isConnected([{ state: 'not_connected' }, { state: 'not_connected' }]), false);
  assert.equal(isConnected([{ state: 'not_connected' }, { state: 'paused' }]), true);
  assert.equal(isConnected([]), false);
});

test('the Google Cloud project is read from a service-account email only when the email names it', () => {
  assert.equal(cloudProject('reports@orbit-notes-production.iam.gserviceaccount.com'), 'orbit-notes-production');
  for (const email of ['reports@example.com', 'reports@example.com.orbit.iam.gserviceaccount.com', '123@developer.gserviceaccount.com', 'a@b@orbit-notes.iam.gserviceaccount.com', '', null])
    assert.equal(cloudProject(email), null, String(email));
});

test('someone who cannot open an owner-only page gets no link to it', () => {
  for (const provider of ['google_analytics', 'meta_ads'])
    assert.equal(line(provider, 'attention', { reason: 'access' }, { ...place, canConnect: false }).action, null);
  assert.equal(line('google_analytics', 'attention', { reason: 'access' }).action.href, place.base + '/google-analytics');
  assert.ok(line('google_play', 'attention', { reason: 'access' }, { ...place, canConnect: false }).action);
});
