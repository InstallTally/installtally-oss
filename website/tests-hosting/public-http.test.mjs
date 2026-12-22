import { test } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import https from 'node:https';

const base = process.env.WEBSITE_TEST_URL;
assert.ok(base, 'Set WEBSITE_TEST_URL to the explicitly selected public runtime');
const canonical = process.env.WEBSITE_CANONICAL || 'https://installtally.com';
const host = process.env.WEBSITE_TEST_HOST || new URL(canonical).host;
// At a public TLS edge, use its registered aliases. Arbitrary local Host values
// do not have certificates and cannot reach the origin through that edge.
const alternateHost = process.env.WEBSITE_ALTERNATE_HOST || 'duplicate.example.test';
const healthHost = process.env.WEBSITE_HEALTH_HOST || 'healthcheck.railway.app';
// Fetch normalizes Host in recent Node versions. Use the HTTP client so tests
// actually exercise the configured host and the duplicate-origin redirect.
const request = (path, requestedHost = host) => new Promise((resolve, reject) => {
  const url = new URL(base + path);
  const transport = url.protocol === 'https:' ? https : http;
  const req = transport.get(url, { headers: { host: requestedHost }, timeout: 10000 }, response => {
    const chunks = [];
    response.on('data', chunk => chunks.push(chunk));
    response.on('error', reject);
    response.on('end', () => resolve({
      status: response.statusCode,
      headers: { get: name => response.headers[name.toLowerCase()] ?? null },
      text: async () => Buffer.concat(chunks).toString('utf8')
    }));
  });
  req.on('timeout', () => req.destroy(new Error('HTTP acceptance timeout')));
  req.on('error', reject);
});

test('public HTML is served with the canonical brand and security headers', async () => {
  const r = await request('/');
  assert.equal(r.status, 200);
  const html = await r.text();
  assert.match(html, /InstallTally/);
  assert.ok(html.includes(`rel="canonical" href="${canonical}/"`));
  assert.equal(r.headers.get('x-content-type-options'), 'nosniff');
  assert.equal(r.headers.get('strict-transport-security'), 'max-age=31536000');
  assert.match(r.headers.get('content-security-policy') || '', /frame-ancestors 'none'/);
});

test('Markdown downloads identify canonical HTML and remain outside the search index', async () => {
  for (const path of ['/privacy', '/docs/mcp']) {
    const r = await request(path + '.md');
    assert.equal(r.status, 200);
    assert.equal(r.headers.get('x-robots-tag'), 'noindex');
    assert.match(r.headers.get('content-type') || '', /text\/markdown/);
    assert.equal(r.headers.get('link'), `<${canonical}${path}/>; rel="canonical"`);
  }
});

test('retrieval and schema downloads retain appropriate types and noindex', async () => {
  for (const [path, type] of [['/llms.txt', 'text/plain'], ['/contracts/openapi.json', 'application/json'], ['/social.png', 'image/png'], ['/downloads/installtally-ai-plugin.zip', 'application/zip']]) {
    const r = await request(path);
    assert.equal(r.status, 200);
    assert.ok(r.headers.get('content-type')?.includes(type));
    if (!path.endsWith('.png')) assert.equal(r.headers.get('x-robots-tag'), 'noindex');
  }
});

test('unknown paths and private repository paths return a real 404', async () => {
  for (const path of ['/not-a-real-page/', '/.env', '/.git/config', '/service-connection.json', '/docs/service-operations.md']) {
    assert.equal((await request(path)).status, 404, path);
  }
});

test('alternate hosts redirect to the configured canonical origin', async () => {
  const r = await request('/docs/mcp/?example=1', alternateHost);
  assert.equal(r.status, 308);
  assert.equal(r.headers.get('location'), canonical + '/docs/mcp/?example=1');
});

test('the health endpoint responds without a canonical redirect', async () => {
  assert.equal((await request('/healthz', healthHost)).status, 200);
});
