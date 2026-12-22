import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { KEY, HOST, ENDPOINT, urlsFromSitemap, buildPayload, submit } from '../scripts/submit-indexnow.mjs';

const sitemap = '<urlset><url><loc>https://installtally.com/</loc></url><url><loc>https://installtally.com/docs/mcp/</loc></url><url><loc>https://installtally.com/docs/mcp/</loc></url></urlset>';

test('the key file holds exactly the key', async () => {
  const body = await readFile(new URL(`../static/${KEY}.txt`, import.meta.url), 'utf8');
  assert.equal(body.trim(), KEY);
  assert.match(KEY, /^[a-f0-9]{8,128}$/);
});

test('urls come from the sitemap without duplicates', () => {
  assert.deepEqual(urlsFromSitemap(sitemap), ['https://installtally.com/', 'https://installtally.com/docs/mcp/']);
});

test('payload points at the key file and refuses foreign hosts', () => {
  const payload = buildPayload(urlsFromSitemap(sitemap));
  assert.equal(payload.host, HOST);
  assert.equal(payload.keyLocation, `https://${HOST}/${KEY}.txt`);
  assert.throws(() => buildPayload(['https://example.com/']), /not on/);
  assert.throws(() => buildPayload([]), /no URLs/);
});

test('submit accepts 200 and 202 and fails on any other answer', async () => {
  const calls = [];
  const answer = (status) => async (url, init) => { calls.push({ url, init }); return { status }; };
  const urls = urlsFromSitemap(sitemap);
  for (const status of [200, 202]) assert.deepEqual(await submit(urls, answer(status)), { status, count: 2 });
  assert.equal(calls[0].url, ENDPOINT);
  assert.equal(JSON.parse(calls[0].init.body).urlList.length, 2);
  for (const status of [400, 403, 422, 429, 500]) await assert.rejects(submit(urls, answer(status)), new RegExp(String(status)));
});
