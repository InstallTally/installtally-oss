import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const origin = new URL(process.env.PUBLIC_SITE_URL || 'https://fpmeasure.example').origin;
const artifact = (path) => readFile(new URL(`../build/${path}`, import.meta.url), 'utf8');

test('sitemap includes canonical public pages and excludes customer surfaces', async () => {
  const xml = await artifact('sitemap.xml');
  assert.ok(xml.includes(`<loc>${origin}/</loc>`));
  assert.ok(xml.includes(`<loc>${origin}/docs/mcp/</loc>`));
  assert.ok(xml.includes(`<loc>${origin}/docs/google-play/</loc>`));
  for (const path of ['docs/app-store', 'docs/meta-ads', 'guides/why-app-install-data-is-missing']) {
    assert.ok(xml.includes(`<loc>${origin}/${path}/</loc>`));
    assert.ok((await artifact(path + '.md')).length);
  }
  assert.doesNotMatch(xml, /\/app\/|\/dashboard|\/account|\/v1\/|\/r\/|\/demo\//);
  const urls = [...xml.matchAll(/<loc>(.*?)<\/loc>/g)].map((m) => m[1]);
  assert.equal(urls.length, new Set(urls).size);
  for (const url of urls) assert.ok((await artifact(`${new URL(url).pathname.slice(1)}index.html`)).length);
});

test('retrieval artifacts are public text with links to source documentation', async () => {
  for (const path of ['llms.txt', 'llms-full.txt', 'docs/mcp.md', 'docs/google-play.md']) {
    const text = await artifact(path);
    assert.match(text, /InstallTally/);
    assert.doesNotMatch(text, /<html|\/Users\/|service-connection\.json/);
  }
  const robots = await artifact('robots.txt');
  assert.ok(robots.includes('Sitemap: ' + origin + '/sitemap.xml'));
  assert.match(robots, /OAI-SearchBot/);
  assert.match(robots, /Claude-SearchBot/);
  assert.match(robots, /PerplexityBot/);
});
