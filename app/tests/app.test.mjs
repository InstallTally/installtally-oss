import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { createHash, randomBytes, generateKeyPairSync } from 'node:crypto';
import { readFile, readdir } from 'node:fs/promises';

const appKey = 'synthetic-app-integration-key-at-least-32-characters';
let origin, backendOrigin, appProcess, backendProcess;
let output = '';
async function port(requested = 0) {
  const server = createServer();
  await new Promise((resolve, reject) => { server.on('error', reject); server.listen(requested, '127.0.0.1', resolve); });
  const value = server.address().port;
  await new Promise(resolve => server.close(resolve));
  return value;
}
async function ready(url, child, accepts = status => status < 500) {
  const deadline = Date.now() + 180_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`Server exited: ${output.slice(-3000)}`);
    try { if (accepts((await fetch(url, { signal: AbortSignal.timeout(2000) })).status)) return; } catch {}
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`Server not ready: ${output.slice(-3000)}`);
}
function launch(command, args, env) {
  const child = spawn(command, args, { env: { ...process.env, ...env }, stdio: ['ignore', 'pipe', 'pipe'] });
  child.stdout.on('data', chunk => { output += chunk; });
  child.stderr.on('data', chunk => { output += chunk; });
  return child;
}
const plain = html => html.replace(/<!--[^]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
class Browser {
  cookies = new Map();
  async request(path, options = {}) {
    const headers = new Headers(options.headers);
    headers.set('accept', 'text/html');
    headers.set('cookie', [...this.cookies].map(([key, value]) => `${key}=${value}`).join('; '));
    const response = await fetch(origin + path, { ...options, headers, redirect: 'manual' });
    for (const cookie of response.headers.getSetCookie()) {
      const [pair] = cookie.split(';');
      const [name, ...value] = pair.split('=');
      if (/max-age=0/i.test(cookie)) this.cookies.delete(name); else this.cookies.set(name, value.join('='));
    }
    return response;
  }
  async startLogin() {
    let start = await this.request('/auth/start', { method: 'POST', headers: { origin } });
    if (start.status === 429) {
      // All isolated fixture users share one loopback IP. Respect the real
      // limiter as the suite grows rather than weakening production limits.
      const seconds = Number(start.headers.get('retry-after'));
      assert.ok(seconds > 0 && seconds <= 60);
      await new Promise(resolve => setTimeout(resolve, seconds * 1000 + 100));
      start = await this.request('/auth/start', { method: 'POST', headers: { origin } });
    }
    return start;
  }
  async login(subject = 'owner', destination = '/', email) {
    const start = await this.startLogin();
    assert.equal(start.status, 303, (await start.text()) + '\n' + output.slice(-3000));
    const authorization = new URL(start.headers.get('location'));
    const code = Buffer.from(JSON.stringify({
      subject, email, nonce: authorization.searchParams.get('nonce'),
      challenge: authorization.searchParams.get('code_challenge')
    })).toString('base64url');
    const response = await this.request('/auth/callback?' + new URLSearchParams({ state: authorization.searchParams.get('state'), code }));
    assert.equal(response.status, 303, (await response.text()) + '\n' + output.slice(-3000));
    assert.equal(response.headers.get('location'), destination);
    return response;
  }
  /** Start adding another Google account; waits out the shared sign-in limit once. */
  async chooseAccount(path = '/connections?/otherAccount', fields = {}) {
    const start = await this.post(path, fields, this.csrf());
    if (start.status !== 429) return start;
    await new Promise(resolve => setTimeout(resolve, 60_100));
    return this.post(path, fields, this.csrf());
  }
  /** Come back from Google as `subject`. Returns the callback response. */
  async returnFrom(start, subject, email) {
    assert.equal(start.status, 303, await start.clone().text());
    const authorization = new URL(start.headers.get('location'));
    assert.equal(authorization.origin, 'https://identity.example.test');
    const code = Buffer.from(JSON.stringify({ subject, email, nonce: authorization.searchParams.get('nonce'), challenge: authorization.searchParams.get('code_challenge') })).toString('base64url');
    return this.request('/auth/callback?' + new URLSearchParams({ state: authorization.searchParams.get('state'), code }));
  }
  async post(path, values, csrf) {
    const fields = Object.entries({ _csrf: csrf, ...values }).flatMap(([key, value]) => [value].flat().map(item => [key, item]));
    return this.request(path, { method: 'POST', headers: { origin }, body: new URLSearchParams(fields) });
  }
  csrf() { return this.cookies.get('fpmeasure_csrf_dev'); }
}

before(async () => {
  await readFile('build/index.js'); // An absent build is an explicit initial acceptance failure.
  const adapter = await readFile('build/adapter-node.js', 'utf8');
  const builtOrigin = JSON.parse(adapter.match(/export const origin = (.*);/)[1]);
  origin = process.env.APP_TEST_ORIGIN ?? builtOrigin;
  assert.equal(origin, builtOrigin, 'Test the origin compiled into this build');
  assert.equal(new URL(origin).hostname, '127.0.0.1', 'Acceptance tests may only use a loopback build');
  assert.equal(new URL(origin).protocol, 'http:');
  const appPort = Number(new URL(origin).port);
  await port(appPort); // Never send tests to an unrelated server already listening here.
  if (process.env.APP_TEST_BACKEND) {
    backendOrigin = process.env.APP_TEST_BACKEND;
    assert.equal((await fetch(backendOrigin + '/health')).status, 200);
  } else {
    const backendPort = await port();
    backendOrigin = `http://127.0.0.1:${backendPort}`;
    backendProcess = launch('../.venv/bin/python', ['tests/backend_fixture.py'], {
      FIXTURE_APP_ORIGIN: origin, FIXTURE_BACKEND_PORT: String(backendPort), FIXTURE_APP_KEY: appKey
    });
    await ready(backendOrigin + '/health', backendProcess);
  }
  appProcess = launch(process.execPath, ['build'], {
    ORIGIN: origin, HOST: '127.0.0.1', PORT: String(appPort),
    FPMEASURE_SERVICE_URL: backendOrigin, FPMEASURE_APP_KEY: appKey,
    FPMEASURE_WEBSITE_URL: 'https://fpmeasure.example',
    FPMEASURE_IDENTITY_ORIGIN: 'https://identity.example.test',
    BODY_SIZE_LIMIT: '1M'
  });
  await ready(origin + '/login', appProcess);
});
async function stop(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  const exited = new Promise(resolve => child.once('exit', resolve));
  child.kill(); await exited;
}
after(async () => { await stop(appProcess); await stop(backendProcess); });

test('one account manages multiple apps with separate links and acquisition reports', async () => {
  const browser = new Browser(); await browser.login('multi-app-owner');
  const created = await browser.post('/?/createWorkspace', { name: 'Multi App Studio' }, browser.csrf());
  assert.equal(created.status, 303, await created.text());
  const workspace = created.headers.get('location');
  const apps = [];
  for (const [name, slug, installs] of [['Atlas Notes', 'atlas-notes', 17], ['Beacon Timer', 'beacon-timer', 31]]) {
    const response = await browser.post(workspace + '?/createProduct', {
      name, slug, android_package: 'com.example.' + slug.replaceAll('-', ''), currency: 'USD', timezone: 'UTC'
    }, browser.csrf());
    assert.equal(response.status, 303, await response.text());
    const path = response.headers.get('location'); apps.push({ name, slug, path, installs });
    assert.equal((await browser.post(path + '?/createLink', { name: slug + ' campaign', channel: 'google', country: 'PL', ad: slug }, browser.csrf())).status, 303);
    assert.equal((await browser.post(path + '?/importReport', {
      kind: 'outcomes', source: 'synthetic-' + slug,
      rows: JSON.stringify([{ day: '2026-11-01', channel: 'google', campaign: slug + '-only', country: 'PL', platform: 'android', installs }])
    }, browser.csrf())).status, 303);
  }
  assert.notEqual(apps[0].path, apps[1].path);
  const listing = await (await browser.request(workspace)).text();
  for (const app of apps) {
    assert.ok(listing.includes(app.name)); assert.ok(listing.includes(app.path));
    const html = await (await browser.request(app.path)).text();
    assert.ok(html.includes(app.slug + '-only'));
    assert.ok(html.includes(app.slug + ' campaign'));
    assert.ok(html.includes('>' + app.installs + '<'));
    const other = apps.find(candidate => candidate.path !== app.path);
    assert.ok(!html.includes(other.slug + '-only'));
    assert.ok(!html.includes(other.slug + ' campaign'));
  }
});

test('anonymous traffic sees truthful login and cannot access workspaces', async () => {
  const browser = new Browser();
  const login = await browser.request('/login');
  assert.equal(login.status, 200);
  const html = await login.text();
  assert.match(html, /Sign in with Google/);
  assert.match(html, /class="google-sign-in"/);
  assert.match(html, /src="\/google-sign-in-light.png"/);
  const brand = await browser.request("/google-sign-in-light.png");
  assert.equal(brand.status, 200);
  assert.match(brand.headers.get("content-type"), /image\/png/);
  assert.deepEqual([...new Uint8Array(await brand.arrayBuffer()).subarray(0, 8)], [137,80,78,71,13,10,26,10]);
  assert.doesNotMatch(html, /sample report|fixture-provider-access-token/i);
  assert.match(login.headers.get('cache-control'), /no-store/);
  // A real Chrome form POST with no-referrer sent an opaque Origin and was
  // rejected by SvelteKit. Keep origins while stripping URL paths/query tokens.
  assert.equal(login.headers.get('referrer-policy'), 'strict-origin');
  assert.equal(login.headers.get('strict-transport-security'), 'max-age=31536000');
  assert.match(login.headers.get('x-robots-tag'), /noindex/);
  assert.match(login.headers.get('content-security-policy'), /form-action 'self' https:\/\/identity\.example\.test/);
  assert.equal((await browser.request('/')).status, 303);
  assert.equal((await browser.request('/workspaces/foreign')).status, 303);
  assert.equal((await browser.request('/auth/start', { method: 'POST', headers: { origin: 'https://evil.example' } })).status, 403);
});

test('private app sign-in identifies InstallTally and offers the public support address', async () => {
  const login = await new Browser().request('/login');
  const html = await login.text();
  assert.equal(login.status, 200);
  assert.match(html, /<title>Sign in · InstallTally<\/title>/);
  assert.match(html, /aria-label="InstallTally workspaces"/);
  assert.ok(html.includes('href="mailto:hello@installtally.com"'));
  assert.doesNotMatch(html, /roman\.barzyczak@gmail\.com/);
});


test('verified login creates host-only HttpOnly session and consumes browser binding', async () => {
  const browser = new Browser();
  const response = await browser.login('cookie-owner');
  const session = response.headers.getSetCookie().find(cookie => cookie.startsWith('fpmeasure_session_dev='));
  assert.match(session, /HttpOnly/i);
  assert.match(session, /SameSite=Lax/i);
  assert.match(session, /Path=\//i);
  assert.doesNotMatch(session, /Domain=/i);
  assert.equal(browser.cookies.has('fpmeasure_login_dev'), false);
  const page = await browser.request('/');
  const html = await page.text();
  assert.match(html, /Let your agent set it up/);
  assert.match(html, /Automatically detect/);
  assert.match(html, /platform=auto[^\"]*\" aria-current="true"[^>]*>Detect automatically/);
  assert.doesNotMatch(html, /First ask whether I want|only after I choose|agent will ask you which platforms/);
  assert.doesNotMatch(html, new RegExp(browser.cookies.get('fpmeasure_session_dev')));
  assert.doesNotMatch(html, new RegExp(appKey));
  assert.doesNotMatch(html, /<script\b[^>]*type="module"/);
});

test('sign-in explains the email address and the panel asks once about news', async () => {
  const login = await (await new Browser().request('/login')).text();
  assert.match(login, /Google shares your email address with InstallTally/);
  assert.match(login, /such as a change to our terms or a blocked link/);

  const browser = new Browser();
  await browser.login('news-owner', '/', 'ada@example.com');
  const home = async () => (await browser.request('/')).text();
  assert.doesNotMatch(await home(), /Yes, email me news/, 'setup comes first');
  await browser.post('/?/createWorkspace', { name: 'News studio' }, browser.csrf());

  let html = await home();
  assert.match(html, /Yes, email me news/);
  assert.match(html, /No, thanks/);
  assert.match(html, /When news is on, we email you about new features/);
  assert.ok(html.includes('ada@example.com'));

  let saved = await browser.post('/?/news', { granted: 'false' }, browser.csrf());
  assert.equal(saved.status, 303);
  html = await (await browser.request(saved.headers.get('location'))).text();
  assert.match(html, /News by email stays off.*Account and sessions/);
  assert.doesNotMatch(html, /Yes, email me news/);
  assert.match(html, /Turn on news/);

  saved = await browser.post('/?/news', { granted: 'true' }, browser.csrf());
  html = await (await browser.request(saved.headers.get('location'))).text();
  assert.match(html, /We will send news to ada@example.com/);
  assert.match(html, /Turn off news/);

  assert.equal((await browser.post('/?/news', { granted: 'true' }, 'x'.repeat(43))).status, 403);
  assert.equal((await browser.post('/?/news', { granted: 'maybe' }, browser.csrf())).status, 400);
});

test('an account without an email address learns how to share it', async () => {
  const browser = new Browser();
  await browser.login('no-email-owner');
  await browser.post('/?/createWorkspace', { name: 'Quiet studio' }, browser.csrf());
  const html = await (await browser.request('/')).text();
  assert.doesNotMatch(html, /Yes, email me news|Turn on news/);
  assert.match(html, /We do not have your email address yet/);
});

test('callback rejects a missing browser binding and never creates a session', async () => {
  const browser = new Browser();
  const response = await browser.request('/auth/callback?state=unknown&code=unknown&binding=forged');
  assert.equal(response.status, 303);
  assert.equal(response.headers.get('location'), '/login?error=verification');
  assert.equal(browser.cookies.has('fpmeasure_session_dev'), false);
});

test('customer creates a product and link, imports real backend rows, filters and logs out', async () => {
  const browser = new Browser();
  await browser.login('report-owner');
  let response = await browser.post('/?/createWorkspace', { name: 'Orbit Studio' }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  const workspacePath = response.headers.get('location');
  response = await browser.post(workspacePath + '?/createProduct', {
    name: 'Orbit Notes', slug: 'orbit-notes', android_package: 'com.example.orbit', ios_app_id: '', web_url: '', currency: 'USD', timezone: 'UTC'
  }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  const productPath = response.headers.get('location');
  let html = await (await browser.request(productPath)).text();
  assert.match(html, /<h2>Store results<\/h2>/);
  assert.match(html, /No store reports yet/);
  assert.match(html, /No imported rows for this period/);
  assert.match(html, /<dt>Imported rows<\/dt><dd>0<\/dd>/);
  response = await browser.post(productPath + '?/createLink', { name: 'Launch', channel: 'google', country: 'PL', ad: 'launch' }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  response = await browser.post(productPath + '?/importReport', { kind: 'outcomes', source: 'synthetic-play', rows: JSON.stringify([
    { day: '2026-11-01', channel: 'google', campaign: 'launch', country: 'PL', platform: 'android', installs: 42 },
    { day: '2026-11-02', channel: 'google', campaign: 'zero-day', country: 'PL', platform: 'android', installs: 0, revenue: 0, currency: 'EUR' },
    { day: '2026-11-01', channel: 'google', campaign: 'usd-day', country: 'US', platform: 'android', installs: 3, revenue: 2, currency: 'USD' }
  ]) }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  html = await (await browser.request(productPath)).text();
  assert.match(html, /synthetic-play/);
  assert.match(html, />42</);
  assert.match(html, /Not reported/);
  assert.match(html, /EUR/);
  assert.match(html, /USD/);
  assert.match(html, /0\.00/);
  assert.match(html, /Launch/);
  assert.match(html, /Not reported<\/td><td>Not reported<\/td>/, 'Missing revenue currency stays explicitly unknown');
  // A link without ad spend or store results waits outside the table, and nothing is shown as zero.
  assert.match(html, /1 link with no ads or installs yet/);
  assert.doesNotMatch(html, /aria-label="Campaign results"/);
  // Spend that names the link and a platform gets a cost line; the store has not listed the link, so it stays unknown.
  response = await browser.post(productPath + '?/importReport', { kind: 'spend', source: 'synthetic-ads', rows: JSON.stringify([
    { day: '2026-11-01', channel: 'google', campaign: 'Launch', country: 'PL', currency: 'USD', spend: 12.5, clicks: 30, platform: 'android' },
    { day: '2026-11-01', channel: 'google', campaign: 'Launch', country: 'PL', currency: 'USD', spend: 4, clicks: 9 }
  ]) }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  html = await (await browser.request(productPath)).text();
  assert.match(html, /<th>Platform<\/th>/);
  assert.match(html, /<td>Android<\/td>/);
  assert.match(html, /<td>Not set<\/td>/);
  const campaigns = plain(html.slice(html.indexOf('aria-label="Campaign results"')).split('</table>')[0]);
  assert.match(campaigns, /Launch Google, Poland · ads on 1 Nov Android 12\.50 USD No report – Unknown – Unknown/);
  assert.match(campaigns, /Launch Google, Poland · ads on 1 Nov Not set 4\.00 USD – Unknown – Unknown – Unknown/);
  assert.equal(html.match(/No report has been imported, so installs are unknown/g).length, 1, 'A reason is written once, not per row');
  const linkPath = html.match(/href="(\/workspaces\/[^"]+\/links\/[^"]+)"/)[1];
  const detail = plain(await (await browser.request(linkPath)).text());
  assert.match(detail, /Ad spend 12\.50 USD Installs No report CPI Unknown ROAS Unknown/);
  assert.match(detail, /4\.00 USD of spend names no platform/);
  assert.doesNotMatch(detail, /iOS, App Store/, 'An Android campaign does not explain missing iOS installs');
  assert.doesNotMatch(html, /No cross-source CPI/);
  const filtered = await (await browser.request(productPath + '?since=2026-11-02&until=2026-11-02')).text();
  assert.doesNotMatch(filtered, />42</);
  assert.match(filtered, /zero-day/);
  assert.equal((await browser.request(productPath + '?since=bad-date')).status, 400);
  const wrongCsrf = await browser.post(productPath + '?/createLink', { name: 'Denied' }, 'wrong');
  assert.equal(wrongCsrf.status, 403);
  const malformed = await browser.post(productPath + '?/importReport', { kind: 'outcomes', source: 'bad', rows: '{broken' }, browser.csrf());
  assert.equal(malformed.status, 400);
  assert.match(await malformed.text(), /valid JSON array/);
  const stale = new Browser(); stale.cookies = new Map(browser.cookies);
  response = await browser.post('/auth/logout', {}, browser.csrf());
  assert.equal(response.status, 303);
  assert.equal(browser.cookies.has('fpmeasure_session_dev'), false);
  assert.equal((await browser.request(productPath)).status, 303);
  response = await stale.request(productPath);
  assert.equal(response.status, 303);
  assert.equal(response.headers.get('location'), '/login?error=expired');
  assert.equal(stale.cookies.has('fpmeasure_session_dev'), false);
});

test('iOS setup retains the provider token and produces a working shared store redirect', async () => {
  const browser = new Browser(); await browser.login('ios-owner');
  let response = await browser.post('/?/createWorkspace', { name: 'iOS Studio' }, browser.csrf());
  assert.equal(response.status, 303);
  const workspace = response.headers.get('location');
  assert.match(await (await browser.request(workspace)).text(), /name="apple_provider_token"/);
  response = await browser.post(workspace + '?/createProduct', { name: 'Orbit iOS', slug: 'orbit-ios', ios_app_id: '1234567890', apple_provider_token: '123456' }, browser.csrf());
  assert.equal(response.status, 303);
  const product = response.headers.get('location');
  response = await browser.post(product + '?/createLink', { name: 'iOS launch', channel: 'google', country: 'PL', ad: 'ios-launch' }, browser.csrf());
  assert.equal(response.status, 303);
  // A new link opens its own page, where the address for the ad is.
  assert.match(response.headers.get('location'), /\/links\/[^/?]+\?notice=created$/);
  const html = await (await browser.request(response.headers.get('location'))).text();
  assert.match(html, /Campaign link created/);
  const shared = html.match(/<input id="shared-url"[^>]*value="([^"]+)"/)[1];
  const destination = await fetch(shared + '?platform=ios', { redirect: 'manual' });
  assert.equal(destination.status, 302);
  const store = new URL(destination.headers.get('location'));
  assert.equal(store.hostname, 'apps.apple.com');
  assert.equal(store.searchParams.get('pt'), '123456');
  assert.ok(store.searchParams.get('ct'));
});

test('role changes apply to an existing browser session and foreign products are denied', async () => {
  const owner = new Browser(); const viewer = new Browser();
  await owner.login('roles-owner'); await viewer.login('roles-viewer');
  const workspace = await owner.post('/?/createWorkspace', { name: 'Role workspace' }, owner.csrf());
  const workspacePath = workspace.headers.get('location');
  const product = await owner.post(workspacePath + '?/createProduct', { name: 'Role App', slug: 'role-app', android_package: 'com.example.roles' }, owner.csrf());
  const productPath = product.headers.get('location');
  assert.equal((await viewer.request(productPath)).status, 403);
  const viewerMe = await fetch(backendOrigin + '/internal/app/me', { headers: { Authorization: 'App ' + appKey, 'X-Fpmeasure-Session': viewer.cookies.get('fpmeasure_session_dev') } }).then(r => r.json());
  const membersPath = workspacePath + '/members';
  let response = await owner.post(membersPath + '?/setMember', { account_id: viewerMe.account.id, role: 'viewer' }, owner.csrf());
  assert.equal(response.status, 303, await response.text());
  const html = await (await viewer.request(productPath)).text();
  assert.match(html, /Read-only access/);
  assert.doesNotMatch(html, /action="\?\/createLink"/);
  const viewerHome = plain(await (await viewer.request('/?workspace=' + workspacePath.split('/').pop())).text());
  assert.match(viewerHome, /Reuse the existing authorization for this workspace\. Your role allows read-only reports/);
  assert.equal((await viewer.post(productPath + '?/createLink', { name: 'No', channel: 'google', country: 'PL', ad: 'no' }, viewer.csrf())).status, 403);
  response = await owner.post(membersPath + '?/removeMember', { account_id: viewerMe.account.id }, owner.csrf());
  assert.equal(response.status, 303);
  assert.equal((await viewer.request(productPath)).status, 403);
});

const callback = 'http://127.0.0.1:59999/callback';
async function authorization(scopes = 'fpmeasure:read fpmeasure:write') {
  const verifier = randomBytes(32).toString('base64url');
  const response = await fetch(backendOrigin + '/authorize?' + new URLSearchParams({
    client_id: 'fixture-mcp', redirect_uri: callback, response_type: 'code',
    code_challenge: createHash('sha256').update(verifier).digest('base64url'), code_challenge_method: 'S256',
    resource: backendOrigin + '/mcp', scope: scopes, state: 'agent-state'
  }), { redirect: 'manual' });
  assert.equal(response.status, 302, await response.text());
  const url = new URL(response.headers.get('location'));
  assert.equal(url.origin, origin);
  return { path: url.pathname + url.search, handle: url.searchParams.get('request'), verifier };
}
async function redeem(response, verifier) {
  assert.equal(response.status, 303, (await response.text()) + '\n' + output.slice(-3000));
  const url = new URL(response.headers.get('location'));
  assert.equal(url.origin + url.pathname, callback);
  assert.equal(url.searchParams.get('state'), 'agent-state');
  assert.equal(url.searchParams.get('iss'), backendOrigin + '/');
  const tokens = await fetch(backendOrigin + '/token', { method: 'POST', body: new URLSearchParams({
    grant_type: 'authorization_code', client_id: 'fixture-mcp', redirect_uri: callback,
    code: url.searchParams.get('code'), code_verifier: verifier, resource: backendOrigin + '/mcp'
  }) });
  assert.equal(tokens.status, 200, await tokens.clone().text());
  return tokens.json();
}
async function ownGrants(browser) {
  return fetch(backendOrigin + '/internal/app/oauth/grants', { headers: {
    Authorization: 'App ' + appKey, 'X-Fpmeasure-Session': browser.cookies.get('fpmeasure_session_dev')
  } }).then(r => r.json());
}
async function mcp(token, name = 'list_products') {
  return fetch(backendOrigin + '/mcp', { method: 'POST', headers: {
    Authorization: 'Bearer ' + token, Accept: 'application/json, text/event-stream', 'Content-Type': 'application/json'
  }, body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: {} } }) });
}

test('new customer returns from login, creates a workspace, grants read access and revokes MCP', async () => {
  const browser = new Browser();
  const auth = await authorization();
  let response = await browser.request(auth.path);
  assert.equal(response.status, 303, await response.text());
  assert.equal(response.headers.get('location'), '/login');
  const cookie = response.headers.getSetCookie().find(c => c.startsWith('fpmeasure_oauth_dev='));
  assert.match(cookie, /HttpOnly/); assert.match(cookie, /SameSite=Lax/); assert.doesNotMatch(cookie, /Domain=/);
  await browser.login('oauth-owner', auth.path);
  let page = await browser.request(auth.path);
  let html = await page.text();
  assert.equal(page.status, 200, html);
  assert.match(html, /Connect Codex &lt;fixture(?:&gt;|>)/);
  assert.match(html, /Create a workspace to continue/);
  assert.doesNotMatch(html, /<fixture>/);
  assert.doesNotMatch(html, new RegExp(browser.cookies.get('fpmeasure_oauth_dev')));
  response = await browser.post('/oauth/authorize?/createWorkspace&request=' + auth.handle, { name: 'OAuth Studio' }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  assert.equal(response.headers.get('location'), auth.path);
  page = await browser.request(auth.path); html = await page.text();
  assert.match(html, /OAuth Studio/); assert.match(html, /Read reports and app settings/);
  assert.match(html, /http:\/\/127\.0\.0\.1:59999\/callback/);
  assert.doesNotMatch(html, /name="write"[^>]*checked/);
  assert.match(page.headers.get('content-security-policy'), /form-action 'self' http:\/\/127\.0\.0\.1:59999 https:\/\/identity\.example\.test;/);
  const ws = html.match(/name="workspace_id" value="([a-f0-9-]{36})" checked/)[1];
  const path = '/oauth/authorize?/decide&request=' + auth.handle;
  const values = { decision: 'approve', workspace_id: ws };
  assert.equal((await browser.post(path, values, 'wrong')).status, 403);
  assert.equal((await browser.request(path, { method: 'POST', headers: { origin: 'https://evil.example' }, body: new URLSearchParams({ _csrf: browser.csrf(), ...values }) })).status, 403);
  response = await browser.post(path, values, browser.csrf());
  const tokens = await redeem(response, auth.verifier);
  assert.equal(tokens.scope, 'fpmeasure:read');
  assert.equal(browser.cookies.has('fpmeasure_oauth_dev'), false);
  assert.equal((await mcp(tokens.access_token)).status, 200);
  assert.equal((await browser.request(auth.path)).status, 400);
  const listed = await browser.request('/connections'); html = await listed.text();
  assert.equal(listed.status, 200, html);
  assert.match(html, /OAuth Studio/); assert.match(html, /Codex &lt;fixture(?:&gt;|>)/); assert.match(html, /Active/);
  assert.doesNotMatch(html, new RegExp(tokens.access_token));
  assert.match(listed.headers.get('content-security-policy'), /form-action 'self' https:\/\/identity\.example\.test;/);
  assert.equal(listed.headers.get('referrer-policy'), 'strict-origin');
  const grant = (await ownGrants(browser))[0];
  assert.equal((await browser.post('/connections?/revoke', { grant_id: grant.id }, 'wrong')).status, 403);
  response = await browser.post('/connections?/revoke', { grant_id: grant.id }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  assert.equal((await mcp(tokens.access_token)).status, 401);
  assert.match(await (await browser.request('/connections')).text(), /Revoked/);
});

test('consent rejects request replacement, another account and write access for a viewer', async () => {
  const owner = new Browser(), viewer = new Browser();
  await owner.login('consent-owner'); await viewer.login('consent-viewer');
  const workspace = await owner.post('/?/createWorkspace', { name: 'Shared Studio' }, owner.csrf());
  const wsPath = workspace.headers.get('location'), ws = wsPath.split('/').at(-1);
  const viewerMe = await fetch(backendOrigin + '/internal/app/me', { headers: { Authorization: 'App ' + appKey, 'X-Fpmeasure-Session': viewer.cookies.get('fpmeasure_session_dev') } }).then(r => r.json());
  await owner.post(wsPath + '/members?/setMember', { account_id: viewerMe.account.id, role: 'viewer' }, owner.csrf());
  const auth = await authorization();
  assert.equal((await owner.request(auth.path)).status, 200);
  viewer.cookies.set('fpmeasure_oauth_dev', owner.cookies.get('fpmeasure_oauth_dev'));
  assert.equal((await viewer.request(auth.path)).status, 400);
  const other = await authorization();
  assert.equal((await owner.post('/oauth/authorize?/decide&request=' + other.handle, { decision: 'approve', workspace_id: ws }, owner.csrf())).status, 400);
  const tokens = await redeem(await owner.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'approve', workspace_id: ws, write: 'true' }, owner.csrf()), auth.verifier);
  assert.equal(tokens.scope, 'fpmeasure:read fpmeasure:write');
  const ownerGrant = (await ownGrants(owner))[0];
  assert.equal((await viewer.post('/connections?/revoke', { grant_id: ownerGrant.id }, viewer.csrf())).status, 403);
  const viewAuth = await authorization();
  const page = await viewer.request(viewAuth.path);
  assert.equal(page.status, 200); assert.match(await page.text(), /viewer/);
  const path = '/oauth/authorize?/decide&request=' + viewAuth.handle;
  let response = await viewer.post(path, { decision: 'approve', workspace_id: ws, write: 'true' }, viewer.csrf());
  assert.equal(response.status, 400, await response.clone().text());
  assert.match(await response.text(), /read access only/);
  response = await viewer.post(path, { decision: 'deny' }, viewer.csrf());
  assert.equal(response.status, 303, await response.text());
  assert.equal(new URL(response.headers.get('location')).searchParams.get('error'), 'access_denied');
  assert.deepEqual(await ownGrants(viewer), []);
});

test('one connection covers the workspaces you pick, and you can change them later', async () => {
  const browser = new Browser();
  await browser.login('many-workspaces');
  const ids = {};
  for (const name of ['Orbit <Studio>', 'Comet Lab', 'Third Place']) {
    const created = await browser.post('/?/createWorkspace', { name }, browser.csrf());
    ids[name] = created.headers.get('location').split('/').at(-1);
    await browser.post(`/workspaces/${ids[name]}?/createProduct`, { name: 'App in ' + name.slice(0, 5), slug: 'app', web_url: 'https://example.com/app', timezone: 'UTC', currency: 'USD' }, browser.csrf());
  }
  const [orbit, comet, third] = Object.values(ids);
  const auth = await authorization();
  let html = await (await browser.request(auth.path)).text();
  for (const id of [orbit, comet, third]) assert.match(html, new RegExp(`type="checkbox" name="workspace_id" value="${id}"`));
  assert.doesNotMatch(html, /name="workspace_id"[^>]*checked/);
  const path = '/oauth/authorize?/decide&request=' + auth.handle;
  let response = await browser.post(path, { decision: 'approve', write: 'true' }, browser.csrf());
  assert.equal(response.status, 400);
  html = await response.text();
  assert.match(html, /Select at least one workspace/);
  assert.match(html, /name="write"[^>]*checked/);
  // A refusal from the service keeps the choices too.
  response = await browser.post(path, { decision: 'approve', workspace_id: [orbit, 'missing'] }, browser.csrf());
  assert.equal(response.status, 400);
  html = await response.text();
  assert.match(html, new RegExp(`value="${orbit}"[^>]*checked`));
  assert.doesNotMatch(html, new RegExp(`value="${comet}"[^>]*checked`));
  assert.doesNotMatch(html, /name="write"[^>]*checked/);
  const tokens = await redeem(await browser.post(path, { decision: 'approve', workspace_id: [orbit, comet], write: 'true' }, browser.csrf()), auth.verifier);
  const apps = async () => (await (await mcp(tokens.access_token)).json()).result.structuredContent.result.map(app => app.workspace_name);
  assert.deepEqual(await apps(), ['Orbit <Studio>', 'Comet Lab']);

  html = await (await browser.request('/connections')).text();
  assert.match(html, /Orbit &lt;Studio(?:&gt;|>)/); assert.match(html, /Comet Lab/);
  assert.match(html, new RegExp(`<option value="${third}"`));
  assert.doesNotMatch(html, new RegExp(`<option value="${orbit}"`));
  const grant = (await ownGrants(browser))[0].id;
  assert.equal((await browser.post('/connections?/addWorkspace', { grant_id: grant, workspace_id: third }, 'wrong')).status, 403);
  response = await browser.post('/connections?/addWorkspace', { grant_id: grant, workspace_id: third }, browser.csrf());
  assert.equal(response.status, 303, await response.text());
  assert.deepEqual(await apps(), ['Orbit <Studio>', 'Comet Lab', 'Third Place']);
  for (const id of [orbit, comet]) {
    response = await browser.post('/connections?/removeWorkspace', { grant_id: grant, workspace_id: id }, browser.csrf());
    assert.equal(response.status, 303, await response.text());
  }
  assert.deepEqual(await apps(), ['Third Place']);
  assert.doesNotMatch(await (await browser.request('/connections')).text(), /removeWorkspace/);
  response = await browser.post('/connections?/removeWorkspace', { grant_id: grant, workspace_id: third }, browser.csrf());
  assert.equal(response.status, 400);
  assert.match(await response.text(), /Revoke the connection instead/);

  const stranger = new Browser();
  await stranger.login('stranger');
  assert.equal((await stranger.post('/connections?/addWorkspace', { grant_id: grant, workspace_id: orbit }, stranger.csrf())).status, 403);
});

/** Sign in, create workspaces and connect an AI client to some of them. */
async function person(subject, names, connected = []) {
  const browser = new Browser(), email = subject + '@example.com', ids = {};
  await browser.login(subject, '/', email);
  for (const name of names) ids[name] = (await browser.post('/?/createWorkspace', { name }, browser.csrf())).headers.get('location').split('/').at(-1);
  if (!connected.length) return { browser, email, ids };
  const auth = await authorization();
  await browser.request(auth.path);
  const tokens = await redeem(await browser.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'approve', workspace_id: connected.map(name => ids[name]) }, browser.csrf()), auth.verifier);
  return { browser, email, ids, token: tokens.access_token, grant: (await ownGrants(browser))[0].id };
}
const accountId = async browser => (await (await fetch(backendOrigin + '/internal/app/me', { headers: { Authorization: 'App ' + appKey, 'X-Fpmeasure-Session': browser.cookies.get('fpmeasure_session_dev') } })).json()).account.id;
/** Names of the workspaces an AI client can use. */
async function reach(token) {
  const answer = await (await mcp(token, 'list_workspaces')).json();
  return answer.result.structuredContent.result.map(item => item.name).sort();
}
const opens = async (browser, name) => (await (await browser.request('/')).text()).includes(name);

test('adding another Google account connects both accounts to the AI client of this one', async () => {
  const other = await person('second-google', ['Shop <b>', 'Blog']);
  const me = await person('first-google', ['Mine'], ['Mine']);
  const { Blog: blog, 'Shop <b>': shop } = other.ids;

  const page = await (await me.browser.request('/connections')).text();
  assert.match(page, /signed in as first-google@example\.com/); assert.match(page, /Add another Google account/);
  assert.equal((await me.browser.post('/connections?/otherAccount', {}, 'wrong')).status, 403);
  const start = await me.browser.chooseAccount();
  assert.equal(new URL(start.headers.get('location')).searchParams.get('prompt'), 'select_account');
  const session = me.browser.cookies.get('fpmeasure_session_dev');
  let response = await me.browser.returnFrom(start, 'second-google', other.email);
  assert.equal(response.status, 303, await response.text());
  const path = response.headers.get('location');
  assert.match(path, /^\/connections\/account\/[\w-]{43}$/);
  assert.equal(me.browser.cookies.get('fpmeasure_session_dev'), session);
  assert.equal(me.browser.cookies.has('fpmeasure_link_dev'), false);

  let html = await (await me.browser.request(path)).text();
  assert.match(html, /second-google@example\.com/); assert.match(html, /first-google@example\.com/);
  assert.match(html, /Shop &lt;b(?:&gt;|>)/);
  // Everything is ticked, so the usual case takes one press.
  for (const id of [shop, blog, me.ids.Mine]) assert.match(html, new RegExp(`name="workspace_id" value="${id}"[^>]*checked`));
  assert.match(html, new RegExp(`name="grant_id" value="${me.grant}"[^>]*checked`));
  assert.match(html, /Can read data/); assert.match(html, /on \d{4}-\d{2}-\d{2} at \d{2}:\d{2} UTC/);
  assert.match(html, /From second-google@example\.com\. first-google@example\.com will become an owner too/);
  assert.match(html, /From first-google@example\.com\. second-google@example\.com will become an owner too/);
  assert.equal((await other.browser.request(path)).status, 400);
  response = await me.browser.post(path, {}, me.browser.csrf());
  assert.equal(response.status, 400);
  html = await response.text();
  assert.match(html, /Select at least one workspace/);
  assert.doesNotMatch(html, /name="(?:grant_id|workspace_id)"[^>]*checked/);
  response = await me.browser.post(path, { workspace_id: [shop, me.ids.Mine], grant_id: me.grant }, me.browser.csrf());
  assert.equal(response.status, 303, await response.text());
  assert.equal(response.headers.get('location'), '/connections?account=added');
  html = await (await me.browser.request('/connections?account=added')).text();
  assert.match(html, /Both accounts can now open the workspaces you chose/);
  assert.match(html, /Shop &lt;b(?:&gt;|>)/); assert.doesNotMatch(html, /Blog/);
  assert.deepEqual(await reach(me.token), ['Mine', 'Shop <b>']);
  assert.equal(await opens(other.browser, 'Mine'), true);
  assert.equal((await me.browser.request(path)).status, 400);
  // To undo it, the person has to tell the two owners apart.
  html = await (await me.browser.request(`/workspaces/${shop}/members`)).text();
  assert.equal(html.match(/class="member-row"/g).length, 2);
  assert.equal(html.match(/>You</g).length, 1);
});

test('the AI client may be on the other account: it gets the apps of this one', async () => {
  const connected = await person('has-claude', ['Colours'], ['Colours']);
  const me = await person('no-claude', ['Sleep']);
  const page = await (await me.browser.request('/connections')).text();
  assert.match(page, /No AI connections on this account/);
  const proven = await me.browser.returnFrom(await me.browser.chooseAccount(), 'has-claude', connected.email);
  const path = proven.headers.get('location');
  const html = await (await me.browser.request(path)).text();
  assert.match(html, new RegExp(`name="grant_id" value="${connected.grant}"[^>]*checked`));
  assert.match(html, /Connected by has-claude@example\.com/);
  const response = await me.browser.post(path, { workspace_id: [connected.ids.Colours, me.ids.Sleep], grant_id: connected.grant }, me.browser.csrf());
  assert.equal(response.headers.get('location'), '/connections?account=added', await response.clone().text());
  assert.deepEqual(await reach(connected.token), ['Colours', 'Sleep']);
  assert.equal(await opens(me.browser, 'Colours'), true);
});

test('an empty second account says so and lets you pick another one', async () => {
  const empty = await person('empty-google', []), right = await person('right-google', ['Right app'], ['Right app']);
  const me = await person('picks-wrong', ['Mine too']);
  let path = (await me.browser.returnFrom(await me.browser.chooseAccount(), 'empty-google', empty.email)).headers.get('location');
  const page = await me.browser.request(path), html = await page.text();
  assert.match(html, /empty-google@example\.com does not own any workspaces in InstallTally and has no AI clients connected/);
  assert.match(html, /action="\/connections\?\/otherAccount"/); assert.match(html, /Choose a different account/);
  // The button goes to Google, and browsers apply form-action to that redirect too.
  assert.match(page.headers.get('content-security-policy'), /form-action 'self' https:\/\/identity\.example\.test;/);
  // Sharing with an empty account is still possible, but never preselected.
  assert.match(html, /Mine too/); assert.doesNotMatch(html, /name="workspace_id"[^>]*checked/);
  path = (await me.browser.returnFrom(await me.browser.chooseAccount(), 'right-google', right.email)).headers.get('location');
  const next = await (await me.browser.request(path)).text();
  assert.doesNotMatch(next, /does not own any workspaces/); assert.match(next, /Right app/);
  assert.match(next, new RegExp(`name="grant_id" value="${right.grant}"[^>]*checked`));
});

test('a second account that only views your workspace is as empty as one without any', async () => {
  const viewer = await person('viewer-google', []), me = await person('owner-google', ['Seen', 'Not seen'], ['Seen']);
  await me.browser.post('/workspaces/' + me.ids.Seen + '/members?/setMember', { account_id: await accountId(viewer.browser), role: 'viewer' }, me.browser.csrf());
  const path = (await me.browser.returnFrom(await me.browser.chooseAccount(), 'viewer-google', viewer.email)).headers.get('location');
  const html = await (await me.browser.request(path)).text();
  assert.match(html, /viewer-google@example\.com does not own any workspaces/);
  assert.match(html, /Both accounts already have access/); // Proves that the viewer was really added.
  // One press must not make a viewer the owner of the other workspace.
  assert.match(html, /Not seen/); assert.doesNotMatch(html, /name="workspace_id"[^>]*checked/);
});

test('a second account with only an AI client is not called empty', async () => {
  const host = await person('host-google', ['Hosted']), client = await person('client-google', []), me = await person('asks-google', ['Own']);
  await host.browser.post('/workspaces/' + host.ids.Hosted + '/members?/setMember', { account_id: await accountId(client.browser), role: 'viewer' }, host.browser.csrf());
  const auth = await authorization();
  await client.browser.request(auth.path);
  await redeem(await client.browser.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'approve', workspace_id: host.ids.Hosted }, client.browser.csrf()), auth.verifier);
  const path = (await me.browser.returnFrom(await me.browser.chooseAccount(), 'client-google', client.email)).headers.get('location');
  const html = await (await me.browser.request(path)).text();
  assert.doesNotMatch(html, /does not own any workspaces/);
  assert.match(html, /Connected by client-google@example\.com/); assert.match(html, /name="workspace_id"[^>]*checked/);
});

test('an AI connection that ended meanwhile asks you to choose again and adds nothing', async () => {
  const other = await person('third-google', ['Late shop']);
  const me = await person('fourth-google', ['Here'], ['Here']);
  const proven = await me.browser.returnFrom(await me.browser.chooseAccount(), 'third-google', other.email);
  const path = proven.headers.get('location');
  await me.browser.post('/connections?/revoke', { grant_id: me.grant }, me.browser.csrf());
  let response = await me.browser.post(path, { workspace_id: other.ids['Late shop'], grant_id: me.grant }, me.browser.csrf());
  assert.equal(response.status, 403);
  const html = await response.text();
  assert.match(html, /AI connection you selected has ended/); assert.doesNotMatch(html, /name="grant_id"/);
  assert.equal(await opens(me.browser, 'Late shop'), false);
  response = await me.browser.post(path, { workspace_id: other.ids['Late shop'] }, me.browser.csrf());
  assert.equal(response.status, 303, await response.text());
  assert.equal(await opens(me.browser, 'Late shop'), true);
});

test('another Google account can be added while an AI client is being connected', async () => {
  const other = await person('consent-second', ['Extra shop', 'Extra blog']);
  const me = await person('consent-first', ['Main']);
  const auth = await authorization();
  let page = await me.browser.request(auth.path), html = await page.text();
  assert.match(html, /Signed in as consent-first@example\.com/); assert.match(html, /Add another Google account/);
  // Browsers apply form-action to the redirect to Google too.
  assert.match(page.headers.get('content-security-policy'), /form-action [^;]*https:\/\/identity\.example\.test/);
  const add = '/oauth/authorize?/anotherAccount&request=' + auth.handle;
  assert.equal((await me.browser.post(add, {}, 'wrong')).status, 403);
  const start = await me.browser.chooseAccount(add);
  assert.equal(new URL(start.headers.get('location')).searchParams.get('prompt'), 'select_account');
  const back = await me.browser.returnFrom(start, 'consent-second', other.email);
  assert.equal(back.headers.get('location'), auth.path);
  html = await (await me.browser.request(auth.path)).text();
  for (const id of [me.ids.Main, other.ids['Extra shop'], other.ids['Extra blog']]) assert.match(html, new RegExp(`name="workspace_id" value="${id}"[^>]*checked`));
  assert.match(html, /From consent-second@example\.com/);
  assert.equal(await opens(me.browser, 'Extra shop'), false, 'nothing is added before you allow the connection');
  // A refused form keeps the added account.
  let response = await me.browser.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'approve' }, me.browser.csrf());
  assert.equal(response.status, 400);
  html = await response.text();
  assert.match(html, /Select at least one workspace/); assert.match(html, new RegExp(`value="${other.ids['Extra shop']}"`));
  response = await me.browser.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'approve', workspace_id: [me.ids.Main, other.ids['Extra shop']] }, me.browser.csrf());
  const tokens = await redeem(response, auth.verifier);
  assert.deepEqual(await reach(tokens.access_token), ['Extra shop', 'Main']);
  assert.equal(await opens(me.browser, 'Extra shop'), true); assert.equal(await opens(me.browser, 'Extra blog'), false);
});

