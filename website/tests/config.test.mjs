import { test } from 'node:test';
import assert from 'node:assert/strict';
import { siteConfig } from '../site-config.mjs';

test('preview uses reserved origins and cannot claim a production deployment', () => {
  assert.equal(siteConfig({}).origin, 'https://fpmeasure.example');
  assert.equal(siteConfig({}).release, false);
});

test('production requires an explicit real HTTPS origin without credentials or paths', () => {
  for (const url of ['', 'https://fpmeasure.example', 'http://example.com', 'https://localhost', 'https://example.com/docs', 'https://user:secret@example.com', 'https://example.com?x=1', 'https://example.com#x']) {
    assert.throws(() => siteConfig({ SITE_RELEASE: 'true', PUBLIC_SITE_URL: url }));
  }
  assert.equal(siteConfig({ SITE_RELEASE: 'true', PUBLIC_SITE_URL: 'https://measure.example.org/', PUBLIC_API_ORIGIN: 'https://api.example.org' }).origin, 'https://measure.example.org');
});

test('API origin is independent of marketing origin and normalizes MCP URL', () => {
  const config = siteConfig({ PUBLIC_SITE_URL: 'https://www.example.org', PUBLIC_API_ORIGIN: 'https://api.example.org/' });
  assert.equal(config.origin, 'https://www.example.org');
  assert.equal(config.apiOrigin, 'https://api.example.org');
  assert.equal(config.mcpUrl, 'https://api.example.org/mcp');
  assert.equal(siteConfig({}).apiOrigin, 'https://api.fpmeasure.example');
});

test('API origin rejects secrets, paths, queries, fragments and non-HTTPS URLs', () => {
  for (const url of ['http://api.example.org', 'https://api.example.org/mcp', 'https://secret@api.example.org', 'https://api.example.org?token=secret', 'https://api.example.org#x']) {
    assert.throws(() => siteConfig({ PUBLIC_API_ORIGIN: url }));
  }
});

test('release requires an explicitly configured API origin as well as the website domain', () => {
  for (const value of ['', 'https://api.fpmeasure.example', 'https://localhost']) {
    assert.throws(() => siteConfig({ SITE_RELEASE: 'true', PUBLIC_SITE_URL: 'https://www.example.org', PUBLIC_API_ORIGIN: value }));
  }
});
