import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const canonicalOrigin = new URL(process.env.PUBLIC_SITE_URL || 'https://fpmeasure.example').origin;
const pages = ['/', '/pricing/', '/how-it-works/', '/privacy/', '/terms/', '/docs/', '/docs/quickstart/', '/docs/mcp/', '/docs/codex/', '/docs/claude/', '/docs/api/', '/docs/measurement/', '/docs/data-sources/', '/docs/security/', '/docs/google-play/', '/docs/google-play-sales/', '/docs/google-analytics/', '/docs/app-store/', '/docs/meta-ads/', '/guides/why-app-install-data-is-missing/', '/guides/measure-app-installs-without-sdk/', '/guides/google-play-install-clicks-vs-acquisitions/', '/guides/app-store-campaign-measurement/', '/guides/appsflyer-alternative-without-sdk/', '/demo/'];
const html = (path) => readFile(new URL(`../build${path}index.html`, import.meta.url), 'utf8');

test('InstallTally brand and confirmed operator are consistent across public discovery surfaces', async () => {
  for (const path of pages) {
    const page = await html(path);
    assert.match(page, /<title>[^<]+ · InstallTally<\/title>/, path);
    assert.ok(page.includes('property="og:site_name" content="InstallTally"'), path);
    assert.ok(page.includes('href="mailto:hello@installtally.com"'), path);
  }
  const privacy = await html('/privacy/');
  for (const value of ['MYMOBI Roman Barzyczak', 'Jana Dekerta 2B', '30-703', 'Kraków', '5521676665', '360911062']) assert.ok(privacy.includes(value), value);
  assert.doesNotMatch(privacy, /roman\.barzyczak@gmail\.com/);
  for (const path of ['llms.txt', 'llms-full.txt', 'privacy.md', 'docs/mcp.md']) {
    const text = await readFile(new URL('../build/' + path, import.meta.url), 'utf8');
    assert.match(text, /InstallTally/);
  }
  const openapi = JSON.parse(await readFile(new URL('../build/contracts/openapi.json', import.meta.url), 'utf8'));
  assert.match(openapi.info.title, /InstallTally/);
  assert.match(await html('/'), /"name":"InstallTally"/);
});

