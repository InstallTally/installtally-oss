import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile, readdir } from 'node:fs/promises';

// Svelte drops the whitespace at the start of an {#if} block, so a sentence
// that opens one runs into the previous sentence unless it starts with {' '}.
const runTogether = /\.\{#if [^}]+\} [A-Z]/;

async function svelteFiles(directory) {
  const paths = [];
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const path = `${directory}/${entry.name}`;
    if (entry.isDirectory()) { if (entry.name !== 'node_modules') paths.push(...await svelteFiles(path)); }
    else if (path.endsWith('.svelte')) paths.push(path);
  }
  return paths;
}

test('the Google Analytics hint keeps the space before "To use the Google Play account"', async () => {
  const page = await readFile('src/routes/workspaces/[workspace]/products/[product]/google-analytics/+page.svelte', 'utf8');
  assert.match(page, /\{#if !ownKey\}, which already reads Google Play\{\/if\}\.\{#if ownKey && play\}\{' '\}To use the Google Play account instead, disconnect first\./);
});

test('no Svelte file starts a sentence inside an {#if} block without {\' \'}', async () => {
  const files = [...await svelteFiles('src'), ...await svelteFiles('../website/src')];
  assert.ok(files.length > 0);
  const offenders = [];
  for (const path of files) if (runTogether.test(await readFile(path, 'utf8'))) offenders.push(path);
  assert.deepEqual(offenders, [], "Svelte drops the space at the start of an {#if} block; start it with {' '}");
});