test('what you ticked stays when you add another account, and a refusal shares nothing', async () => {
  const first = await person('keeps-first', ['First shop', 'First blog']), second = await person('keeps-second', ['Second shop']);
  const me = await person('keeps-choice', ['One', 'Two', 'Three']);
  const auth = await authorization(), add = '/oauth/authorize?/anotherAccount&request=' + auth.handle, decide = '/oauth/authorize?/decide&request=' + auth.handle;
  const ticked = async () => [...(await (await me.browser.request(auth.path)).text()).matchAll(/name="(?:workspace_id|write)" value="([^"]+)"[^>]*checked/g)].map(match => match[1]).sort();
  await me.browser.request(auth.path);
  /** Press the button with this choice in the form, as a browser sends it. */
  const go = async (offered, workspace_id, write, other) => me.browser.returnFrom(
    await me.browser.chooseAccount(add, { offered, workspace_id, ...(write ? { write: 'true' } : {}) }), other.email.split('@')[0], other.email);
  const { One: one, Two: two, Three: three } = me.ids, { 'First shop': shop, 'First blog': blog } = first.ids;
  await go([one, two, three], [one, three], true, first);
  assert.deepEqual(await ticked(), [one, three, blog, shop, 'true'].sort());
  await go([one, two, three, blog, shop], [one, shop], true, second);
  assert.deepEqual(await ticked(), [one, shop, second.ids['Second shop'], 'true'].sort());
  // The same account again changes nothing, and does not claim it is empty.
  await go([one, two, three, blog, shop, second.ids['Second shop']], [one, shop], false, first);
  assert.deepEqual(await ticked(), [one, shop].sort());
  assert.doesNotMatch(await (await me.browser.request(auth.path)).text(), /no more workspaces to add/);

  // A sixth account would push out the first one.
  const kept = me.browser.cookies.get('fpmeasure_oauth_dev'), parts = kept.split('.');
  me.browser.cookies.set('fpmeasure_oauth_dev', [parts[0], parts[1], '', Array(5).fill('a'.repeat(43)).join('~')].join('.'));
  let response = await me.browser.chooseAccount(add);
  assert.equal(response.status, 400);
  assert.match(await response.text(), /up to 5 accounts/);
  me.browser.cookies.set('fpmeasure_oauth_dev', kept);

  // Nothing is shared when one of the selected workspaces cannot be connected.
  response = await me.browser.post(decide, { decision: 'approve', workspace_id: [one, shop, 'gone'] }, me.browser.csrf());
  assert.equal(response.status, 400);
  assert.match(await response.text(), /no longer available/);
  response = await me.browser.post(decide, { decision: 'approve', workspace_id: [one, shop], write: 'true' }, me.browser.csrf());
  assert.equal(response.status, 303, await response.text());
  assert.equal(await opens(me.browser, 'First shop'), true); assert.equal(await opens(me.browser, 'Second shop'), false);
});

