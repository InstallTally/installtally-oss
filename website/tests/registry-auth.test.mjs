import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// The MCP Registry proves ownership of the com.installtally namespace by fetching
// https://installtally.com/.well-known/mcp-registry-auth (no redirects followed).
test('the build serves the MCP Registry public key for the installtally.com namespace', () => {
  const body = readFileSync(new URL('../build/.well-known/mcp-registry-auth', import.meta.url), 'utf8').trim();
  const match = body.match(/^v=MCPv1; k=ed25519; p=([A-Za-z0-9+/]{43}=)$/);
  assert.ok(match, 'expected a single "v=MCPv1; k=ed25519; p=<base64 public key>" line');
  assert.equal(Buffer.from(match[1], 'base64').length, 32);
});

test('the build serves the 512x512 PNG icon listed in the MCP Registry entry', () => {
  const png = readFileSync(new URL('../build/icon-512.png', import.meta.url));
  assert.deepEqual([...png.subarray(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10]);
  assert.equal(png.readUInt32BE(16), 512);
  assert.equal(png.readUInt32BE(20), 512);
});
