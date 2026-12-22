import assert from 'node:assert/strict';
import { test } from 'node:test';
import { splitSources } from '../src/lib/store-sources.js';

const on = { source_id: 'app-store', enabled: true }, weekly = { source_id: 'app-store-weekly', enabled: false }, monthly = { source_id: 'app-store-monthly', enabled: false };

test('turned-off connections step aside only while another one is importing', () => {
  assert.deepEqual(splitSources([on, monthly, weekly]), { shown: [on], off: [monthly, weekly] });
  assert.deepEqual(splitSources([on]), { shown: [on], off: [] });
  assert.deepEqual(splitSources([weekly, monthly]), { shown: [weekly, monthly], off: [] });
  assert.deepEqual(splitSources([]), { shown: [], off: [] });
});