test('more workspaces than a cookie holds are never ticked for you, and cancelling still works', async () => {
  const other = await person('many-other', ['Many shop']);
  const me = await person('many-me', ['Many own']);
  const auth = await authorization(), add = '/oauth/authorize?/anotherAccount&request=' + auth.handle;
  await me.browser.request(auth.path);
  const many = Array.from({ length: 51 }, (_, n) => `workspace-${n}`);
  await me.browser.returnFrom(await me.browser.chooseAccount(add, { offered: [...many, me.ids['Many own']], write: 'true' }), 'many-other', other.email);
  const html = await (await me.browser.request(auth.path)).text();
  assert.match(html, /Many shop/); assert.doesNotMatch(html, /name="workspace_id"[^>]*checked/);
  assert.match(html, /name="write"[^>]*checked/);
  const cancelled = await me.browser.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'deny', workspace_id: many }, me.browser.csrf());
  assert.equal(cancelled.status, 303, await cancelled.text());
  assert.equal(new URL(cancelled.headers.get('location')).searchParams.get('error'), 'access_denied');
});

test('a new account can connect an AI client with only the apps of another account', async () => {
  const other = await person('owns-apps', ['Only here']);
  const me = await person('owns-nothing', []);
  const auth = await authorization();
  assert.match(await (await me.browser.request(auth.path)).text(), /Create a workspace to continue[\s\S]*Add another Google account/);
  await me.browser.returnFrom(await me.browser.chooseAccount('/oauth/authorize?/anotherAccount&request=' + auth.handle), 'owns-apps', other.email);
  const html = await (await me.browser.request(auth.path)).text();
  assert.doesNotMatch(html, /Create a workspace to continue/);
  const response = await me.browser.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'approve', workspace_id: other.ids['Only here'] }, me.browser.csrf());
  assert.deepEqual(await reach((await redeem(response, auth.verifier)).access_token), ['Only here']);
});

