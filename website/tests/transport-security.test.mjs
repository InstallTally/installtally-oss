import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

test('the public site tells browsers to use HTTPS only', () => {
  const caddy = readFileSync(new URL('../Caddyfile.template', import.meta.url), 'utf8');
  assert.match(caddy, /Strict-Transport-Security "max-age=31536000"/);
});

test('Apple copy ingress only forwards the fixed postback path and body', () => {
  const caddy = readFileSync(new URL('../Caddyfile.template', import.meta.url), 'utf8');
  assert.match(caddy, /path \/\.well-known\/appattribution\/report-attribution\//);
  assert.match(caddy, /reverse_proxy @@API_ORIGIN@@/);
  assert.match(caddy, /header_up -\*/);
  assert.match(caddy, /rewrite \* \/\.well-known\/appattribution\/report-attribution\/\?/);
});

test('SKAdNetwork copies have their own route with no query string', () => {
  const caddy = readFileSync(new URL('../Caddyfile.template', import.meta.url), 'utf8');
  assert.ok(caddy.includes('path /.well-known/skadnetwork/report-attribution/'));
  assert.ok(caddy.includes('rewrite * /.well-known/skadnetwork/report-attribution/?'));
});
