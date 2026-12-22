import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { loadEnv } from 'vite';

const built = (path) => readFile(new URL(`../build/${path}`, import.meta.url), 'utf8');
const env = { ...loadEnv('production', fileURLToPath(new URL('../', import.meta.url)), 'PUBLIC_'), ...process.env };
const origin = new URL(env.PUBLIC_API_ORIGIN || 'https://api.fpmeasure.example').origin;

test('one configured API origin reaches HTML, Markdown, LLM text and OpenAPI', async () => {
  for (const path of ['docs/codex/index.html', 'docs/claude/index.html', 'docs/mcp/index.html', 'docs/api/index.html', 'docs/codex.md', 'docs/claude.md', 'docs/mcp.md', 'docs/api.md', 'llms-full.txt']) {
    const content = await built(path);
    assert.ok(content.includes(origin), `${path} is missing configured API origin`);
    assert.doesNotMatch(content, /YOUR_SERVICE_HOST|@@API_ORIGIN@@|@@MCP_URL@@/);
  }
  const spec = JSON.parse(await built('contracts/openapi.json'));
  assert.equal(spec.servers[0].url, origin);
  assert.equal(spec.servers[0].variables, undefined);
});