test('a wrong or cancelled choice returns to the connection, and cancelling it adds nothing', async () => {
  const other = await person('declined-second', ['Declined shop']);
  const me = await person('declined-first', ['Kept']);
  const auth = await authorization(), add = '/oauth/authorize?/anotherAccount&request=' + auth.handle;
  await me.browser.request(auth.path);
  let back = await me.browser.returnFrom(await me.browser.chooseAccount(add), 'declined-first', me.email);
  assert.equal(back.headers.get('location'), auth.path + '&account=same_account');
  assert.match(await (await me.browser.request(auth.path + '&account=same_account')).text(), /already signed in as declined-first@example\.com[\s\S]*Kept/);
  await me.browser.chooseAccount(add);
  back = await me.browser.request('/auth/callback?error=access_denied');
  assert.equal(back.headers.get('location'), auth.path + '&account=failed');
  await me.browser.returnFrom(await me.browser.chooseAccount(add), 'declined-second', other.email);
  assert.match(await (await me.browser.request(auth.path)).text(), /Declined shop/);
  const response = await me.browser.post('/oauth/authorize?/decide&request=' + auth.handle, { decision: 'deny' }, me.browser.csrf());
  assert.equal(new URL(response.headers.get('location')).searchParams.get('error'), 'access_denied');
  assert.equal(await opens(me.browser, 'Declined shop'), false);
});

test('choosing the same or a new Google account explains itself and keeps you signed in', async () => {
  const browser = new Browser();
  await browser.login('only-google');
  for (const [subject, message] of [['only-google', /already signed in with that account|already signed in as/], ['never-seen-google', /has not used InstallTally yet/]]) {
    const start = await browser.chooseAccount();
    const response = await browser.returnFrom(start, subject);
    assert.equal(response.status, 303);
    const page = await browser.request(response.headers.get('location'));
    assert.equal(page.status, 200);
    assert.match(await page.text(), message);
  }
  // Leaving Google without choosing an account ends on the same page.
  await browser.chooseAccount();
  const cancelled = await browser.request('/auth/callback?error=access_denied');
  assert.equal(cancelled.headers.get('location'), '/connections?account=failed');
  assert.match(await (await browser.request('/connections?account=failed')).text(), /could not be confirmed/);
});

test('an ordinary sign-in started after adding an account wins', async () => {
  const browser = new Browser();
  await browser.login('switcher');
  await browser.chooseAccount();
  assert.equal(browser.cookies.has('fpmeasure_link_dev'), true);
  await browser.login('switched');
  assert.equal(browser.cookies.has('fpmeasure_link_dev'), false);
});

test('an OAuth request opened during login cannot replace that login continuation', async () => {
  const browser = new Browser(), original = await authorization();
  assert.equal((await browser.request(original.path)).status, 303);
  const start = await browser.startLogin();
  assert.equal(start.status, 303);
  const authorizationUrl = new URL(start.headers.get('location'));
  const replacement = await authorization();
  assert.equal((await browser.request(replacement.path)).status, 303);
  const code = Buffer.from(JSON.stringify({ subject: 'continuation-owner', nonce: authorizationUrl.searchParams.get('nonce'), challenge: authorizationUrl.searchParams.get('code_challenge') })).toString('base64url');
  const completed = await browser.request('/auth/callback?' + new URLSearchParams({ state: authorizationUrl.searchParams.get('state'), code }));
  assert.equal(completed.status, 303);
  assert.equal(completed.headers.get('location'), '/');
  assert.equal(browser.cookies.has('fpmeasure_oauth_dev'), false);
  assert.deepEqual(await ownGrants(browser), []);
  assert.equal((await browser.request('/oauth/authorize?request=invalid')).status, 400);
  assert.equal((await browser.request(original.path + '&request=' + replacement.handle)).status, 400);
});

test('public login has bounded throttling and no arbitrary redirect parameter', async () => {
  const browser = new Browser();
  let response;
  for (let i = 0; i < 12; i++) response = await browser.request('/auth/start?next=https://evil.example', { method: 'POST', headers: { origin } });
  assert.equal(response.status, 429);
  assert.equal(response.headers.get('retry-after'), '60');
});

test('adding another Google account shares the sign-in limit', async () => {
  const browser = new Browser();
  await browser.login('eager');
  let response;
  for (let i = 0; i < 12; i++) response = await browser.post('/connections?/otherAccount', {}, browser.csrf());
  assert.equal(response.status, 429);
  assert.match(await response.text(), /Too many sign-in attempts/);
  assert.equal((await browser.request('/auth/start', { method: 'POST', headers: { origin } })).status, 429);
});

test('a runtime origin different from the compiled origin fails closed', async () => {
  const mismatchPort = await port();
  const mismatch = launch(process.execPath, ['build'], {
    ORIGIN: 'https://different-app.example.test', HOST: '127.0.0.1', PORT: String(mismatchPort),
    FPMEASURE_SERVICE_URL: backendOrigin, FPMEASURE_APP_KEY: appKey,
    FPMEASURE_IDENTITY_ORIGIN: 'https://identity.example.test'
  });
  try {
    const url = `http://127.0.0.1:${mismatchPort}/login`;
    await ready(url, mismatch, status => status === 503);
    const response = await fetch(url);
    assert.equal(response.status, 503);
    assert.match(response.headers.get('cache-control'), /no-store/);
    assert.match(await response.text(), /origin does not match/);
  } finally { await stop(mismatch); }
});

test('client output contains no backend credentials or server-only implementation', async () => {
  async function files(directory) {
    const paths = [];
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      if (entry.isDirectory()) paths.push(...await files(`${directory}/${entry.name}`));
      else paths.push(`${directory}/${entry.name}`);
    }
    return paths;
  }
  for (const path of await files('build/client')) {
    if (!/\.(js|html|json)$/.test(path)) continue;
    const text = await readFile(path, 'utf8');
    assert.ok(!text.includes(appKey), path);
    assert.ok(!text.includes('FPMEASURE_APP_KEY'), path);
    assert.ok(!text.includes('fixture-client-secret'), path);
  }
});

async function storeProduct(browser) {
  const home = await (await browser.request('/')).text();
  const workspace = home.match(/href="(\/workspaces\/[^"/?]+)"/)[1];
  const listing = await (await browser.request(workspace)).text();
  return listing.match(/href="(\/workspaces\/[^"/?]+\/products\/[^"/?]+)"/)[1];
}

test('store report pages retain provenance, revision pagination, missing values and safe dimensions', async () => {
  // A fresh app process isolates this suite from the earlier sign-in rate budget.
  // Keep the real production limiter and the existing disposable backend intact.
  await stop(appProcess);
  appProcess = launch(process.execPath, ['build'], {
    ORIGIN: origin, HOST: '127.0.0.1', PORT: new URL(origin).port,
    FPMEASURE_SERVICE_URL: backendOrigin, FPMEASURE_APP_KEY: appKey,
    FPMEASURE_WEBSITE_URL: 'https://fpmeasure.example',
    FPMEASURE_IDENTITY_ORIGIN: 'https://identity.example.test', BODY_SIZE_LIMIT: '1M'
  });
  await ready(origin + '/login', appProcess);
  const browser = new Browser(); await browser.login('store-owner');
  const product = await storeProduct(browser);
  const overview = await (await browser.request(product)).text();
  assert.match(overview, /Google Play reports/);
  // Store results dashboard: the stores' own numbers, never added together.
  assert.match(overview, /<h2>Store results<\/h2>/);
  assert.match(overview, /<dt>Acquisitions<\/dt><dd>12<\/dd>/);
  assert.match(overview, /<dt>Store-listing visitors<\/dt><dd>130<\/dd>/);
  assert.match(overview, /1 day is missing numbers for some countries/);
  assert.match(overview, /<dt>First-time downloads<\/dt>(?:<!--[^>]*-->)*<dd><small>at least<\/small> 12<\/dd>/, 'one day has only a detailed report, which leaves small groups out');
  const covered = await (await browser.request(product + '?since=2026-10-30&until=2026-10-30')).text();
  assert.match(covered, /<dt>First-time downloads<\/dt>(?:<!--[^>]*-->)*<dd>7<\/dd>/, 'the standard report covers the whole app');
  assert.match(overview, /<dt>Redownloads<\/dt>(?:<!--[^>]*-->)*<dd class="hidden-count">Hidden by Apple<\/dd>/);
  assert.match(overview, /Apple hides small counts/);
  assert.match(overview, /class="day-bars-plot" role="img" aria-label="Store-listing acquisitions per day/);
  assert.match(overview, /Google Play search/);
  assert.doesNotMatch(overview, /<img src=x/);
  assert.match(overview, new RegExp(`${product}/sources/play`));
  const path = product + '/sources/play';
  let response = await browser.request(path + '?month=2026-10&breakdown=country&limit=1');
  assert.equal(response.status, 200);
  let html = await response.text();
  assert.match(html, /Store-listing acquisitions/);
  assert.match(html, /Visit date/);
  assert.match(html, /2026-11-02T00:00:00/);
  // Since 2026-11-06 the page shows neutral guidance: a denial is not proof of a broken key.
  assert.match(html, /Store report access was denied/);
  assert.match(html, /Automatic worker/);
  assert.match(html, /Heartbeat expired/);
  assert.match(html, /Worker state does not prove report freshness/);
  assert.match(html, />12</);
  assert.match(html, /revision=1/);
  const next = html.match(/href="([^"]+)"[^>]*>Next rows/)[1].replaceAll('&amp;', '&');
  const nextUrl = new URL(next, origin + path);
  html = await (await browser.request(nextUrl.pathname + nextUrl.search)).text();
  assert.match(html, /2026-10-02/);
  assert.match(html, /Not reported/);
  assert.doesNotMatch(html, />12</);
  assert.equal((await browser.request(path + '?month=2026-10&breakdown=country&offset=1')).status, 400);
  html = await (await browser.request(path + '?month=2026-10&breakdown=traffic_source')).text();
  assert.match(html, /UTM campaign/);
  assert.match(html, /launch/);
  assert.match(html, /&lt;img/);
  assert.doesNotMatch(html, /<img src=x|pubsite_prod|private_key|fixture-client-secret/);
  assert.match(response.headers.get('x-robots-tag'), /noindex/);
  html = await (await browser.request(product + '/sources/empty')).text();
  assert.match(html, /No store reports yet/);
  assert.match(html, /Not configured/);
  assert.match(html, /does not mean zero/);
});

test('an owner creates an API key, sees it once, uses it and revokes it', async () => {
  const browser = new Browser(); await browser.login('api-key-owner');
  const workspace = (await browser.post('/?/createWorkspace', { name: 'API Studio' }, browser.csrf())).headers.get('location');
  const path = workspace + '/api-keys';
  assert.ok((await (await browser.request(workspace)).text()).includes(`href="${path}"`), 'the workspace page links to its API keys');
  let html = await (await browser.request(path)).text();
  assert.match(html, /No API keys yet/);
  const requestId = html.match(/name="request_id" value="([^"]+)"/)[1];
  const fields = { name: 'Nightly <export>', access: 'read', request_id: requestId };
  let response = await browser.post(path + '?/create', fields, browser.csrf());
  assert.equal(response.status, 200);
  assert.match(response.headers.get('cache-control') ?? '', /no-store/);
  html = await response.text();
  const key = html.match(/itk_[A-Za-z0-9_-]{43}/)[0];
  assert.match(html, /will not be shown again/);
  assert.doesNotMatch(html, /Nightly <export>/);
  const use = () => fetch(backendOrigin + '/v1/products', { headers: { authorization: 'Bearer ' + key } });
  assert.equal((await use()).status, 200);
  response = await browser.post(path + '?/create', fields, browser.csrf());
  assert.equal(response.status, 400);
  html = await response.text();
  assert.match(html, /already created/);
  assert.equal(html.match(/name="key_id"/g).length, 1, 'a form sent twice makes one key');
  assert.ok(!html.includes(requestId), 'the next form gets a new ID');
  html = await (await browser.request(path)).text();
  assert.ok(!html.includes(key), 'a reload never shows the key again');
  assert.match(html, /Nightly &lt;export>/);
  assert.match(html, /Read only/);
  const keyId = html.match(/name="key_id" value="([^"]+)"/)[1];
  assert.equal((await browser.post(path + '?/revoke', { key_id: keyId }, 'wrong')).status, 403);
  assert.equal((await use()).status, 200);
  assert.equal((await browser.post(path + '?/revoke', { key_id: keyId }, browser.csrf())).status, 303);
  assert.equal((await use()).status, 401);
  html = await (await browser.request(path)).text();
  assert.match(html, /No active API keys/);
  assert.match(html, /Expired and revoked keys \(1\)[\s\S]*Revoked/);
  assert.doesNotMatch(html, /name="key_id"/);
  response = await browser.post(path + '?/create', { name: '', access: 'read', request_id: requestId }, browser.csrf());
  assert.equal(response.status, 400);
  assert.match(await response.text(), /Key name must contain/);
  const stranger = new Browser(); await stranger.login('api-key-stranger');
  assert.equal((await stranger.request(path)).status, 403);
});