for (const path of pages) {
  test(`${path} is complete, crawlable English HTML`, async () => {
    const page = await html(path);
    assert.match(page, /<html lang="en"/);
    assert.equal((page.match(/<h1[\s>]/g) || []).length, 1);
    assert.match(page, /<title>[^<]+<\/title>/);
    assert.match(page, /name="description" content="[^"]{40,}"/);
    assert.ok(page.includes(`rel="canonical" href="${canonicalOrigin}${path}"`));
    assert.doesNotMatch(page, /service-connection\.json|f7544570-e2a1|private-workspace-secret|\/Users\/yoman/);
    for (const [, link] of page.matchAll(/href="(\/[^"?#]*)"/g)) {
      if (link.startsWith('/_app/')) continue;
      const target = link.endsWith('/') ? await html(link) : await readFile(new URL(`../build${link}`, import.meta.url));
      assert.ok(target.length > 0, `broken internal link ${path} -> ${link}`);
    }
  });
}

test('privacy page says what the sign-in email address is for', async () => {
  const page = await html('/privacy/');
  assert.match(page, /Your account and email address/);
  assert.match(page, /Google gives us an account identifier and your email address/);
  assert.match(page, /such as a change to our terms or a blocked link/);
  assert.match(page, /news only if you turn it on/);
  assert.match(page, /turn it off/);
});

test('terms of service are in force, complete and linked from every page', async () => {
  const page = await html('/terms/');
  assert.doesNotMatch(page, /draft|not in force|not reviewed|\[LAWYER\]|\[OWNER\]/i);
  assert.match(page, /apply from 17 December 2026/);
  for (const value of ['MYMOBI Roman Barzyczak', 'Jana Dekerta 2B', '30-703', 'Kraków', '5521676665', '360911062', 'href="/privacy/"']) assert.ok(page.includes(value), value);
  assert.ok(page.split('href="mailto:hello@installtally.com').length - 1 >= 4, 'every contact address in the terms is a link');
  assert.doesNotMatch(page, /himommy\.com/i);
  // Polish law asks for each of these: services, requirements, illegal content, start and end, complaints.
  for (const heading of ['What InstallTally does', 'What you need', 'What is not allowed', 'Starting and stopping', 'Complaints', 'Changes to these terms'])
    assert.ok(page.includes(`>${heading}</h2>`), heading);
  for (const source of ['Google Play and App Store', 'Google Analytics', 'Meta Ads']) assert.ok(page.includes(source), source);
  for (const path of pages) {
    const footer = (await html(path)).split('<footer')[1];
    assert.ok(footer.includes('href="/terms/"'), path + ' footer');
  }
  assert.doesNotMatch(await html('/docs/security/'), /Terms of use are not published/);
  assert.ok((await html('/docs/security/')).includes('href="/terms/"'));
});

test('landing describes the real free aggregate product and labels sample data', async () => {
  const page = await html('/');
  assert.match(page, /Measure app installs\./);
  assert.match(page, /Skip the SDK\./);
  assert.match(page, /Completely free/);
  assert.match(page, /Sample data/);
  assert.match(page, /aggregate/);
  assert.doesNotMatch(page, /gtag\(|connect\.facebook|amplitude|googletagmanager/);
});

test('docs make source and authorization limitations visible', async () => {
  assert.match(await html('/docs/data-sources/'), /syncs Google Play and App Store Downloads reports automatically/);
  assert.match(await html('/docs/data-sources/'), /first App Store report was imported on 29 November 2026/);
  assert.match(await html('/docs/mcp/'), /OAuth/);
  assert.match(await html('/docs/mcp/'), /Not yet verified: an end-to-end test in Codex and Claude/);
  assert.match(await html('/guides/google-play-install-clicks-vs-acquisitions/'), /completed/);
});

test('query-independent canonicals and factual structured data', async () => {
  const page = await html('/');
  const scripts = [...page.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)];
  assert.ok(scripts.length);
  const data = scripts.map(([, value]) => JSON.parse(value));
  assert.match(JSON.stringify(data), /SoftwareApplication/);
  assert.doesNotMatch(JSON.stringify(data), /aggregateRating|reviewRating/);
});

test('public link previews advertise a real raster image with dimensions and accessible text', async () => {
  for (const path of pages) {
    const page = await html(path);
    assert.ok(page.includes(`property="og:image" content="${canonicalOrigin}/social.png"`), path);
    for (const [property, value] of [['type', 'image/png'], ['width', '1200'], ['height', '630']]) {
      assert.ok(page.includes(`property="og:image:${property}" content="${value}"`), path + ': ' + property);
    }
    assert.match(page, /property="og:image:alt" content="InstallTally:[^"]{20,}"/);
    assert.ok(page.includes(`name="twitter:image" content="${canonicalOrigin}/social.png"`), path);
    assert.match(page, /name="twitter:image:alt" content="[^"]{20,}"/);
  }
  const png = await readFile(new URL('../build/social.png', import.meta.url));
  assert.deepEqual([...png.subarray(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10]);
  assert.equal(png.subarray(12, 16).toString(), 'IHDR');
  assert.equal(png.readUInt32BE(16), 1200);
  assert.equal(png.readUInt32BE(20), 630);
  assert.ok(png.length < 5 * 1024 * 1024, 'Keep the raster asset below common preview size limits');
});

test('MCP entry offers a client and safe first request before the tool catalog', async () => {
  const page = await html('/docs/mcp/');
  const entry = page.indexOf('<h2>Start with your AI assistant</h2>');
  const catalog = page.indexOf('<h2>Available tools</h2>');
  assert.ok(entry >= 0 && entry < catalog, 'Put the first useful action before the long reference');
  const start = page.slice(entry, catalog);
  for (const path of ['/docs/codex/', '/docs/claude/', '/docs/quickstart/']) {
    assert.ok(start.includes(`href="${path}"`));
  }
  assert.match(start, /List my products and their integration status/);
  assert.match(start, /do not add an SDK/);
  assert.match(start, /read-only/);
  const footnote = (await html('/')).match(/<p class="hero-footnote">([\s\S]*?)<\/p>/)?.[1];
  assert.ok(footnote?.includes('href="/docs/mcp/"'));
});

test('source coverage stays consistent across HTML and AI-readable documentation', async () => {
  for (const path of ['docs/data-sources/index.html', 'docs/data-sources.md', 'llms-full.txt']) {
    const content = await readFile(new URL(`../build/${path}`, import.meta.url), 'utf8');
    assert.match(content, /App Store Downloads/);
    assert.match(content, /Hosted service/);
    assert.match(content, /first App Store report was imported on 29 November 2026/);
    assert.match(content, /first-time downloads/);
    assert.doesNotMatch(content, /Apple automation remains unfinished/);
  }
});

test('Apple setup keeps provider keys private and separates saved access from reports', async () => {
  const page = await html('/docs/app-store/');
  for (const phrase of ['Available:', 'Sales and Reports', 'Find report requests', 'Find download reports', 'Save connection', 'Disconnect source']) {
    assert.ok(page.includes(phrase), phrase);
  }
  assert.match(page, /Keep keys out of AI chats/);
  assert.match(page, /does not revoke/);
  assert.match(page, /A saved source does not prove an imported report/);
  assert.ok(page.includes('href="/guides/why-app-install-data-is-missing/"'));
});

test('Meta guide documents the read-only connection and aggregate imports without claiming event export', async () => {
  const page = await html('/docs/meta-ads/');
  assert.match(page, /Facebook and Instagram/);
  assert.match(page, /ads_read/);
  assert.match(page, /cannot change ads or budgets/);
  assert.match(page, /sends nothing back to Meta/);
  for (const path of ['/', '/docs/', '/docs/data-sources/', '/docs/meta-ads/']) assert.doesNotMatch(await html(path), /no native (customer )?Meta/i, path);
  assert.match(page, /synthetic-meta-spend/);
  assert.match(page, /not installs/);
  assert.match(page, /does not send conversion events/);
  assert.match(page, /not anonymous/);
});

test('missing-data help is discoverable in retrieval artifacts and distinguishes status from evidence', async () => {
  for (const path of ['guides/why-app-install-data-is-missing/index.html', 'guides/why-app-install-data-is-missing.md', 'llms-full.txt']) {
    const content = await readFile(new URL(`../build/${path}`, import.meta.url), 'utf8');
    for (const state of ['not_configured', 'stale', 'permission']) assert.ok(content.includes(state));
    assert.match(content, /successful-but-empty/);
    assert.match(content, /unknown, not zero/);
  }
});

test('technical pages offer a closed native mobile menu without hiding article content', async () => {
  for (const path of ['/docs/app-store/', '/docs/meta-ads/', '/guides/why-app-install-data-is-missing/']) {
    const page = await html(path);
    const menu = page.match(/<details class="docs-mobile-menu"([^>]*)>([\s\S]*?)<\/details>/);
    assert.ok(menu, path + ' needs a native mobile documentation menu');
    assert.doesNotMatch(menu[1], /\bopen\b/);
    assert.ok(menu[2].includes('<summary>Documentation and guides</summary>'));
    assert.ok(menu[2].includes('href="/docs/meta-ads/"'));
    assert.ok(page.indexOf('<article') > page.indexOf('</details>'));
  }
});

test('sample walkthrough explains waiting and imported evidence with a downloadable synthetic fixture', async () => {
  const page = await html('/demo/');
  for (const text of ['From a new app to a first report', 'Choose the correct app', 'Check a shared test link', 'Waiting for acquisition data', 'Inspect the imported evidence', 'Not reported', 'not zero']) {
    assert.ok(page.includes(text), text);
  }
  assert.ok(page.includes('href="/examples/first-report.json"'));
  const fixture = JSON.parse(await readFile(new URL('../build/examples/first-report.json', import.meta.url), 'utf8'));
  assert.equal(fixture.synthetic, true);
  assert.deepEqual(fixture.before_import.totals, { clicks: null, installs: null });
  assert.deepEqual(fixture.before_import.aggregate_outcomes, []);
  assert.deepEqual(fixture.after_import.totals, fixture.before_import.totals);
  assert.equal(fixture.after_import.revenue_status, 'unavailable');
  assert.equal(fixture.rows.reduce((total, row) => total + row.installs, 0), 840);
  assert.ok(fixture.rows.every(row => row.revenue === null));
});

test('self-service sign-up is discoverable without claiming unverified client onboarding', async () => {
  const home = await html("/");
  assert.doesNotMatch(home, /Public signup and revocable OAuth are being built|Self-service accounts and OAuth are on the way/);
  const signups = [...home.matchAll(/<a class="button[^"]*" href="([^"]+)"/g)].filter(match => match[1] === "https://app.installtally.com/login");
  assert.equal(signups.length, 3, "Primary calls to action should open sign-up, then MCP setup");
  for (const path of ['index.html', 'docs/quickstart/index.html', 'docs/quickstart.md', 'llms-full.txt']) {
    const text = await readFile(new URL('../build/' + path, import.meta.url), 'utf8');
    assert.ok(text.includes('https://app.installtally.com/login'), path);
    assert.match(text, /Google sign-in|[Ss]ign in with Google/, path);
    assert.doesNotMatch(text, /hosted preview|release candidate|requires a provisioned workspace|being built/i, path);
  }
  const mcp = await html('/docs/mcp/');
  assert.match(mcp, /OAuth discovery is enabled/);
  assert.doesNotMatch(mcp, /OAuth discovery, account signup and per-client revocation are not yet publicly released/);
});


test('MCP docs expose the public plugin repository and both client installation paths', async () => {
  const repository = 'https://github.com/InstallTally/installtally-ai-plugins';
  const page = await html('/docs/mcp/');
  assert.ok(page.includes(`href="${repository}"`), 'public source must be directly discoverable');
  for (const target of ['docs/mcp.md', 'llms-full.txt']) {
    const text = await readFile(new URL('../build/' + target, import.meta.url), 'utf8');
    assert.ok(text.includes(repository), target + ': public source link');
    assert.ok(text.includes('codex plugin add installtally@installtally'), target + ': Codex install');
    assert.ok(text.includes('claude plugin install installtally@installtally'), target + ': Claude install');
  }
});

test('Paperclip key help is public and explains both fields', async () => {
  const guide = await html('/docs/paperclip/');
  for (const text of ['API keys', 'Read only', 'Read and change data', '/products/', 'product UUID', 'workspace owner']) {
    assert.ok(guide.includes(text), text);
  }
  assert.ok((await html('/docs/')).includes('href="/docs/paperclip/"'));
});
