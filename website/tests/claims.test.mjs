import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';

// Public claims must describe the product that is live today. Each check here
// caught a page that contradicted another page, so keep them when editing copy.
const build = new URL('../build/', import.meta.url);
const read = (path) => readFile(new URL(path, build), 'utf8');
const files = (await readdir(build, { recursive: true })).filter(
  (path) => /\.(html|md|txt|json)$/.test(path) && !path.startsWith('google')
);
const text = (html) => html.replace(/<(script|style)[\s\S]*?<\/\1>/g, ' ').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ');

test('no public page calls a live feature unreleased', async () => {
  const stale = /not yet released|local(?:ly implemented)?[\w -]* candidate|release candidate|candidate (?:panel|deployment)|InstallTally candidate|uses a provisioned workspace|remains a preview|hosted OAuth preview|Not yet\. The current service/i;
  assert.ok(files.length > 40, 'the build has public pages to check');
  for (const path of files) assert.doesNotMatch(text(await read(path)), stale, path);
});

test('homepage answers the store sync question the way the docs do', async () => {
  const page = text(await read('index.html'));
  const answer = page.slice(page.indexOf('Are Google Play and App Store reports imported automatically?'));
  assert.match(answer.slice(0, 260), /automatically\?\s*Yes\./);
  assert.match(answer.slice(0, 500), /every day/);
});

test('homepage promises cost per install only when the store lists the campaign', async () => {
  const page = text(await read('index.html'));
  assert.doesNotMatch(page, /so you see cost per install per link\./);
  assert.match(page, /Cost per install appears once the store report lists that campaign\. That has not happened for an InstallTally link yet/);
});

test('documented tool count matches the service', async () => {
  const { tools } = JSON.parse(await read('contracts/mcp.json'));
  assert.ok(text(await read('docs/mcp/index.html')).includes(`exposes ${tools.length} tools`));
});

test('security page states where data is and what we do not have', async () => {
  const page = text(await read('docs/security/index.html'));
  assert.match(page, /California, United States/);
  assert.match(page, /Railway/);
  assert.match(page, /SOC 2/);
  assert.match(page, /ISO 27001/);
  assert.match(page, /data processing agreement/i);
  assert.match(page, /your email address/);
  assert.doesNotMatch(page, /do not store your email address/);
  assert.doesNotMatch(page, /hosted in the EU|GDPR[- ]compliant|fully anonymous/i);
});

test('measurement docs explain each reason a campaign has no number', async () => {
  const page = text(await read('docs/measurement/index.html'));
  const contract = JSON.parse(await read('contracts/openapi.json'));
  const link = contract.components.schemas.Report.properties.link_results.items.properties;
  const reasons = link.google_play.properties.missing.properties.reason.enum;
  assert.ok(reasons.length >= 6);
  for (const reason of reasons) {
    assert.ok(page.includes(reason), reason);
  }
});

test('REST docs say how a new workspace gets a key', async () => {
  const page = text(await read('docs/api/index.html'));
  assert.match(page, /owner creates (?:it|one) in the panel/);
  assert.match(page, /shown once/);
  assert.doesNotMatch(page, /cannot create one yet|ask us for a key/);
  assert.doesNotMatch(text(await read('pricing/index.html')), /ask us for a key/);
});

test('Google Analytics page says what a first open is and how to check the links first', async () => {
  const page = text(await read('docs/google-analytics/index.html'));
  assert.match(page, /optional/i);
  assert.match(page, /Check that Google Analytics sees your links/);
  const row = text(await read('docs/data-sources/index.html')).split('Google Analytics, Android only')[1].split('App Store Downloads')[0];
  for (const claim of [page, row]) assert.doesNotMatch(claim, /no live app has used/i, 'a live app has used it since 17 December 2026');
  assert.match(page, /installing or reinstalling/);
  assert.match(page, /never added/);
  assert.match(page, /Android only/);
  assert.match(page, /First user campaign/);
  for (const path of ['docs/index.html', 'docs/data-sources/index.html', 'docs/google-play/index.html', 'docs/measurement/index.html'])
    assert.ok((await read(path)).includes('href="/docs/google-analytics/"'), path);
});

