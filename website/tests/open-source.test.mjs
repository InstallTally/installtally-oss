import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

test('visitors can inspect the InstallTally source from the homepage and privacy page', async () => {
  for (const page of ['index.html', 'privacy/index.html']) {
    const html = await readFile(new URL('../build/' + page, import.meta.url), 'utf8');
    assert.ok(html.includes('href="https://github.com/InstallTally/installtally-oss">Open source on GitHub</a>'), page);
  }
});