test('ad spend, revenue and return show limits for the ads, never a campaign result', async () => {
  const browser = new Browser(); await browser.login('economics-owner');
  const product = await storeProduct(browser);
  const page = async (/** @type {string} */ query = '') => (await (await browser.request(product + query)).text()).replace(/<!--[^>]*-->/g, '');
  const html = await page();
  assert.match(html, /<dt>All proceeds after Apple’s commission and tax<\/dt><dd>1,209 USD<\/dd>/);
  const block = html.slice(html.indexOf('id="apple-results"')).split('</article>')[0];
  assert.match(block, /Ad days covered by Apple’s reports so far: 2 \(2026-12-11 to 2026-12-12\)\./);
  assert.match(block, /<dt>Ad spend<\/dt><dd>64\.00 PLN<\/dd>/);
  assert.match(html, /Purchases 2026-12-11 to 2026-12-12/);
  assert.match(block, /Another 11\.00 PLN of ad spend is on days without a complete report, so it is left out\./);
  assert.match(block, /<dt>Cost per download from an ad<\/dt><dd><small>at least<\/small> 0\.23 PLN<\/dd>/);
  assert.match(block, /<dt>Return on ad spend so far<\/dt><dd><small>at most<\/small> 53%<\/dd>/);
  assert.match(block, /which of the 280 first-time downloads came from an ad\. Both figures assume that all of them did\. For example, if ads brought half of them, and those people paid like the rest, each cost 0\.46 PLN and the return is about 27%\. The real share is unknown and may be lower\./);
  assert.match(block, /averaged 140 downloads a day on these days and 94 a day in the 10 days before\. This does not show how many the ads brought\./);
  assert.doesNotMatch(block, /extra download/, 'an increase is never credited to the ads: not every ad is known');
  assert.match(block, /34\.00 PLN \(8\.50 USD\)/);
  assert.match(block, /Even if every download came from an ad, the ads have not paid for themselves yet\./);
  // Google Play has spend but no report: say so, with no number.
  assert.match(html, /You spent 25\.50 PLN on Android ads\. Google Play has not reported those days yet\./);
  assert.match(html, /does not know whether 7\.00 PLN of ad spend was for Android or iOS/);
  assert.doesNotMatch(html, /NaN|undefined/);
  // Days before the ads have revenue, but no spend to compare it with.
  const quiet = await page('?since=2026-12-01&until=2026-12-10');
  assert.doesNotMatch(quiet, /Ad spend and return/);
  assert.match(quiet, /<dt>Days with data<\/dt><dd>10<\/dd>/, 'proceeds before the first purchases report are unknown, not zero');
  // Payments after the selected day count: the dates choose the ads and the downloads.
  const first = await page('?since=2026-12-11&until=2026-12-11');
  assert.match(first, /<dt>Return on ad spend so far<\/dt><dd><small>at most<\/small> 113%<\/dd>/);
  assert.match(first, /This does not prove that the ads paid for themselves\. They did only if the people who came from an ad paid at least 30\.00 PLN of this money\./);
});

test('a campaign link page explains missing numbers, takes a readable name and can be archived', async () => {
  const browser = new Browser(); await browser.login('store-owner');
  const product = await storeProduct(browser);
  const created = await browser.post(product + '?/createLink', { name: 'pl_unlisted_2026', channel: 'google', country: 'PL', ad: 'unlisted' }, browser.csrf());
  assert.equal(created.status, 303);
  const path = created.headers.get('location').split('?')[0];
  let html = await (await browser.request(path)).text();
  // The link is new and the fixture reports are from autumn 2026, so both stores are simply not there yet.
  assert.match(plain(html), /Waiting for Google Play The report ends on \d+ \w+( \d{4})?\. This link was created on \d+ \w+\./);
  assert.match(plain(html), /Waiting for the App Store The report ends on \d+ \w+( \d{4})?\. This link was created on/);
  assert.doesNotMatch(html, /Not listed yet|undefined/);

  assert.equal((await browser.post(path + '?/rename', { label: 'Baby in 3D, Poland' }, 'wrong')).status, 403);
  assert.equal((await browser.post(path + '?/rename', { label: 'x'.repeat(81) }, browser.csrf())).status, 400);
  assert.equal((await browser.post(path + '?/rename', { label: 'Baby in 3D, Poland' }, browser.csrf())).status, 303);
  html = await (await browser.request(path)).text();
  assert.match(html, /<h1[^>]*>Baby in 3D, Poland<\/h1>/);
  assert.match(plain(html), /Name for imports pl_unlisted_2026/);
  html = await (await browser.request(product)).text();
  assert.match(html, /links? with no ads or installs yet[\s\S]*Baby in 3D, Poland/);
  assert.doesNotMatch(html, /pl_unlisted_2026/);

  const viewer = new Browser(); await viewer.login('store-viewer');
  html = await (await viewer.request(path)).text();
  assert.match(html, /Baby in 3D, Poland/);
  assert.doesNotMatch(html, /\?\/rename|\?\/archive/);
  assert.equal((await viewer.post(path + '?/archive', {}, viewer.csrf())).status, 403);
  assert.equal((await browser.request(product + '/links/not-a-link')).status, 404);

  const archived = await browser.post(path + '?/archive', {}, browser.csrf());
  assert.equal(archived.status, 303);
  html = await (await browser.request(archived.headers.get('location'))).text();
  assert.match(html, /Campaign link archived/);
  assert.match(html, /1 archived link[\s\S]*Baby in 3D, Poland/);
});

test('an editor adds the campaigns file from App Store Connect and sees the cost per install', async () => {
  const browser = new Browser(); await browser.login('campaigns-file-owner');
  const workspace = (await browser.post('/?/createWorkspace', { name: 'File Studio' }, browser.csrf())).headers.get('location');
  const product = (await browser.post(workspace + '?/createProduct', { name: 'Orbit iOS', slug: 'orbit-file', ios_app_id: '1234567890', apple_provider_token: '123456' }, browser.csrf())).headers.get('location');
  const link = (await browser.post(product + '?/createLink', { name: 'pl_file', channel: 'meta', country: 'PL', ad: 'file' }, browser.csrf())).headers.get('location').split('?')[0];
  const token = plain(await (await browser.request(link)).text()).match(/Store tag (fp_\w+)/)[1];
  const today = new Date().toISOString().slice(0, 10), short = day => { const [y, m, d] = day.split('-').map(Number); return `${m}/${d}/${y - 2000}`; };
  const before = new Date(Date.now() - 30 * 86_400_000).toISOString().slice(0, 10);
  assert.equal((await browser.post(product + '?/importReport', { kind: 'spend', source: 'ads', rows: JSON.stringify([{ day: today, channel: 'meta', campaign: token, country: 'PL', currency: 'PLN', spend: 67.47, clicks: 30, platform: 'ios' }]) }, browser.csrf())).status, 303);
  const csv = (rows, extra = '') => `Name,"Orbit: Notes"\nStart Date,${short(before)}\nEnd Date,${short(today)}\n${extra}\nCampaign,Impressions,Total Downloads,Proceeds,Sessions\n${rows.join('\n')}`;
  const path = product + '/app-store-campaigns';
  const upload = (who, text, csrf = who.csrf()) => {
    const form = new FormData(); form.set('_csrf', csrf); form.set('file', new Blob([text], { type: 'text/csv' }), 'campaigns.csv');
    return who.request(path, { method: 'POST', headers: { origin }, body: form });
  };

  for (const from of [product, link]) assert.ok((await (await browser.request(from)).text()).includes(`href="${path}"`), 'the missing number leads to the file');
  const good = csv([`"${token}",165.0,19.0,0.0,18.0`, '"other_campaign",732.0,120.0,2.0,480.0']);
  assert.equal((await upload(browser, good, 'wrong')).status, 403);
  for (const [text, reason] of [['', /Choose the CSV file/], ['not,the\nright,secret_cell', /not the campaigns file/], [csv([`"${token}",165.0,19.0,0.0,18.0`], 'Territory,Poland\n'), /has a filter/], [csv(['"other_campaign",1.0,5.0,0.0,0.0']), /does not name any/], ['x'.repeat(500_001), /up to 500 KB/]]) {
    const refused = await upload(browser, text), html = await refused.text();
    assert.equal(refused.status, 400, html.slice(0, 200));
    assert.match(plain(html), reason);
    assert.doesNotMatch(html, /secret_cell|other_campaign/);
  }
  let response = await upload(browser, good);
  assert.equal(response.status, 200);
  assert.match(plain(await response.text()), /Downloads added for 1 campaign, through \d+ \w+\./);

  const table = plain(await (await browser.request(product)).text());
  assert.match(table, /pl_file Meta, Poland · ads since \d+ \w+ iOS 67\.47 PLN 19 through \d+ \w+ 3\.55 PLN/);
  assert.match(table, /Installs from your App Store Connect file include redownloads\. Add a newer file/);
  assert.match(plain(await (await browser.request(link)).text()), /Ad spend 67\.47 PLN Installs 19 CPI 3\.55 PLN ROAS Unknown/);

  // Apple shows a dash until a campaign has five first-time downloads.
  const small = (await browser.post(product + '?/createLink', { name: 'pl_small', channel: 'meta', country: 'PL', ad: 'small' }, browser.csrf())).headers.get('location').split('?')[0];
  const smallToken = plain(await (await browser.request(small)).text()).match(/Store tag (fp_\w+)/)[1];
  response = await upload(browser, csv([`"${smallToken}",0.0,0.0,0.0,0.0`]));
  assert.match(plain(await response.text()), /Apple shows no downloads yet for your campaigns in this file/);

  const viewer = new Browser(); await viewer.login('store-viewer');
  const shared = await storeProduct(viewer);
  assert.doesNotMatch(await (await viewer.request(shared)).text(), /app-store-campaigns/);
  assert.equal((await viewer.request(shared + '/app-store-campaigns')).status, 403);
});

test('store controls honor viewer roles and CSRF, queue only after explicit retry, and retain disabled data', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner);
  const path = product + '/sources/play';
  let html = await (await viewer.request(path)).text();
  assert.match(html, /Read-only access/);
  assert.doesNotMatch(html, /<button[^>]*>Request refresh|<button[^>]*>Disable source/);
  const input = { month: '2026-10', breakdown: 'country', force: 'on' };
  assert.equal((await viewer.post(path + '?/sync', input, viewer.csrf())).status, 403);
  assert.equal((await owner.post(path + '?/sync', input, 'wrong')).status, 403);
  let response = await owner.post(path + '?/sync', { month: '2026-10', breakdown: 'country' }, owner.csrf());
  assert.equal(response.status, 303);
  assert.match(response.headers.get('location'), /notice=unchanged/);
  response = await owner.post(path + '?/sync', input, owner.csrf());
  assert.equal(response.status, 303);
  assert.match(response.headers.get('location'), /notice=queued/);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(html, /requires a configured worker/);
  assert.match(html, /Queued/);
  response = await owner.post(path + '?/setEnabled', { enabled: 'false' }, owner.csrf());
  assert.equal(response.status, 303);
  html = await (await owner.request(path)).text();
  assert.match(html, /Source disabled/);
  assert.match(html, />12</);
  assert.equal((await owner.post(path + '?/sync', input, owner.csrf())).status, 400);
  assert.equal((await viewer.post(path + '?/setEnabled', { enabled: 'true' }, viewer.csrf())).status, 403);
  const outsider = new Browser(); await outsider.login('store-outsider');
  assert.equal((await outsider.request(path)).status, 403);
  const empty = product + '/sources/empty';
  response = await owner.post(empty + '?/sync', { month: '2026-10', breakdown: 'country' }, owner.csrf());
  assert.equal(response.status, 303);
  response = await owner.request(response.headers.get('location'));
  assert.equal(response.status, 200, 'A queued first import must show pending state, not a missing-report error');
  html = await response.text();
  assert.match(html, /No store reports yet/);
  assert.match(html, /Queued/);
});

test('owner can connect, replace and disconnect a Play key without exposing it; viewers and stale forms are denied', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner), path = product + '/google-play';
  assert.match(await (await owner.request(product)).text(), /Manual Google Play connection/);
  let response = await owner.request(path), html = await response.text();
  assert.equal(response.status, 200);
  assert.match(html, /account-level read-only/);
  assert.match(html, /Save connection/);
  assert.equal((await viewer.request(path)).status, 403);
  const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048, privateKeyEncoding: { type: 'pkcs8', format: 'pem' }, publicKeyEncoding: { type: 'spki', format: 'pem' } });
  const credential = { type: 'service_account', private_key: privateKey, private_key_id: 'ui-fixture-key', client_email: 'reader@ui-fixture.iam.gserviceaccount.com', token_uri: 'https://oauth2.googleapis.com/token' };
  function upload(browser, revision = '0', options = {}, raw = JSON.stringify(credential)) {
    const form = new FormData();
    for (const [k, v] of Object.entries({ _csrf: browser.csrf(), source_id: 'customer-play', expected_revision: revision, bucket: 'pubsite_prod_rev_7654321', months_back: '3', acknowledge_account_wide_access: 'on', ...options })) form.set(k, v);
    form.append('breakdown', 'country');
    form.set('credentials', new Blob([raw], { type: 'application/json' }), 'key.json');
    return browser.request(path + '?/save', { method: 'POST', headers: { origin }, body: form });
  }
  assert.equal((await upload(viewer)).status, 403);
  assert.equal((await upload(owner, '0', { _csrf: 'wrong' })).status, 403);
  response = await upload(owner, '0', { acknowledge_account_wide_access: '' });
  assert.equal(response.status, 400);
  assert.doesNotMatch(await response.text(), /BEGIN PRIVATE KEY|ui-fixture-key|reader@ui-fixture/);
  for (const raw of ['{"private_key":"PRIVATE-MARKER",broken}', 'x'.repeat(65537)]) {
    const invalid = await upload(owner, '0', {}, raw);
    assert.equal(invalid.status, 400);
    assert.doesNotMatch(await invalid.text(), /PRIVATE-MARKER|BEGIN PRIVATE KEY/);
  }
  response = await upload(owner);
  assert.equal(response.status, 303);
  const location = response.headers.get('location');
  html = await (await owner.request(location)).text();
  assert.match(html, /Credentials saved/);
  assert.match(html, /Google access is checked when a report is fetched/);
  assert.doesNotMatch(html, /BEGIN PRIVATE KEY|ui-fixture-key|reader@ui-fixture/);
  assert.equal((await upload(owner, '0')).status, 400);
  assert.equal((await upload(owner, '1')).status, 303);
  response = await owner.post(path + '?/disconnect', { expected_revision: '1', source_id: 'customer-play' }, owner.csrf());
  assert.equal(response.status, 400);
  response = await owner.post(path + '?/disconnect', { expected_revision: '2', source_id: 'customer-play' }, owner.csrf());
  assert.equal(response.status, 303);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(html, /Disconnected/);
  assert.match(html, /Remove the service account/);
  assert.doesNotMatch(html + output, /ui-fixture-key|reader@ui-fixture/);
  assert.match(await (await owner.request(product + '/sources/customer-play')).text(), /Source disabled/);
  assert.match(await (await owner.request(product + '/sources/customer-play')).text(), /Manage Google Play credentials/);
});

