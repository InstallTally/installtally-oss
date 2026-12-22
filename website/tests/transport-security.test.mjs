import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

test('the public site tells browsers to use HTTPS only', () => {
  const caddy = readFileSync(new URL('../Caddyfile.template', import.meta.url), 'utf8');
  assert.match(caddy, /Strict-Transport-Security "max-age=31536000"/);
});
