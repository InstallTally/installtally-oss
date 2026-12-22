import { test } from 'node:test';
import assert from 'node:assert/strict';
import { missingSales, salesStatus } from '../src/lib/play-sales.js';

const today = '2026-12-16';
const connection = (changes = {}) => ({ connected: true, reader_email: 'reader@example.iam.gserviceaccount.com', last_sync_at: 1797422400, last_status: 'ok', from: '2026-10-01', through: '2026-12-08', unknown_orders: 0, ...changes });

test('the sales page says which days are imported and what went wrong', () => {
  assert.equal(salesStatus(connection(), today), 'Sales from 1 Oct through 8 Dec are imported. Last import 2026-12-16 12:00 UTC.');
  assert.equal(salesStatus(connection({ last_status: null, last_sync_at: null, from: null, through: null }), today), 'The first import has not finished yet.');
  assert.match(salesStatus(connection({ last_status: 'permission_denied' }), today), /^The import of 2026-12-16 12:00 UTC failed\. Google refused access\..*Sales through 8 Dec stay in your reports\.$/);
  assert.match(salesStatus(connection({ last_status: 'report_not_ready', through: null }), today), /Google has no sales file for this developer account yet/);
  assert.match(salesStatus(connection({ last_status: 'report_not_ready' }), today), /could not find a sales file that was there before/);
  assert.match(salesStatus(connection({ last_status: 'source_disabled' }), today), /Google Play imports are turned off/);
  assert.match(salesStatus(connection({ last_status: 'server_error' }), today), /tried again within six hours/);
});

test('a total says which orders are missing from it', () => {
  const sales = (changes = {}) => ({ unknown_orders: 0, currencies_without_rate: [], ...changes });
  assert.equal(missingSales(sales()), null);
  assert.equal(missingSales(sales({ currencies_without_rate: ['IRR'] })), 'Sales in Iranian Rial (IRR) are not included, because there is no exchange rate for them.');
  assert.equal(missingSales(sales({ currencies_without_rate: ['IRR', 'XAF'] })), 'Sales in Iranian Rial (IRR) and Central African CFA Franc (XAF) are not included, because there is no exchange rate for them.');
  assert.equal(missingSales(sales({ unknown_orders: 1 })), '1 order is not included, because InstallTally does not know its status.');
  assert.equal(missingSales(sales({ unknown_orders: 1200, currencies_without_rate: ['IRR'] })), 'Sales in Iranian Rial (IRR) are not included, because there is no exchange rate for them. 1,200 orders are not included, because InstallTally does not know their status.');
});