test('an owner turns on Google Play sales, sees the total apart from ad spend, and turning them off deletes them', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner), path = product + '/google-play-sales';
  assert.ok((await (await owner.request(product)).text()).includes(`href="${path}"`), 'the app page leads to the optional import');
  assert.doesNotMatch(await (await viewer.request(product)).text(), /google-play-sales/);
  assert.equal((await viewer.request(path)).status, 403);
  const turnOn = (browser, revision = '0') => browser.post(path + '?/turnOn', { expected_revision: revision }, browser.csrf());
  let html = await (await owner.request(path)).text();
  assert.match(plain(html), /Connect Google Play first/);
  assert.doesNotMatch(html, /\?\/turnOn/);

  const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048, privateKeyEncoding: { type: 'pkcs8', format: 'pem' }, publicKeyEncoding: { type: 'spki', format: 'pem' } });
  const connect = (source, bucket) => {
    const form = new FormData();
    for (const [key, value] of Object.entries({ _csrf: owner.csrf(), source_id: source, expected_revision: '0', bucket, months_back: '3', acknowledge_account_wide_access: 'on', breakdown: 'country' })) form.set(key, value);
    form.set('credentials', new Blob([JSON.stringify({ type: 'service_account', private_key: privateKey, private_key_id: 'sales-key', client_email: 'sales@ui-fixture.iam.gserviceaccount.com', token_uri: 'https://oauth2.googleapis.com/token' })], { type: 'application/json' }), 'key.json');
    return owner.request(product + '/google-play?/save', { method: 'POST', headers: { origin }, body: form });
  };
  const disconnect = source => owner.post(product + '/google-play?/disconnect', { expected_revision: '1', source_id: source }, owner.csrf());
  assert.equal((await connect('no-sales-access', 'pubsite_prod_rev_0000000000')).status, 303);
  html = plain(await (await owner.request(path)).text());
  assert.match(html, /sales@ui-fixture\.iam\.gserviceaccount\.com/);
  assert.match(html, /View financial data, orders, and cancellation data survey responses/);
  assert.match(html, /no live app has used it yet/);
  assert.match(html, /lets InstallTally read the financial data of every app in your developer account/);
  let response = await turnOn(owner);
  assert.equal(response.status, 400);
  assert.match(plain(await response.text()), /Google Play did not let sales@ui-fixture\.iam\.gserviceaccount\.com read sales/);
  assert.equal((await disconnect('no-sales-access')).status, 303);

  assert.equal((await connect('sales-access', 'pubsite_prod_rev_7654321')).status, 303);
  assert.equal((await turnOn(viewer)).status, 403);
  assert.equal((await owner.post(path + '?/turnOn', { expected_revision: '0' }, 'wrong')).status, 403);
  response = await turnOn(owner);
  assert.equal(response.status, 303);
  assert.match(plain(await (await owner.request(response.headers.get('location'))).text()), /Sales are on/);
  assert.equal((await turnOn(owner)).status, 400, 'a stale form cannot turn them on again');
  for (let tries = 0; tries < 50 && !/are imported/.test(html); tries++) {
    await new Promise(resolve => setTimeout(resolve, 100));
    html = plain(await (await owner.request(path)).text());
  }
  assert.match(html, /Backups can keep a copy until they expire/);
  assert.match(html, /Sales from \d+ \w+( \d+)? through \d+ \w+( \d+)? are imported/);
  for (const browser of [owner, viewer]) {
    const report = plain(await (await browser.request(product)).text());
    assert.match(report, /Sales after refunds, without tax, before Google’s fee 10 USD/);
    assert.match(report, /The sales total is not your payout: Google’s fee is not taken off\. It covers everyone who bought/);
    assert.match(report, /cannot show whether your ads paid off/);
    assert.match(report, /Sales in Iranian Rial \(IRR\) are not included/);
  }
  response = await owner.post(path + '?/turnOff', { expected_revision: '1' }, owner.csrf());
  assert.equal(response.status, 303);
  assert.match(plain(await (await owner.request(response.headers.get('location'))).text()), /Sales are off\. The imported sales are deleted/);
  assert.doesNotMatch(plain(await (await owner.request(product)).text()), /Sales after refunds/);
  assert.equal((await disconnect('sales-access')).status, 303);
  assert.doesNotMatch(output, /sales-key|sales@ui-fixture/);
});

test('owner connects Meta Ads per app; the token is never shown and viewers and stale forms are denied', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner), path = product + '/meta-ads';
  const token = 'EAAB' + 'uifixture'.repeat(6);
  assert.match(await (await owner.request(product)).text(), /href="[^"]*\/meta-ads"/);
  assert.doesNotMatch(await (await viewer.request(product)).text(), /\/meta-ads"/);
  let html = await (await owner.request(path)).text();
  assert.match(html, /Connect Meta Ads/);
  assert.match(html, /ads_read/);
  assert.equal((await viewer.request(path)).status, 403);
  const save = (browser, changes = {}) => browser.post(path + '?/save', { ad_account_id: 'act_1234567890', access_token: token, expected_revision: '0', acknowledge_read_access: 'on', ...changes }, browser.csrf());
  assert.equal((await save(viewer)).status, 403);
  let response = await save(owner, { acknowledge_read_access: '' });
  assert.equal(response.status, 400);
  response = await save(owner, { access_token: token + 'rejected' });
  assert.equal(response.status, 400);
  html = await response.text();
  assert.match(html, /Meta did not accept this token for this ad account/);
  assert.doesNotMatch(html, /uifixture/);
  response = await save(owner);
  assert.equal(response.status, 303);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(html, /Ad account 1234567890, currency PLN/);
  assert.match(html, /The first import has not finished yet/);
  assert.doesNotMatch(html + output, /uifixture/);
  assert.equal((await save(owner)).status, 400, 'A stale form cannot replace the saved token');
  response = await owner.post(path + '?/disconnect', { expected_revision: '1' }, owner.csrf());
  assert.equal(response.status, 303);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(html, /Disconnected/);
  assert.match(html, /<h1>Connect Meta Ads<\/h1>/);
});

test('owner connects RevenueCat per app; the key is never shown and viewers and stale forms are denied', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner), path = product + '/revenuecat';
  const key = 'sk_' + 'uifixture'.repeat(4);
  assert.match(await (await owner.request(product)).text(), /href="[^"]*\/revenuecat">Connect RevenueCat<\/a> to see a return on ad spend for Android\./);
  assert.doesNotMatch(await (await viewer.request(product)).text(), /\/revenuecat"/);
  let html = await (await owner.request(path)).text();
  assert.match(html, /<h1>Connect RevenueCat<\/h1>/);
  assert.match(html, /name="include_ios"/);
  assert.match(plain(html), /Set Charts &amp; Metrics to read only and every other permission to no access\./);
  assert.equal((await viewer.request(path)).status, 403);
  const save = (browser, changes = {}) => browser.post(path + '?/save', { project_id: 'proj1a2b3c4d', api_key: key, expected_revision: '0', acknowledge_read_access: 'on', ...changes }, browser.csrf());
  assert.equal((await save(viewer)).status, 403);
  let response = await save(owner, { acknowledge_read_access: '' });
  assert.equal(response.status, 400);
  response = await save(owner, { api_key: key + 'rejected' });
  assert.equal(response.status, 400);
  html = await response.text();
  assert.match(html, /RevenueCat did not accept this key/);
  assert.doesNotMatch(html, /uifixture/);
  assert.match(await (await save(owner, { api_key: 'goog_' + 'x'.repeat(30) })).text(), /This is a public app key/);
  response = await save(owner, { include_ios: 'on' });
  assert.equal(response.status, 303);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(plain(html), /Project proj1a2b3c4d\. The first import has not finished yet\./);
  assert.match(plain(html), /App Store import enabled/);
  assert.match(html, /<h1>RevenueCat connection<\/h1>/);
  assert.doesNotMatch(html + output, /uifixture/);
  const page = await (await owner.request(product)).text();
  assert.match(page, /Manage RevenueCat/);
  assert.match(plain(page.split('data-connection="revenuecat"')[1].split('</li>')[0]), /No proceeds for your links yet/);
  assert.equal((await save(owner)).status, 400, 'A stale form cannot replace the saved key');
  response = await owner.post(path + '?/disconnect', { expected_revision: '1' }, owner.csrf());
  assert.equal(response.status, 303);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(html, /Disconnected\. Imported proceeds stay in your reports\./);
  assert.match(html, /<h1>Connect RevenueCat<\/h1>/);
});

test('an owner connects Google Analytics and sees first opens before Google Play reports', async () => {
  const browser = new Browser(); await browser.login('analytics-owner');
  const workspace = (await browser.post('/?/createWorkspace', { name: 'Early Studio' }, browser.csrf())).headers.get('location');
  const product = (await browser.post(workspace + '?/createProduct', { name: 'Orbit Android', slug: 'orbit-early', android_package: 'com.example.early' }, browser.csrf())).headers.get('location');
  const link = (await browser.post(product + '?/createLink', { name: 'pl_early', channel: 'meta', country: 'PL', ad: 'early' }, browser.csrf())).headers.get('location').split('?')[0];
  const token = plain(await (await browser.request(link)).text()).match(/Store tag (fp_\w+)/)[1];
  const day = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10);
  await browser.post(product + '?/importReport', { kind: 'spend', source: 'ads', rows: JSON.stringify([{ day, channel: 'meta', campaign: token, country: 'PL', currency: 'PLN', spend: 60, clicks: 30, platform: 'android' }]) }, browser.csrf());

  const path = product + '/google-analytics';
  const strip = async (page, who = browser) => (await (await who.request(page)).text()).split('data-connection="google_analytics"')[1]?.split('</li>')[0] ?? null;
  for (const page of [product, '/']) {
    assert.match(plain(await strip(page)), /Not connected Optional\. First opens usually show the next day\. Connect/, page);
    assert.ok((await strip(page)).includes(`href="${path}"`), page + ' leads to the optional connection');
  }
  assert.match(await (await browser.request(product)).text(), /<a href="#connections">Data sources<\/a>[\s\S]*<h2[^>]*>Data sources<\/h2>/);
  const save = (who, { property = '123456789', key = JSON.stringify({ client_email: 'reader@fixture-project.iam.gserviceaccount.com' }), revision = '0', csrf = who.csrf() } = {}) => {
    const form = new FormData(); form.set('_csrf', csrf); form.set('property_id', property); form.set('expected_revision', revision);
    if (key !== null) form.set('credentials', new Blob([key], { type: 'application/json' }), 'key.json');
    return who.request(path + '?/save', { method: 'POST', headers: { origin }, body: form });
  };
  assert.match(plain(await (await browser.request(path)).text()), /Connect Google Analytics[\s\S]*Property ID/);
  assert.equal((await save(browser, { csrf: 'wrong' })).status, 403);
  for (const [changes, reason] of [[{ property: 'G-ABC123' }, /digits only/], [{ key: null }, /Choose the JSON key/], [{ key: 'PRIVATE_CANARY' }, /not valid JSON/],
    [{ property: '999999999' }, /added to the property as a Viewer/]]) {
    const refused = await save(browser, changes), html = await refused.text();
    assert.equal(refused.status, 400, html.slice(0, 200));
    assert.match(plain(html), reason);
    assert.doesNotMatch(html, /PRIVATE_CANARY/);
  }
  const withoutButton = await browser.request(path);
  assert.doesNotMatch(withoutButton.headers.get('content-security-policy'), /accounts\.google\.com/);
  const closed = plain(await withoutButton.text());
  assert.match(closed, /Check first that Google Analytics lists your campaign links/);
  assert.doesNotMatch(closed, /no live app has used it yet/);
  assert.doesNotMatch(closed, /Continue with Google/);
  assert.equal((await browser.post(path + '?/login', {}, browser.csrf())).status, 400, 'the button is not on in this workspace');
  let response = await save(browser);
  assert.equal(response.status, 303);
  let html = plain(await (await browser.request(response.headers.get('location'))).text());
  assert.match(html, /Property 123456789, read by reader@fixture-project\.iam\.gserviceaccount\.com/);
  assert.equal((await save(browser)).status, 400, 'a stale form cannot replace the connection');
  const connected = await (await browser.request(path)).text();
  const around = connected.replace(/<!--.*?-->/g, '');
  assert.match(around, /class="email[^"]*">reader@fixture-project\.iam\.gserviceaccount\.com</);
  assert.doesNotMatch(around, /class="email[^"]*">reader@[^<]*<\/\w+>\s*\./, 'no full stop after an address that is there to be copied');
  assert.match(connected, /href="https:\/\/console\.cloud\.google\.com\/apis\/library\/analyticsdata\.googleapis\.com\?project=fixture-project"/, 'step 3 names the project of the saved account');
  for (let tries = 0; tries < 50 && !/12 first opens/.test(html); tries++) {
    await new Promise(resolve => setTimeout(resolve, 100));
    html = plain(await (await browser.request(path)).text());
  }
  assert.match(html, /12 first opens from 1 campaign link, through \d+ \w+/);
  for (const page of [product, '/']) {
    assert.match(plain(await strip(page)), /First opens through \d+ \w+ Up to date\. Manage/, page);
    assert.ok((await strip(page)).includes(`href="${path}"`), page + ' still leads to the connection when all is well');
  }
  const report = plain(await (await browser.request(product)).text());
  assert.match(report, /Google Analytics First opens through \d+ \w+ Up to date/);
  assert.match(report, /pl_early Meta, Poland · ads since \d+ \w+ Android 60\.00 PLN 12 first opens through \d+ \w+ about 5\.00 PLN/);
  assert.match(plain(await (await browser.request(link)).text()), /Installs 12 CPI about 5\.00 PLN/);
  assert.match(report, /First opens from Google Analytics stand in until Google Play lists a link/);
  response = await save(browser, { key: null, revision: '1' });
  assert.equal(response.status, 303, 'saving again without a file keeps the uploaded key');
  assert.match(plain(await (await browser.request(path)).text()), /read by reader@fixture-project/);
  response = await browser.post(path + '?/disconnect', { expected_revision: '2' }, browser.csrf());
  assert.equal(response.status, 303);
  assert.match(plain(await (await browser.request(response.headers.get('location'))).text()), /Disconnected/);
  assert.match(plain(await (await browser.request(product)).text()), /12 first opens through/, 'imported numbers stay');

  const viewer = new Browser(); await viewer.login('store-viewer');
  const shared = await storeProduct(viewer);
  assert.doesNotMatch(await (await viewer.request(shared)).text(), /google-analytics/);
  assert.equal((await viewer.request(shared + '/google-analytics')).status, 403);
});

test('owner connects Google Analytics with the Google button, picks a property and never sees a token', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner), path = product + '/google-analytics';
  let response = await owner.request(path), html = await response.text();
  assert.match(plain(html), /Continue with Google[\s\S]*Use a service account instead[\s\S]*Property ID/);
  assert.match(response.headers.get('content-security-policy'), /form-action 'self' https:\/\/accounts\.google\.com;/);
  const revision = /name="expected_revision" value="(\d+)"/.exec(html)[1];
  const begin = async () => {
    const started = await owner.post(path + '?/login', {}, owner.csrf());
    assert.equal(started.status, 303, await started.text());
    const dialog = new URL(started.headers.get('location'));
    assert.equal(dialog.origin + dialog.pathname, 'https://accounts.google.com/o/oauth2/v2/auth');
    assert.equal(dialog.searchParams.get('redirect_uri'), origin + '/google-analytics/callback');
    assert.equal(dialog.searchParams.get('scope'), 'https://www.googleapis.com/auth/analytics.readonly');
    return dialog.searchParams.get('state');
  };
  const back = (browser, values) => browser.request('/google-analytics/callback?' + new URLSearchParams(values));
  assert.equal((await viewer.post(path + '?/login', {}, viewer.csrf())).status, 403);
  for (const [answer, message] of [
    [{ error: 'access_denied' }, /Nothing was connected/],
    [{ code: 'rejected' }, /Google did not complete the connection/],
    [{ code: 'empty' }, /cannot open any Google Analytics property/]
  ]) {
    response = await back(owner, { ...answer, state: await begin() });
    assert.equal(response.status, 303);
    assert.match(plain(await (await owner.request(response.headers.get('location'))).text()), message);
  }
  const state = await begin();
  assert.equal((await back(viewer, { code: 'good', state })).status, 400);
  assert.equal((await back(owner, { code: 'good' })).status, 400);
  response = await back(owner, { code: 'good', state, scope: 'https://www.googleapis.com/auth/analytics.readonly' });
  assert.equal(response.status, 303);
  const choose = response.headers.get('location');
  assert.match(choose, /\/google-analytics\?choose=[\w-]{43}$/);
  assert.equal((await back(owner, { code: 'good', state })).status, 400, 'A used state cannot be replayed');
  html = await (await owner.request(choose)).text();
  assert.match(plain(html), /Choose the property[\s\S]*Orbit app Orbit Studio, 123456789/);
  assert.equal((await viewer.request(choose)).status, 403);
  const action = /action="(\?\/choose[^"]*)"/.exec(html)[1].replaceAll('&amp;', '&');
  const pick = property_id => owner.post(path + action, { property_id, expected_revision: revision }, owner.csrf());
  assert.equal((await pick('555555555')).status, 400, 'only a listed property can be chosen');
  response = await pick('999999999');
  assert.equal(response.status, 400);
  assert.match(plain(await response.text()), /This Google account cannot read that property[\s\S]*Choose the property/, 'the list stays for another try');
  response = await pick('123456789');
  assert.equal(response.status, 303);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(plain(html), /Property 123456789, read with the Google account that connected it/);
  assert.match(plain(html), /delete the Google sign-in from InstallTally/);
  assert.match(html, /href="https:\/\/myaccount\.google\.com\/connections"/);
  assert.doesNotMatch(html + output, /uirefresh|fixture-google-client-secret/);
  response = await owner.request(choose);
  assert.equal(response.status, 303);
  assert.match(plain(await (await owner.request(response.headers.get('location'))).text()), /This connection attempt expired/);
  const saved = /name="expected_revision" value="(\d+)"/.exec(html)[1];
  assert.equal((await owner.post(path + '?/disconnect', { expected_revision: saved }, owner.csrf())).status, 303);
});

