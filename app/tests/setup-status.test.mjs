import assert from 'node:assert/strict';
import { test } from 'node:test';
import { aiStatus, campaignStatus, reportStatus } from '../src/lib/server/setup-status.js';

const grant = (workspace, status = 'active', scopes = ['fpmeasure:read', 'fpmeasure:write']) => ({
  workspace_id: workspace, status, effective_scopes: scopes
});

test('AI setup requires live authorization with read and write in the selected workspace', () => {
  assert.equal(aiStatus([], 'studio').state, 'not_connected');
  assert.equal(aiStatus([grant('other')], 'studio').state, 'not_connected');
  assert.equal(aiStatus([grant('studio', 'revoked')], 'studio').state, 'not_connected');
  assert.equal(aiStatus([grant('studio', 'pending')], 'studio').state, 'pending');
  assert.equal(aiStatus([grant('studio', 'active', ['fpmeasure:read'])], 'studio').state, 'read_only');
  // Permissions from different clients must not combine into setup authority.
  assert.equal(aiStatus([grant('studio', 'active', ['fpmeasure:read']), grant('studio', 'active', ['fpmeasure:write'])], 'studio').state, 'read_only');
  assert.equal(aiStatus([grant('studio')], 'studio').state, 'authorized');
  const several = { ...grant('other'), workspaces: [{ id: 'other', role: 'owner' }, { id: 'studio', role: 'owner' }] };
  assert.equal(aiStatus([several], 'studio').state, 'authorized');
  assert.equal(aiStatus([several], 'third').state, 'not_connected');
  assert.equal(aiStatus(null, 'studio').state, 'unavailable');
});

test('campaign readiness remains platform-specific and archived links do not count', () => {
  const config = { ios_app_id: '1234567890', android_package: 'com.example.orbit' };
  assert.equal(campaignStatus(config, [{ archived: true, test_mode: true }]).state, 'missing_link');
  const existing = [{ archived: false, test_mode: true }];
  const partial = campaignStatus(config, existing);
  assert.equal(partial.state, 'needs_apple_token');
  assert.match(partial.detail, /Android/);
  assert.equal(campaignStatus({ ...config, apple_provider_token: '123' }, existing).state, 'link_ready');
  assert.equal(campaignStatus({ android_package: 'com.example.orbit' }, existing).state, 'link_ready');
});

test('saved source, queued work and empty exports never establish received acquisitions', () => {
  const source = { enabled: true, worker: { state: 'waiting' } };
  assert.equal(reportStatus(source, [], [{ state: 'queued' }]).state, 'no_report');
  assert.equal(reportStatus(source, [{ row_count: 0, month: '2026-10' }], []).state, 'empty_report');
  assert.equal(reportStatus(source, [{ row_count: 3, reported_days: ['2026-10-01', '2026-10-02'], imported_at: '2026-11-01' }], []).state, 'report_received');
  assert.match(reportStatus(source, [{ row_count: 3, reported_days: ['2026-10-01', '2026-10-02'] }], []).detail, /2026-10-02/);
});

test('current failures and paused workers retain older report evidence without claiming freshness', () => {
  const reports = [{ row_count: 3, period_start: '2026-10-01', period_end: '2026-10-01' }];
  const failed = reportStatus({ enabled: true, worker: { state: 'waiting' } }, reports,
    [{ state: 'failed', error_code: 'permission', updated_at: 10 }]);
  assert.equal(failed.state, 'needs_attention');
  assert.match(failed.detail, /2026-10-01/);
  assert.match(failed.detail, /permission/);
  const off = reportStatus({ enabled: false }, reports, []);
  assert.deepEqual([off.state, off.label], ['paused', 'Imports are turned off']);
  assert.match(off.detail, /^Latest report .*Saved reports are kept\. A workspace owner can turn imports on again\.$/);
  assert.equal(reportStatus({ enabled: true, worker: { state: 'stale' } }, reports, []).state, 'needs_attention');
  assert.equal(reportStatus({ enabled: true, worker: { state: 'not_configured' } }, [], []).state, 'worker_missing');
});

test('a newer successful attempt supersedes an older error and discovery errors remain visible', () => {
  const jobs = [{ state: 'failed', updated_at: 10, error_code: 'permission' },
    { state: 'succeeded', updated_at: 20 }];
  const source = { enabled: true, worker: { state: 'waiting' } };
  assert.equal(reportStatus(source, [{ row_count: 2, month: '2026-10' }], jobs).state, 'report_received');
  assert.equal(reportStatus({ ...source, discovery: { state: 'error', error_code: 'permission' } }, [], []).state, 'needs_attention');
});

test('failed status reads stay unknown instead of suggesting absent provider permissions', () => {
  assert.equal(reportStatus({ enabled: true }, null, null).state, 'unavailable');
  assert.equal(reportStatus({ enabled: true }, [], null).state, 'unavailable');
});

test('report dates are readable UTC times and permission errors explain the required action', () => {
  const result = reportStatus({ enabled: true }, [{ row_count: 2, month: '2026-10', imported_at: 1793577600 }],
    [{ state: 'failed', error_code: 'permission_denied' }]);
  assert.match(result.detail, /2026-11-02 00:00 UTC/);
  assert.doesNotMatch(result.detail, /1793577600|permission_denied/);
});

test('viewer AI status never asks for write permissions the workspace role cannot grant', () => {
  const result = aiStatus([grant('studio', 'active', ['fpmeasure:read'])], 'studio', 'viewer');
  assert.equal(result.state, 'read_only');
  assert.doesNotMatch(result.detail, /Reconnect with read and write/);
  assert.match(result.detail, /workspace owner/);
});

test('permission denial explains propagation as a possibility and an explicit retry', () => {
  const result = reportStatus({ enabled: true }, [], [
    { state: 'failed', error_code: 'permission_denied', updated_at: 1793952248 }
  ]);
  assert.equal(result.state, 'needs_attention');
  assert.match(result.detail, /may take time/);
  assert.match(result.detail, /not proof/);
  assert.match(result.detail, /retry/i);
  assert.match(result.detail, /2026-11-06/);
});
