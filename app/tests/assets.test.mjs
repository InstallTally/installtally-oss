import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile, readdir } from 'node:fs/promises';
import { contentPolicy } from '../src/lib/server/security.js';

test('built font assets load under the application content security policy', async () => {
  assert.match(contentPolicy({}, false), /(?:^|; )font-src 'self';/);
  const directory = 'build/client/_app/immutable/assets';
  const cssFiles = (await readdir(directory)).filter(name => name.endsWith('.css'));
  assert.ok(cssFiles.length > 0, 'Build the app before testing its distributed assets');
  let fontCount = 0;
  for (const name of cssFiles) {
    const css = await readFile(`${directory}/${name}`, 'utf8');
    for (const face of css.matchAll(/@font-face\{([^}]+)\}/g)) {
      for (const match of face[1].matchAll(/url\(([^)]+)\)/g)) {
        const value = match[1].replace(/^["']|["']$/g, '');
        assert.ok(!value.startsWith('data:'), 'Inline font is blocked by font-src self');
        const url = new URL(value, `https://app.example/_app/immutable/assets/${name}`);
        assert.equal(url.origin, 'https://app.example', 'Fonts must be served by this app');
        const asset = await readFile(`build/client${url.pathname}`);
        assert.ok(asset.length > 0, 'Referenced font must ship in the build');
        fontCount++;
      }
    }
  }
  assert.ok(fontCount > 0, 'Expected the locally bundled font');
});