test('changing the Google Analytics property is a deliberate choice, and a switched-off button leaves a way out', async () => {
  const owner = new Browser(); await owner.login('button-owner');
  const workspace = (await owner.post('/?/createWorkspace', { name: 'Button Studio' }, owner.csrf())).headers.get('location');
  const product = (await owner.post(workspace + '?/createProduct', { name: 'Orbit Button', slug: 'orbit-button', android_package: 'com.example.button' }, owner.csrf())).headers.get('location');
  assert.equal((await owner.post(product + '?/createLink', { name: 'pl_button', channel: 'meta', country: 'PL', ad: 'button' }, owner.csrf())).status, 303);
  const path = product + '/google-analytics';
  const arrive = async code => {
    const dialog = new URL((await owner.post(path + '?/login', {}, owner.csrf())).headers.get('location'));
    const back = await owner.request('/google-analytics/callback?' + new URLSearchParams({ code, state: dialog.searchParams.get('state') }));
    return (await owner.request(back.headers.get('location'))).text();
  };
  const pick = async (html, property_id) => {
    const action = /action="(\?\/choose[^"]*)"/.exec(html)[1].replaceAll('&amp;', '&'), revision = /name="expected_revision" value="(\d+)"/.exec(html)[1];
    assert.equal((await owner.post(path + action, { property_id, expected_revision: revision }, owner.csrf())).status, 303);
  };
  const until = async expected => {
    for (let tries = 0; tries < 50; tries++) {
      const html = plain(await (await owner.request(path)).text());
      if (expected.test(html)) return html;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.fail(`The page never showed ${expected}`);
  };
  let html = await arrive('single');
  assert.match(html, /<input type="radio"[^>]*value="223456789"[^>]*checked/, 'the only property is chosen in advance the first time');
  assert.doesNotMatch(plain(html), /removes the first opens/);
  await pick(await arrive('good'), '123456789');
  await until(/12 first opens from 1 campaign link/);
  html = await arrive('single');
  assert.doesNotMatch(html, /<input type="radio"[^>]*checked/, 'another property is never chosen in advance');
  assert.match(plain(html), /Pick the one that receives data from [^.]+\. Choosing another property removes the first opens imported from 123456789\./);
  await pick(await arrive('ended'), '123456789');
  html = await until(/Google no longer accepts the sign-in/);
  assert.doesNotMatch(html, /Continue with Google/);
  assert.match(html, /Connect a service account below/);
});

test('owner connects Meta Ads with the Facebook button, picks an ad account and never sees a token', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner), path = product + '/meta-ads';
  let response = await owner.request(path), html = await response.text();
  assert.match(html, /Connect with Facebook/);
  assert.match(response.headers.get('content-security-policy'), /form-action 'self' https:\/\/\*\.facebook\.com;/);
  assert.doesNotMatch((await owner.request(product)).headers.get('content-security-policy'), /facebook/);
  const revision = /name="expected_revision" value="(\d+)"/.exec(html)[1];
  const begin = async () => {
    const started = await owner.post(path + '?/login', {}, owner.csrf());
    assert.equal(started.status, 303, await started.text());
    const dialog = new URL(started.headers.get('location'));
    assert.equal(dialog.origin + dialog.pathname, 'https://www.facebook.com/v27.0/dialog/oauth');
    assert.equal(dialog.searchParams.get('redirect_uri'), origin + '/meta/callback');
    return dialog.searchParams.get('state');
  };
  const back = (browser, values) => browser.request('/meta/callback?' + new URLSearchParams(values));
  assert.equal((await viewer.post(path + '?/login', {}, viewer.csrf())).status, 403);
  for (const [answer, message] of [
    [{ error: 'access_denied', error_reason: 'user_denied' }, /Nothing was connected/],
    [{ code: 'rejected' }, /Meta did not complete the connection/],
    [{ code: 'empty' }, /Meta returned no ad accounts/]
  ]) {
    response = await back(owner, { ...answer, state: await begin() });
    assert.equal(response.status, 303);
    assert.match(await (await owner.request(response.headers.get('location'))).text(), message);
  }
  const state = await begin();
  assert.equal((await back(viewer, { code: 'good', state })).status, 400);
  assert.equal((await back(owner, { code: 'good' })).status, 400);
  response = await back(owner, { code: 'good', state });
  assert.equal(response.status, 303);
  const choose = response.headers.get('location');
  assert.match(choose, /\/meta-ads\?choose=[\w-]{43}$/);
  assert.equal((await back(owner, { code: 'good', state })).status, 400, 'A used state cannot be replayed');
  html = await (await owner.request(choose)).text();
  assert.match(html, /Choose the ad account/);
  assert.match(html, /Orbit PL/); assert.match(html, /Orbit US/);
  assert.equal((await viewer.request(choose)).status, 403);
  const request = new URL(choose, origin).searchParams.get('choose');
  response = await owner.post(path + '?/choose', { request, ad_account_id: '9999999999', expected_revision: revision }, owner.csrf());
  assert.equal(response.status, 400);
  response = await owner.post(path + '?/choose', { request, ad_account_id: '1234567890', expected_revision: revision }, owner.csrf());
  assert.equal(response.status, 303);
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(html, /Ad account 1234567890, currency PLN/);
  assert.match(html, /Reconnect with Facebook/);
  assert.match(html, /remove InstallTally there under Business settings/);
  assert.doesNotMatch(html + output, /uilogin|fixture-meta-app-secret/);
  response = await owner.request(choose);
  assert.equal(response.status, 303);
  assert.match(await (await owner.request(response.headers.get('location'))).text(), /This connection attempt expired/);
});

test('Apple owner discovery and key lifecycle work through server forms and JSON enhancement without secret reflection', async () => {
  await stop(appProcess);
  appProcess = launch(process.execPath, ['build'], { ORIGIN: origin, HOST: '127.0.0.1', PORT: new URL(origin).port,
    FPMEASURE_SERVICE_URL: backendOrigin, FPMEASURE_APP_KEY: appKey,
    FPMEASURE_IDENTITY_ORIGIN: 'https://identity.example.test', BODY_SIZE_LIMIT: '1M' });
  await ready(origin + '/login', appProcess);
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner), path = product + '/app-store';
  assert.match(await (await owner.request(product)).text(), /App Store connections/);
  assert.doesNotMatch(await (await viewer.request(product)).text(), /Manage App Store connections/);
  assert.equal((await viewer.request(path)).status, 403);
  let response = await owner.request(path), html = await response.text();
  assert.equal(response.status, 200, html);
  assert.match(html, /Connect App Store/);
  assert.match(html, /No saved Apple connections/);
  const { privateKey } = generateKeyPairSync('ec', { namedCurve: 'prime256v1', privateKeyEncoding: { type: 'pkcs8', format: 'pem' }, publicKeyEncoding: { type: 'spki', format: 'pem' } });
  function upload(browser, action, values = {}, raw = privateKey) {
    const form = new FormData();
    for (const [k, v] of Object.entries({ _csrf: browser.csrf(), source_id: 'customer-apple', expected_revision: '0',
      issuer_id: '12345678-1234-1234-1234-123456789012', key_id: 'ABCDEFGHIJ', acknowledge_team_key_access: 'on', ...values })) form.set(k, v);
    form.set('private_key', new Blob([raw], { type: 'application/octet-stream' }), 'AuthKey_fixture.p8');
    return browser.request(path + action, { method: 'POST', headers: { origin }, body: form });
  }
  for (const action of ['?/discoverRequests', '/discovery?stage=requests', '?/save']) {
    assert.equal((await upload(viewer, action)).status, 403);
    assert.equal((await upload(owner, action, { _csrf: 'wrong' })).status, 403);
  }
  response = await upload(owner, '?/discoverRequests');
  assert.equal(response.status, 200, await response.clone().text());
  html = await response.text();
  assert.match(html, /request-1/);
  assert.match(html, /stopped-1/);
  assert.doesNotMatch(html, /BEGIN PRIVATE KEY|ABCDEFGHIJ|12345678-1234-1234-1234-123456789012/);
  response = await upload(owner, '/discovery?stage=reports', { request_id: 'request-1' });
  assert.equal(response.status, 200);
  const discovered = await response.json();
  assert.deepEqual(discovered.reports.map(r => r.report_id), ['standard-1', 'detailed-1']);
  assert.doesNotMatch(JSON.stringify(discovered), /BEGIN PRIVATE KEY|ABCDEFGHIJ/);
  response = await upload(owner, '?/discoverReports', { request_id: 'empty' });
  assert.equal(response.status, 200);
  assert.match(await response.text(), /No supported download reports/);
  const binding = { request_id: 'request-1', report_selection: 'detailed-1|detailed', granularity: 'DAILY' };
  assert.equal((await upload(owner, '?/save', { ...binding, acknowledge_team_key_access: '' })).status, 400);
  for (const raw of ['PRIVATE-MARKER', 'x'.repeat(24577)]) {
    response = await upload(owner, '?/save', binding, raw);
    assert.equal(response.status, 400);
    assert.doesNotMatch(await response.text(), /PRIVATE-MARKER|BEGIN PRIVATE KEY/);
  }
  response = await upload(owner, '?/save', binding);
  assert.equal(response.status, 303, await response.clone().text());
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.match(html, /Key saved/);
  assert.match(html, /detailed/);
  assert.match(html, /Saving a key does not prove/);
  const control = { source_id: 'customer-apple', expected_revision: '1', expected_binding_revision: '1', enabled: 'false' };
  assert.equal((await owner.post(path + '?/setEnabled', control, owner.csrf())).status, 303);
  assert.equal((await upload(owner, '?/save', { expected_revision: '1' })).status, 303);
  html = await (await owner.request(path + '?source=customer-apple&notice=paused')).text();
  assert.match(html, /<h2>Turned off<\/h2>/);
  assert.match(html, /Imports turned off\. Saved reports are kept\./);
  assert.match(html, />Turn on imports<\/button>/);
  assert.match(html, /This connection stays turned off when you replace or reconnect its key\./);
  assert.doesNotMatch(html, /Paused|Pause imports|Resume imports|stays paused/);
  const nativeSave = html.match(/<form\b[^>]*data-apple-form[^>]*>/)[0].match(/action="([^"]+)"/)[1].replaceAll('&amp;', '&');
  response = await upload(owner, nativeSave, { expected_revision: '1' });
  assert.equal(response.status, 400);
  const staleHtml = await response.text();
  assert.ok(staleHtml.includes('Manage App Store') && staleHtml.includes('value="customer-apple"') && staleHtml.includes('readonly'), 'A failed replacement must retain the original connection and its immutable binding');
  assert.equal((await owner.post(path + '?/setEnabled', { ...control, enabled: 'true' }, owner.csrf())).status, 400);
  assert.equal((await owner.post(path + '?/setEnabled', { ...control, expected_revision: '2', expected_binding_revision: '3', enabled: 'true' }, owner.csrf())).status, 303);
  assert.equal((await owner.post(path + '?/disconnect', { source_id: 'customer-apple', expected_revision: '2' }, owner.csrf())).status, 303);
  html = await (await owner.request(path + '?source=customer-apple')).text();
  assert.match(html, /Disconnected/);
  assert.match(html, /Existing reports remain/);
  assert.doesNotMatch(html + output, /BEGIN PRIVATE KEY|ABCDEFGHIJ/);
  assert.match(await (await owner.request(path)).text(), /customer-apple/);
});

test('iOS attribution displays visible groups and respects receipt dates for viewers', async () => {
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(viewer);
  const overview = await (await viewer.request(product)).text();
  assert.match(overview, /iOS ad attribution/);
  assert.match(overview, /sample\.network[\s\S]*0012[\s\S]*fine 3 × 7/);
  assert.doesNotMatch(overview, /hidden\.network/);
  const before = await (await viewer.request(product + '?since=2026-10-01&until=2026-10-29')).text();
  assert.doesNotMatch(before, /sample\.network|iOS ad attribution/);
});

test('Apple analytics keep period provenance, noise, pagination and viewer access separate from key controls', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const viewer = new Browser(); await viewer.login('store-viewer');
  const product = await storeProduct(owner);
  const overview = await (await viewer.request(product)).text();
  assert.match(overview, /App Store reports/);
  const index = product + '/apple-reports';
  let response = await viewer.request(index), html = await response.text();
  assert.equal(response.status, 200, html);
  assert.match(html, /apple-detailed/);
  assert.match(html, /apple-standard/);
  assert.match(html, /overlap/);
  assert.doesNotMatch(overview, /apple-empty|Imports paused|Imports are turned off/);
  assert.match(html, /<details[^>]*><summary[^>]*>\d connections? no longer used<\/summary><p[^>]*>The reports already imported are kept\.<\/p>[\s\S]*apple-empty[\s\S]*Turned off/);
  assert.doesNotMatch(html, /Imports paused/);
  assert.doesNotMatch(html, /Manage App Store connections|private_key|ABCDEFGHIJ/);
  const path = index + '/apple-detailed';
  response = await viewer.request(path + '?period=2026-10-30&limit=1');
  assert.equal(response.status, 200);
  html = await response.text();
  assert.match(html, /App Store download events/);
  assert.match(html, /First-time download/);
  assert.match(html, /2026-11-01/);
  assert.match(html, /Privacy thresholds and noise/);
  assert.match(html, /Completeness is not asserted/);
  assert.match(html, /Apple denied report access/);
  assert.match(html, /Not configured/);
  // Storage pages use canonical dimension ordering, not fixture insertion order.
  assert.match(html, />-2</);
  const next = html.match(/href="([^"]+)"[^>]*>Next rows/)[1].replaceAll('&amp;', '&');
  assert.match(next, /revision=1/);
  html = await (await viewer.request(path + next)).text();
  assert.match(html, /First-time download/);
  assert.match(html, />7</);
  const last = html.match(/href="([^"]+)"[^>]*>Next rows/)[1].replaceAll('&amp;', '&');
  html = await (await viewer.request(path + last)).text();
  assert.match(html, /Redownload/);
  assert.match(html, /Not reported/);
  assert.equal((await viewer.request(path + '?period=2026-10-30&offset=1')).status, 400);
  assert.equal((await viewer.request(path + '?period=2026-10-30&offset=1&revision=999')).status, 400);
  html = await (await viewer.request(path + '?period=2026-10-30')).text();
  assert.match(html, />-2</);
  assert.match(html, /&lt;img/);
  assert.doesNotMatch(html, /<img src=x|Manage App Store connections|name="private_key"|private-request|private-report/);
  assert.match(response.headers.get('cache-control'), /no-store/);
  assert.match(response.headers.get('x-robots-tag'), /noindex/);
  html = await (await viewer.request(path + '?period=2026-10-28')).text();
  assert.match(html, /Selected period not available/);
  assert.match(html, /does not mean zero/);
  html = await (await viewer.request(index + '/apple-empty')).text();
  assert.match(html, /No Apple reports yet/);
  assert.match(html, /No sync attempts recorded/);
  assert.match(html, /Imports from this connection are turned off\. Saved reports are kept\./);
  html = await (await viewer.request(index + '/apple-standard')).text();
  assert.match(html, /Standard aggregate/);
  assert.doesNotMatch(html, /Privacy thresholds and noise/);
  assert.match(await (await owner.request(path)).text(), /Manage App Store connections/);
  for (const query of ['period=bad', 'limit=0', 'period=2026-10-30&period=2026-10-29', 'key=secret']) {
    assert.equal((await viewer.request(path + '?' + query)).status, 400);
  }
  const outsider = new Browser(); await outsider.login('apple-report-outsider');
  assert.equal((await outsider.request(path)).status, 403);
});

