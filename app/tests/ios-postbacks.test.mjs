import { test } from 'node:test';
import assert from 'node:assert/strict';
import { postbackRows } from '../src/lib/ios-postbacks.js';

test('legacy reports and small cells stay hidden, windows and source prefixes stay distinct', () => {
  assert.deepEqual(postbackRows({}), []);
  const row = { received_day: '2026-12-22', source_identifier: '0012', conversion_type: 'download',
    window_index: 0, postbacks: 7, unsigned_values: [{ value: 'fine:1', postbacks: 2 }] };
  const rows = postbackRows({ ios_postbacks: [row, {...row, window_index: 1}, {...row, postbacks: 2}] });
  assert.equal(rows.length, 2);
  assert.equal(rows[0].source_identifier, '0012');
  assert.equal(rows[0].values, 'Unavailable');
  assert.deepEqual(rows.map(x => x.window), [1, 2]);
});