test('security and privacy pages say what is read from Google Analytics', async () => {
  for (const path of ['docs/security/index.html', 'privacy/index.html']) assert.match(text(await read(path)), /Google Analytics/, path);
  assert.match(text(await read('privacy/index.html')), /Data from Google Analytics/);
});

test('privacy page describes the stored Google sign-in, its reach and how to end it', async () => {
  const html = await read('privacy/index.html'), page = text(html).split('Data from Google Analytics')[1].split('Data from your Meta ad account')[0];
  assert.match(page, /Continue with Google/);
  assert.match(page, /every property your Google account can open/, 'the permission is wider than one property');
  assert.match(page, /names and IDs of your properties/);
  assert.match(page, /cannot change anything in Google Analytics/);
  assert.match(page, /stores the token it gets from Google, encrypted/);
  assert.match(page, /Counts already imported stay/);
  assert.match(page, /staff look at it only if you agree/);
  assert.match(page, /15 minutes/);
  assert.match(page, /do not sell/);
  assert.match(page, /train AI models/);
  assert.match(page, /Limited Use requirements/);
  assert.match(page, /Disconnect Google Analytics/);
  assert.match(page, /Backups can hold older copies/);
  for (const href of ['https://developers.google.com/terms/api-services-user-data-policy', 'https://myaccount.google.com/connections'])
    assert.ok(html.includes(`href="${href}"`), href);
  assert.match(text(await read('docs/security/index.html')), /every Analytics property your Google account can open/);
});

test('Google Play sales page says what the total is not, what is kept and that no live app has confirmed it', async () => {
  const page = text(await read('docs/google-play-sales/index.html'));
  assert.match(page, /optional and off/);
  assert.match(page, /no live app has used this import yet/i);
  assert.match(page, /cannot show whether your ads paid off/);
  assert.match(page, /not your payout/);
  assert.match(page, /View financial data, orders, and cancellation data survey responses/);
  for (const path of ['docs/index.html', 'docs/data-sources/index.html', 'docs/google-play/index.html', 'docs/measurement/index.html', 'docs/security/index.html'])
    assert.ok((await read(path)).includes('href="/docs/google-play-sales/"'), path);
  assert.doesNotMatch(text(await read('docs/measurement/index.html')), /does not import Google Play revenue/);
});

test('AppsFlyer alternative page is honest about what it is not (#54)', async () => {
  const html = await read('guides/appsflyer-alternative-without-sdk/index.html'), page = text(html);
  // Our position is the first step before an MMP, never a replacement.
  assert.match(page, /not a replacement for AppsFlyer/);
  assert.doesNotMatch(page, /replaces? AppsFlyer|drop-in|switch from AppsFlyer/i);
  assert.match(page, /When AppsFlyer is the better choice/);
  // Prices carry a source and the date we read them.
  assert.match(page, /0\.07 USD/);
  assert.match(page, /read these pages on 17 December 2026/);
  assert.ok(html.includes('href="https://www.airbridge.io/tips/mobile-attribution-pricing-plans-contract-terms"'));
  assert.ok(html.includes('href="https://www.appsflyer.com/pricing/"'));
  // What we do not do.
  assert.match(page, /never single users/);
  assert.match(page, /no deep links/i);
  assert.match(page, /sends no events to ad networks/);
  assert.match(page, /Small campaigns can be missing/);
  assert.match(page, /not listed one of our links by name yet/);
  for (const href of ['/guides/measure-app-installs-without-sdk/', '/pricing/']) assert.ok(html.includes(`href="${href}"`), href);
});

test('every page about stored data names the sales file that covers all apps of the account', async () => {
  for (const path of ['docs/google-play-sales/index.html', 'docs/security/index.html', 'privacy/index.html'])
    assert.match(text(await read(path)), /lists (?:the orders of (?:all your apps|every app)|every order)/, path);
});
