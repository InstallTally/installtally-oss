import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

test('visitors can inspect the InstallTally source from the homepage and privacy page', async () => {
  for (const page of ['index.html', 'privacy/index.html']) {
    const html = await readFile(new URL('../build/' + page, import.meta.url), 'utf8');
    const header = html.match(/<header\b[^]*?<\/header>/)?.[0] ?? '';
    assert.match(header, /<a [^>]*href="https:\/\/github.com\/InstallTally\/installtally-oss"[^>]*aria-label="InstallTally on GitHub"/);
    assert.match(html, /<footer\b[^]*?href="https:\/\/github.com\/InstallTally\/installtally-oss">Open source on GitHub<\/a>/);
  }
});

test('homepage explains what visitors can verify in the public code', async () => {
  const html = await readFile(new URL('../build/index.html', import.meta.url), 'utf8');
  const hero = html.match(/<section class="hero wrap"[^]*?<\/section>/)?.[0] ?? '';
  assert.ok(hero.includes('Free, open-source app attribution.'));
  assert.ok(hero.includes('href="https://github.com/InstallTally/installtally-oss">Open source on GitHub</a>'));
  const section = html.match(/<section id="open-source"[^]*?<\/section>/)?.[0] ?? '';
  assert.ok(section.includes('href="https://github.com/InstallTally/installtally-oss">View on GitHub'));
  assert.ok(section.includes('/blob/main/src/fpmeasure/metrics.py'));
  assert.ok(section.includes('AGPL-3.0'));
});