test('new accounts install plugin skills before MCP and retain a collapsed manual fallback', async () => {
  const browser = new Browser(); await browser.login('agent-first-owner');
  const response = await browser.request('/'); const html = await response.text();
  assert.equal(response.status, 200);
  assert.match(html, /Let your agent set it up/);
  assert.match(html, /codex plugin marketplace add InstallTally\/installtally-ai-plugins/);
  assert.match(html, /codex plugin add installtally@installtally/);
  assert.match(html, /claude plugin install installtally@installtally/);
  assert.match(html, /Start a new session/);
  assert.match(html, /setup skill from the official InstallTally plugin/);
  assert.match(html, /setup-app-store-reports/);
  assert.match(html, /setup-google-play-reports/);
  assert.match(html, /If a required InstallTally skill is unavailable, stop/);
  assert.match(html, /codex mcp add installtally --url/);
  assert.doesNotMatch(html, /codex mcp login installtally|plugin’s browser sign-in|Some connection steps currently use private owner forms/);
  assert.match(html, /Private credentials travel through the local MCP companion/);
  assert.match(html, /claude mcp add --transport http installtally/);
  assert.ok(html.includes(backendOrigin + '/mcp'));
  assert.match(html, /Inspect this repository/);
  assert.match(html, /do not add an SDK/);
  assert.match(html, /Do not change active ads or budgets/);
  const fallback = html.match(/<details class="manual-setup"([^>]*)>([\s\S]*?)<\/details>/);
  assert.ok(fallback);
  assert.doesNotMatch(fallback[1], /\bopen\b/);
  assert.match(fallback[2], /I prefer to do it manually, like a caveman/);
  assert.match(fallback[2], /action="\?\/createWorkspace"/);
});


test('manual iOS setup can skip its campaign token and complete it later on the same app', async () => {
  const owner = new Browser(); await owner.login('later-token-owner');
  const created = await owner.post('/?/createWorkspace', { name: 'Later iOS setup' }, owner.csrf());
  const workspace = created.headers.get('location');
  let html = await (await owner.request(workspace)).text();
  assert.match(html, /<summary>Set up iOS<\/summary>/);
  assert.match(html, /<summary>Set up Android<\/summary>/);
  assert.match(html, /Apple provider token \(optional\)/);
  const field = html.match(/<input[^>]*name="apple_provider_token"[^>]*>/)[0];
  assert.doesNotMatch(field, /\brequired\b/);
  let response = await owner.post(workspace + '?/createProduct', { name: 'Later App', slug: 'later-ios', ios_app_id: '1234567890' }, owner.csrf());
  assert.equal(response.status, 303);
  const product = response.headers.get('location');
  html = await (await owner.request(product)).text();
  assert.match(html, /Complete iOS campaign setup/);
  assert.match(html, /Acquisition/);
  assert.match(html, /Campaigns/);
  assert.match(html, /pt=123456/);
  assert.doesNotMatch(html, /Register a replacement product/);
  assert.equal((await owner.post(product + '?/setAppleProviderToken', { apple_provider_token: '123456' }, 'wrong-csrf')).status, 403);
  response = await owner.post(product + '?/setAppleProviderToken', { apple_provider_token: '123456' }, owner.csrf());
  assert.equal(response.status, 303);
  assert.ok(response.headers.get('location').startsWith(product + '?'));
  html = await (await owner.request(response.headers.get('location'))).text();
  assert.doesNotMatch(html, /Complete iOS campaign setup/);
  assert.match(html, /Apple campaign token saved/);
  assert.equal((await owner.post(product + '?/setAppleProviderToken', { apple_provider_token: '999' }, owner.csrf())).status, 400);
  const viewer = new Browser(); await viewer.login('later-token-viewer');
  const me = await fetch(backendOrigin + '/internal/app/me', { headers: { Authorization: 'App ' + appKey, 'X-Fpmeasure-Session': viewer.cookies.get('fpmeasure_session_dev') } }).then(r => r.json());
  await owner.post(workspace + '/members?/setMember', { account_id: me.account.id, role: 'viewer' }, owner.csrf());
  assert.equal((await viewer.post(product + '?/setAppleProviderToken', { apple_provider_token: '123456' }, viewer.csrf())).status, 403);
});

test('new developer sees real account and AI authorization progress with a next action', async () => {
  const browser = new Browser(); await browser.login('setup-status-owner');
  let html = await (await browser.request('/')).text();
  assert.match(html, /aria-label="Setup status"/);
  assert.match(html, /data-setup-step="account" data-state="complete"/);
  assert.match(html, /data-setup-step="workspace" data-state="missing"/);
  assert.match(html, /data-setup-step="ai" data-state="not_connected"/);
  assert.match(html, /href="#agent-setup-title"/);
  assert.match(html, /data-copy-target="setup-prompt"/);
  const created = await browser.post('/?/createWorkspace', { name: 'Setup Status Studio' }, browser.csrf());
  const workspace = created.headers.get('location').split('/').at(-1);
  html = await (await browser.request('/?workspace=' + workspace)).text();
  assert.match(html, /data-setup-step="workspace" data-state="complete"/);
  const auth = await authorization('fpmeasure:read fpmeasure:write');
  assert.equal((await browser.request(auth.path)).status, 200);
  await redeem(await browser.post('/oauth/authorize?/decide&request=' + auth.handle,
    { decision: 'approve', workspace_id: workspace, write: 'true' }, browser.csrf()), auth.verifier);
  html = await (await browser.request('/?workspace=' + workspace)).text();
  assert.match(html, /data-setup-step="ai" data-state="authorized"/);
  assert.match(html, /AI access authorized/);
  const other = await browser.post('/?/createWorkspace', { name: 'Other Setup Studio' }, browser.csrf());
  const otherWorkspace = other.headers.get('location').split('/').at(-1);
  assert.match(await (await browser.request('/?workspace=' + otherWorkspace)).text(), /data-setup-step="ai" data-state="not_connected"/);
  const grant = (await ownGrants(browser))[0];
  assert.equal((await browser.post('/connections?/revoke', { grant_id: grant.id }, browser.csrf())).status, 303);
  assert.match(await (await browser.request('/?workspace=' + workspace)).text(), /data-setup-step="ai" data-state="not_connected"/);
  const selected = await (await browser.request('/?workspace=' + workspace + '&client=claude&platform=ios')).text();
  assert.match(selected, /Set up iOS\. Inspect this repository/);
  assert.doesNotMatch(selected, /Set up both iOS and Android/);
  assert.match(selected, /data-copy-target="setup-prompt"/);
});

test('app setup status separates links, missing report access and historical provider failures', async () => {
  const browser = new Browser(); await browser.login('app-setup-status-owner');
  const created = await browser.post('/?/createWorkspace', { name: 'App Setup Studio' }, browser.csrf());
  const workspace = created.headers.get('location');
  const added = await browser.post(workspace + '?/createProduct', { name: 'Setup Orbit', slug: 'setup-orbit',
    ios_app_id: '1234567890', android_package: 'com.example.setuporbit' }, browser.csrf());
  const product = added.headers.get('location');
  let html = await (await browser.request(product)).text();
  assert.match(html, /aria-label="Setup status"/);
  assert.match(html, /data-setup-step="campaign" data-state="missing_link"/);
  assert.match(html, /data-setup-step="google_play" data-state="not_connected"/);
  assert.match(html, /data-setup-step="app_store" data-state="not_connected"/);
  assert.ok(html.includes(`href="${product}/google-play"`));
  assert.ok(html.includes(`href="${product}/app-store"`));
  assert.equal((await browser.post(product + '?/createLink', { name: 'Setup test', channel: 'test', country: 'PL', ad: 'setup-test', test_mode: 'on' }, browser.csrf())).status, 303);
  html = await (await browser.request(product)).text();
  assert.match(html, /data-setup-step="campaign" data-state="needs_apple_token"/);
  assert.equal((await browser.post(product + '?/setAppleProviderToken', { apple_provider_token: '123' }, browser.csrf())).status, 303);
  html = await (await browser.request(product)).text();
  assert.match(html, /data-setup-step="campaign" data-state="link_ready"/);
  assert.match(html, /data-setup-step="app_store" data-state="not_connected"/);
  const viewer = new Browser(); await viewer.login('store-viewer');
  const existing = await storeProduct(viewer);
  // Earlier acceptance cases can pause this shared fixture source. Compare the
  // UI with its authoritative current setting rather than assuming test order.
  const [, , ws, , pid] = existing.split('/');
  const observed = await fetch(backendOrigin + `/internal/app/products/${pid}/store-sources/play`, { headers: {
    Authorization: 'App ' + appKey, 'X-Fpmeasure-Session': viewer.cookies.get('fpmeasure_session_dev'),
    'X-Fpmeasure-Workspace': ws
  } });
  assert.equal(observed.status, 200);
  const currentSource = await observed.json();
  const readOnlyHome = await (await viewer.request('/?workspace=' + ws)).text();
  assert.match(readOnlyHome, /Use the existing read-only authorization for this workspace/);
  assert.doesNotMatch(readOnlyHome, /codex mcp login|fpmeasure:read,fpmeasure:write/);
  assert.doesNotMatch(readOnlyHome, /--scopes fpmeasure:read,fpmeasure:write/);
  assert.match(readOnlyHome, /Run InstallTally doctor for this app/);
  html = await (await viewer.request(existing)).text();
  // "play" steps aside once it is turned off, because the second Google Play source still imports.
  assert.equal(html.includes('data-setup-step="google_play:play" data-state="needs_attention"'), currentSource.enabled);
  assert.match(html, /data-setup-step="google_play:empty"/);
  assert.match(html, /data-setup-step="app_store:apple-detailed" data-state="needs_attention"/);
  assert.match(html, /Latest report covers through 2026-10-/);
  assert.doesNotMatch(html, /Tracking is live|All setup complete/);
});

test('an account with a registered app sees its apps and what is still not connected', async () => {
  const browser = new Browser(); await browser.login('first-app-owner');
  const workspace = (await browser.post('/?/createWorkspace', { name: 'First App Studio' }, browser.csrf())).headers.get('location');
  const product = (await browser.post(workspace + '?/createProduct', { name: 'Orbit First', slug: 'orbit-first',
    ios_app_id: '1234567890', android_package: 'com.example.orbitfirst' }, browser.csrf())).headers.get('location');
  const html = await (await browser.request('/')).text();
  assert.match(html, /<h1[^>]*>Your apps<\/h1>/);
  assert.ok(html.includes(`href="${workspace}"`));
  assert.ok(html.includes(`href="${product}"`));
  assert.match(html, /data-connection="google_play" data-tone="none"/);
  assert.match(html, /data-connection="app_store" data-tone="none"/);
  assert.ok(html.includes(`href="${product}/setup"`));
  assert.match(html, /No campaign links yet/);
  assert.ok(html.includes(`href="${workspace}#add-app"`), 'an app can be added without an AI assistant');
  assert.match(await (await browser.request(workspace)).text(), /id="add-app"/);
  assert.doesNotMatch(html, /aria-label="Setup status"/);
  assert.match(html, /<details class="agent-details" open/, 'nothing is connected, so the setup steps stay open');
});

test('an account with working sources sees their state first and setup steps only on request', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const product = await storeProduct(owner);
  let html = await (await owner.request('/')).text();
  assert.match(html, /<h1[^>]*>Your apps<\/h1>/);
  assert.match(html, /data-connection="google_play" data-tone="(?:ok|attention|waiting)"/);
  assert.match(html, /Data through \d{1,2} [A-Z][a-z]{2}/);
  assert.match(html, /<details class="agent-details"(?! open)/);
  assert.match(html, /data-copy-target="setup-prompt"/);
  assert.doesNotMatch(html, /Your next step/);
  const workspace = product.split('/')[2];
  assert.match(await (await owner.request('/?workspace=' + workspace + '&platform=ios')).text(), /<details class="agent-details" open/);

  html = await (await owner.request(product)).text();
  assert.match(html, /id="connections"/);
  assert.ok(html.indexOf('data-connection="google_play"') < html.indexOf('id="report"'));
  assert.match(html, /<details id="setup-details" class="setup-details"/);
  assert.match(html, /data-setup-step="google_play:empty"/, 'importing sources stay listed in the details');
  assert.match(await (await owner.request(product + '?setup=open')).text(), /<details id="setup-details" class="setup-details" open/);
});

test('owner sees durable server setup progress without exposing it to a viewer or claiming imports', async () => {
  const owner = new Browser(); await owner.login('store-owner');
  const productPath = await storeProduct(owner);
  const parts = productPath.split('/');
  const workspace = parts[2], product = parts[4];
  const headers = { Authorization:'App '+appKey, Origin:origin, 'Content-Type':'application/json',
    'X-Fpmeasure-Session':owner.cookies.get('fpmeasure_session_dev'), 'X-Fpmeasure-CSRF':owner.csrf(), 'X-Fpmeasure-Workspace':workspace };
  const base = backendOrigin+'/internal/app/products/'+product+'/provider-setups';
  const created = await fetch(base,{method:'POST',headers,body:JSON.stringify({provider:'app_store'})});
  assert.equal(created.status,200,await created.clone().text());
  const intent = await created.json();
  const configured = await fetch(base+'/'+intent.id+'/background',{method:'POST',headers,body:JSON.stringify({enabled:true,expected_revision:intent.revision,acknowledge_background_setup:true})});
  assert.equal(configured.status,200,await configured.clone().text());
  const html = await (await owner.request(productPath)).text();
  assert.match(html,/data-setup-step="background:app_store" data-state="waiting_for_credentials"/);
  assert.match(html,/stored encrypted on the server/);
  const viewer = new Browser(); await viewer.login('store-viewer');
  assert.doesNotMatch(await (await viewer.request(productPath)).text(),/data-setup-step="background:app_store"/);
});

test('store setup persists guided progress, switches methods and privately saves a reader', async()=>{
  const browser=new Browser(); await browser.login('three-method-owner');
  let response=await browser.post('/?/createWorkspace',{name:'Method Studio'},browser.csrf());
  const ws=response.headers.get('location');
  response=await browser.post(ws+'?/createProduct',{name:'Method App',slug:'method-app',android_package:'com.example.methods',ios_app_id:'',web_url:'',currency:'USD',timezone:'UTC'},browser.csrf());
  assert.equal(response.status,303,await response.text());
  const product=response.headers.get('location'), path=product+'/setup';
  assert.equal((await browser.request(path)).status,200);
  assert.equal((await browser.post(path+'?/start',{provider:'google_play'},'invalid')).status,403);
  response=await browser.post(path+'?/start',{provider:'google_play'},browser.csrf());
  assert.equal(response.status,303,await response.text());
  let html=await (await browser.request(path)).text();
  assert.match(html,/Set it up for me/); assert.match(html,/not implemented or live-verified/);
  const id=html.match(/name="setup_id" value="([^"]+)"/)[1];
  response=await browser.post(path+'?/method',{setup_id:id,expected_revision:'1',method:'guided'},browser.csrf());
  assert.equal(response.status,303,await response.text());
  html=await (await browser.request(path)).text(); assert.match(html,/Copy Cloud Storage URI/);
  response=await browser.post(path+'?/step',{setup_id:id,expected_revision:'2',step_id:'account'},browser.csrf());
  assert.equal(response.status,303,await response.text());
  html=await (await browser.request(path)).text(); assert.match(html,/confirmed by you/);
  response=await browser.post(path+'?/method',{setup_id:id,expected_revision:'3',method:'existing'},browser.csrf());
  assert.equal(response.status,303,await response.text());
  const privateKey=generateKeyPairSync('rsa',{modulusLength:2048}).privateKey.export({type:'pkcs8',format:'pem'}).toString();
  const form=new FormData();
  for(const [key,value] of Object.entries({_csrf:browser.csrf(),setup_id:id,expected_revision:'4',method:'existing',acknowledge_access:'on'})) form.set(key,value);
  form.set('reader',new Blob([JSON.stringify({type:'service_account',client_email:'reader@methods.iam.gserviceaccount.com',private_key:privateKey,token_uri:'https://oauth2.googleapis.com/token'})]),'reader.json');
  response=await browser.request(path+'?/upload',{method:'POST',headers:{origin},body:form});
  assert.equal(response.status,303,await response.text());
  html=await (await browser.request(path)).text();
  assert.match(html,/reader is already saved/);
  assert.doesNotMatch(html+output,/BEGIN PRIVATE KEY|reader@methods/);
  response=await browser.request(path+'?/upload',{method:'POST',headers:{origin},body:form});
  assert.equal(response.status,400);
});
